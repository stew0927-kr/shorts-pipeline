"""백그라운드 렌더링 잡 큐.

``POST /api/projects/{id}/render`` 는 즉시 ``job_id`` 를 돌려주고, 실제 렌더는 이 모듈의
워커 스레드에서 돈다. 진행 상황은 ``GET /api/jobs/{job_id}`` 로 본다.

파이프라인(``src.pipeline``)을 쓸 수 없거나 모의 모드일 때
    서버만 있는 브랜치이거나 ``SHORTS_RENDER_MODE=mock`` 이면 요청을 실패로 돌려세우지 않고,
    상태를 ``unavailable`` 로 마감하며 이유와 해결 방법을 ``message`` 에 담는다.
    (영상이 만들어진 것처럼 보이는 ``succeeded`` 는 절대 쓰지 않는다.)
    ``SHORTS_RENDER_MODE=pipeline`` 으로 고정하면 이 폴백 없이 실패로 끝난다.

잡은 프로세스 메모리에 있다(서버를 재시작하면 사라진다). 산출물 경로와 상태는
``projects/{id}/build`` · ``projects/{id}/output`` 아래 파일로 남는다.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import threading
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .store import ProjectStore, utc_now

log = logging.getLogger(__name__)

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_UNAVAILABLE = "unavailable"

MODE_AUTO = "auto"
MODE_PIPELINE = "pipeline"
MODE_MOCK = "mock"
MODES = (MODE_AUTO, MODE_PIPELINE, MODE_MOCK)

MOCK_MESSAGE = (
    "실제 파이프라인 모듈(src.pipeline)을 찾지 못했거나 모의(mock) 모드라 모의 잡으로 마감했습니다. "
    "영상 파일은 만들어지지 않았습니다. 파이프라인 코드가 있는 저장소 루트에서 서버를 띄우거나 "
    "SHORTS_RENDER_MODE=pipeline 으로 실행하면 같은 요청이 실제 렌더로 처리됩니다."
)

PIPELINE_MISSING_MESSAGE = (
    "렌더 모드가 'pipeline' 으로 고정되어 있는데 src.pipeline 을 import 할 수 없습니다. "
    "저장소 루트에서 서버를 실행했는지, 파이프라인 코드가 이 브랜치에 있는지 확인하세요."
)


#: 프로필을 어디에서도 찾지 못했을 때 쓰는 마지막 값.
PROFILE_FALLBACK = "default"

#: ``profile_source`` 값 — 요청 본문 / 프로젝트 편 메타(``episode.profile``) / 마지막 기본값.
PROFILE_FROM_REQUEST = "request"
PROFILE_FROM_EPISODE = "episode"
PROFILE_FROM_FALLBACK = "fallback"


def project_profile(story: Mapping[str, Any] | None) -> str:
    """대본에 저장된 편 프로필(``meta.control_room.episode.profile``). 없으면 ``""``.

    편 메타를 기본값으로 채우지 않고 **저장된 값만** 본다. 그래야 편 메타가 아예 없는
    예전 ``story.json`` 이 프로젝트에 지정된 적 없는 프로필로 렌더되지 않는다.
    """
    from .schema import CONTROL_ROOM_NAMESPACE, EPISODE_META_KEY

    if not isinstance(story, Mapping):
        return ""
    meta = story.get("meta")
    control = meta.get(CONTROL_ROOM_NAMESPACE) if isinstance(meta, Mapping) else None
    episode = control.get(EPISODE_META_KEY) if isinstance(control, Mapping) else None
    if not isinstance(episode, Mapping):
        return ""
    return str(episode.get("profile") or "").strip()


def _sentences_from(raw: Any) -> dict[str, list[str]] | None:
    """요청의 ``sentences`` (씬 id -> 문장들) 를 정리한다. 빈 목록은 버리고, 없으면 ``None``."""
    if not isinstance(raw, Mapping):
        return None
    cleaned: dict[str, list[str]] = {}
    for key, value in raw.items():
        if isinstance(value, str):
            items: list[Any] = [value]
        elif isinstance(value, (list, tuple)):
            items = list(value)
        else:
            continue
        texts = [str(item).strip() for item in items if str(item).strip()]
        if texts:
            cleaned[str(key)] = texts
    return cleaned or None


@dataclass
class RenderOptions:
    """렌더 요청 옵션(대부분 파이프라인 build 옵션과 1:1).

    ``profile`` 은 **요청에 적힌 값만** 담는다(생략하면 ``None``). 실제 프로필은
    :meth:`resolve_profile` 이 요청 > 프로젝트 편 메타 > 기본값 순으로 정한다.
    """

    profile: str | None = None
    profile_source: str = ""  #: request | episode | fallback (resolve_profile 이 채운다)
    langs: list[str] | None = None
    dry_run: bool = False
    stills_only: bool = False
    bgm: str | None = None
    mode: str | None = None
    layout: dict[str, Any] | None = None  #: 자막 위치·원어 자막 블러(요청 override, 저장된다)
    sentences: dict[str, list[str]] | None = None  #: 사람이 나눈 문장(씬 id -> 문장들), 렌더에 그대로 쓴다
    sentences_lang: str | None = None  #: 위 문장의 언어(생략 시 대본 기본 언어)
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any] | None) -> "RenderOptions":
        from .schema import render_layout_patch_from

        payload = dict(payload or {})
        langs = payload.get("langs", payload.get("languages"))
        if isinstance(langs, str):
            langs = [item.strip() for item in langs.split(",") if item.strip()]
        elif isinstance(langs, list):
            langs = [str(item).strip().lower() for item in langs if str(item).strip()]
        else:
            langs = None
        mode = payload.get("mode")
        known = {
            "profile",
            "langs",
            "languages",
            "dry_run",
            "stills_only",
            "bgm",
            "mode",
            "layout",
            "subtitle_y",
            "blur_original_subtitles",
            "blur_original_subtitle",
            "blur_box",
            "sentences",
            "sentences_lang",
        }
        return cls(
            profile=str(payload.get("profile") or "").strip() or None,
            profile_source=PROFILE_FROM_REQUEST if str(payload.get("profile") or "").strip() else "",
            langs=langs,
            dry_run=bool(payload.get("dry_run")),
            stills_only=bool(payload.get("stills_only")),
            bgm=str(payload["bgm"]) if payload.get("bgm") else None,
            mode=str(mode).lower() if mode else None,
            layout=render_layout_patch_from(payload),
            sentences=_sentences_from(payload.get("sentences")),
            sentences_lang=str(payload.get("sentences_lang") or "").strip() or None,
            extra={key: value for key, value in payload.items() if key not in known},
        )

    def resolve_profile(self, story: Mapping[str, Any] | None = None) -> str:
        """실제 렌더에 쓸 프로필 id 를 정한다(요청 > 프로젝트 편 프로필 > ``default``).

        관제실·에이전트가 ``project_id`` 만 보내는 경로에서 프로젝트가 고른 채널 컨셉
        (``episode.profile``)이 조용히 ``default`` 로 바뀌지 않게 하려는 규칙이다.
        이미 정해진 값이 있으면 그대로 돌려준다(여러 번 불러도 같다).
        """
        if not self.profile:
            episode_profile = project_profile(story)
            if episode_profile:
                self.profile = episode_profile
                self.profile_source = self.profile_source or PROFILE_FROM_EPISODE
            else:
                self.profile = PROFILE_FALLBACK
                self.profile_source = self.profile_source or PROFILE_FROM_FALLBACK
        self.profile_source = self.profile_source or PROFILE_FROM_REQUEST
        return self.profile

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "profile": self.profile or PROFILE_FALLBACK,
            "dry_run": self.dry_run,
            "stills_only": self.stills_only,
        }
        if self.profile_source:
            data["profile_source"] = self.profile_source
        if self.langs:
            data["langs"] = list(self.langs)
        if self.bgm:
            data["bgm"] = self.bgm
        if self.mode:
            data["mode"] = self.mode
        if self.layout:
            data["layout"] = dict(self.layout)
        if self.sentences:
            data["sentences"] = {key: list(value) for key, value in self.sentences.items()}
        if self.sentences_lang:
            data["sentences_lang"] = self.sentences_lang
        if self.extra:
            data["extra"] = dict(self.extra)
        return data


class JobRegistry:
    """잡 상태 보관소(스레드 안전, 최근 N개만 유지)."""

    def __init__(self, max_jobs: int = 200) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._lock = threading.RLock()
        self._max_jobs = max_jobs

    def create(self, project_id: str, request: Mapping[str, Any], *, mode: str) -> dict[str, Any]:
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        job = {
            "job_id": job_id,
            "project_id": project_id,
            "status": STATUS_QUEUED,
            "progress": 0,
            "mode": mode,
            "message": "대기열에 등록되었습니다.",
            "outputs": [],
            "warnings": [],
            "error": None,
            "request": dict(request),
            "created_at": utc_now(),
            "started_at": None,
            "finished_at": None,
        }
        with self._lock:
            self._jobs[job_id] = job
            self._order.append(job_id)
            while len(self._order) > self._max_jobs:
                stale = self._order.pop(0)
                self._jobs.pop(stale, None)
        return dict(job)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return _copy(job) if job else None

    def update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            job.update(fields)
            return _copy(job)

    def list(self, project_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            items = [self._jobs[job_id] for job_id in reversed(self._order)]
            if project_id:
                items = [job for job in items if job["project_id"] == project_id]
            return [_copy(job) for job in items[:limit]]

    def latest_for(self, project_id: str) -> dict[str, Any] | None:
        jobs = self.list(project_id=project_id, limit=1)
        return jobs[0] if jobs else None


class PipelineUnavailable(RuntimeError):
    """파이프라인 모듈이 없는데 실제 렌더를 요구했을 때."""


class RenderRunner:
    """프로젝트 하나를 백그라운드로 렌더하는 실행기."""

    def __init__(
        self,
        store: ProjectStore,
        *,
        registry: JobRegistry | None = None,
        repo_root: str | Path | None = None,
        mode: str | None = None,
    ) -> None:
        self.store = store
        self.registry = registry or JobRegistry()
        self.repo_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
        self.mode = _normalize_mode(mode or os.environ.get("SHORTS_RENDER_MODE") or MODE_AUTO)

    # -- API ---------------------------------------------------------------
    def submit(self, project_id: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """잡을 등록하고 즉시 상태를 돌려준다. 없는 프로젝트면 ``ProjectNotFound``."""
        story = self.store.get_story(project_id)  # 존재 확인(없으면 ProjectNotFound)
        options = RenderOptions.from_payload(payload)
        # 요청에 프로필이 없으면 프로젝트 편 프로필을 따른다(관제실·에이전트 경로).
        options.resolve_profile(story)
        if options.layout:
            # 요청에 실린 자막 위치·블러를 프로젝트 저장값으로 남긴다(다음 렌더도 같은 자리).
            self.store.save_render_layout(project_id, options.layout)
        resolved = self._resolve_mode(options.mode)
        job = self.registry.create(project_id, options.to_dict(), mode=resolved)
        thread = threading.Thread(
            target=self._run,
            args=(job["job_id"], project_id, options, resolved),
            name=f"render-{job['job_id']}",
            daemon=True,
        )
        thread.start()
        return job

    # -- 내부 ---------------------------------------------------------------
    def _run(self, job_id: str, project_id: str, options: RenderOptions, mode: str) -> None:
        self.registry.update(
            job_id,
            status=STATUS_RUNNING,
            progress=5,
            started_at=utc_now(),
            message="렌더를 준비하는 중입니다.",
        )
        try:
            if mode == MODE_MOCK:
                self.registry.update(
                    job_id,
                    status=STATUS_UNAVAILABLE,
                    progress=0,
                    mode=MODE_MOCK,
                    message=MOCK_MESSAGE,
                    finished_at=utc_now(),
                )
                return
            outputs, warnings = self._render_with_pipeline(job_id, project_id, options)
            self.registry.update(
                job_id,
                status=STATUS_SUCCEEDED,
                progress=100,
                mode=MODE_PIPELINE,
                outputs=outputs,
                warnings=warnings,
                message=_success_message(outputs, dry_run=options.dry_run),
                finished_at=utc_now(),
            )
        except Exception as exc:  # noqa: BLE001 - 잡 실패는 상태로 남긴다
            log.exception("렌더 잡 실패: %s", job_id)
            self.registry.update(
                job_id,
                status=STATUS_FAILED,
                error=f"{type(exc).__name__}: {exc}",
                message=f"렌더에 실패했습니다: {exc}",
                traceback=traceback.format_exc(limit=8),
                finished_at=utc_now(),
            )

    def _resolve_mode(self, requested: str | None) -> str:
        mode = _normalize_mode(requested or self.mode)
        if mode != MODE_AUTO:
            return mode
        return MODE_PIPELINE if pipeline_available(self.repo_root) else MODE_MOCK

    def _render_with_pipeline(
        self,
        job_id: str,
        project_id: str,
        options: RenderOptions,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        if not pipeline_available(self.repo_root):
            raise PipelineUnavailable(PIPELINE_MISSING_MESSAGE)

        _ensure_on_path(self.repo_root)
        from src.models import StoryScript, SubtitleLayout, render_layout_from_meta  # type: ignore[import-not-found]
        from src.pipeline import BuildOptions, build_language  # type: ignore[import-not-found]
        from src.profile import load_profile  # type: ignore[import-not-found]

        story_path = self.store.story_path(project_id)
        script = StoryScript.from_json(story_path)
        # 직접 호출되는 경로(테스트·MCP)에서도 같은 규칙으로 프로필을 정한다.
        story_meta = getattr(script, "meta", None)
        profile = load_profile(options.resolve_profile({"meta": story_meta} if story_meta else None))
        langs = options.langs or script.languages
        saved_layout = render_layout_from_meta(getattr(script, "meta", None))

        project_dir = story_path.parent
        # 사람이 나눈 문장이 있으면 그 언어의 대본 문장 대신 그것으로 합성·자막한다.
        text_overrides: dict[str, dict[str, str]] = {}
        if options.sentences:
            override_lang = (options.sentences_lang or script.default_lang or "ko").strip().lower()
            text_overrides[override_lang] = {
                scene_id: " ".join(items) for scene_id, items in options.sentences.items() if items
            }
        build_options = BuildOptions(
            work_dir=project_dir / "build",
            out_dir=project_dir / "output",
            make_clips=not options.stills_only,
            keep_work=True,
            dry_run=options.dry_run,
            bgm=Path(options.bgm) if options.bgm else None,
            log=self._log_hook(job_id),
            layout=SubtitleLayout.coerce(saved_layout) if saved_layout else None,
            text_overrides=text_overrides,
        )

        outputs: list[dict[str, Any]] = []
        warnings: list[str] = list(script.validate())
        if options.sentences:
            known_scene_ids = {scene.id for scene in script.scenes}
            for scene_id in options.sentences:
                if scene_id not in known_scene_ids:
                    warnings.append(f"씬 '{scene_id}' 는 대본에 없어 주입한 문장을 무시했습니다.")
        total = max(1, len(langs))
        for index, lang in enumerate(langs, start=1):
            self.registry.update(
                job_id,
                progress=min(90, 10 + int((index - 1) / total * 80)),
                message=f"[{lang}] 빌드 중입니다.",
            )
            result = build_language(script, profile, lang, options=build_options)
            warnings.extend(result.warnings)
            outputs.append(
                {
                    "lang": lang,
                    "output_path": str(result.output_path),
                    "duration_s": round(result.duration_s, 3),
                    "subtitle_path": str(result.subtitle_path) if result.subtitle_path else None,
                    "scenes": len(result.scenes),
                    "dry_run": options.dry_run,
                }
            )
            self.registry.update(
                job_id,
                progress=min(95, 10 + int(index / total * 85)),
                message=f"[{lang}] 완료 ({result.duration_s:.1f}s)",
                outputs=list(outputs),
            )
        return outputs, warnings

    def _log_hook(self, job_id: str):
        state = {"count": 0}

        def _hook(message: str) -> None:
            state["count"] += 1
            job = self.registry.get(job_id)
            if job is None:
                return
            progress = min(92, max(8, job.get("progress") or 8))
            if state["count"] % 3 == 0:
                progress = min(92, progress + 1)
            self.registry.update(
                job_id,
                progress=progress,
                message=str(message)[:300],
            )

        return _hook


# ---------------------------------------------------------------------------
def pipeline_available(repo_root: str | Path | None = None) -> bool:
    """``src.pipeline`` 을 쓸 수 있는지(파이프라인 코드가 있는 브랜치인지).

    먼저 ``src/pipeline.py`` 파일 존재를 본다(서버를 저장소 루트에서 띄우는 일반적인 경우를
    확실하게 판별). 다른 곳에 설치된 패키지도 있으므로 import 가능 여부를 마지막에 확인한다.
    """
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    src_dir = root / "src"
    if (src_dir / "pipeline.py").is_file() and (src_dir / "models.py").is_file():
        return True
    _ensure_on_path(root)
    try:
        return importlib.util.find_spec("src.pipeline") is not None
    except (ImportError, ValueError):  # 깨진 패키지/네임스페이스 충돌
        return False


def _ensure_on_path(repo_root: Path) -> None:
    root = str(Path(repo_root).resolve())
    if root not in sys.path:
        sys.path.insert(0, root)


def _normalize_mode(value: str | None) -> str:
    mode = str(value or MODE_AUTO).strip().lower()
    if mode not in MODES:
        raise ValueError(f"렌더 모드는 {', '.join(MODES)} 중 하나여야 합니다: {value!r}")
    return mode


def _success_message(outputs: list[dict[str, Any]], *, dry_run: bool) -> str:
    if dry_run:
        return "드라이런(타임라인만 계산)으로 마쳤습니다. 영상 파일은 생성되지 않습니다."
    if not outputs:
        return "렌더는 끝났지만 산출물이 없습니다."
    summary = ", ".join(f"{item['lang']} {item['duration_s']}s" for item in outputs)
    return f"렌더 완료: {summary}"


def _copy(job: Mapping[str, Any]) -> dict[str, Any]:
    """리스트/딕셔너리까지 얕게 복사해 호출자가 상태를 건드리지 못하게 한다."""
    copied = dict(job)
    copied["outputs"] = [dict(item) for item in job.get("outputs") or []]
    copied["warnings"] = list(job.get("warnings") or [])
    copied["request"] = dict(job.get("request") or {})
    return copied
