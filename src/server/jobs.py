"""백그라운드 렌더링 잡 큐.

``POST /api/projects/{id}/render`` 는 즉시 ``job_id`` 를 돌려주고, 실제 렌더는 이 모듈의
워커 스레드에서 돈다. 진행 상황은 ``GET /api/jobs/{job_id}`` 로 본다.

파이프라인(``src.pipeline``)을 쓸 수 없거나 모의 모드일 때
    서버만 있는 브랜치이거나 ``SHORTS_RENDER_MODE=mock`` 이면 요청을 실패로 돌려세우지 않고,
    상태를 ``unavailable`` 로 마감하며 이유와 해결 방법을 ``message`` 에 담는다.
    (영상이 만들어진 것처럼 보이는 ``succeeded`` 는 절대 쓰지 않는다.)
    ``SHORTS_RENDER_MODE=pipeline`` 으로 고정하면 이 폴백 없이 실패로 끝난다.

동시성·취소·타임아웃
    * 실행은 ``ThreadPoolExecutor`` 로 제한한다(``SHORTS_RENDER_WORKERS``, 기본 2). 잡마다
      스레드를 무제한으로 만들지 않는다.
    * 작업 폴더는 **잡마다** ``projects/{id}/build/{job_id}`` 다. 같은 프로젝트를 동시에 두 번
      렌더해도 클립·자막 파일이 서로를 덮어쓰지 않는다(최종 mp4 는 ``projects/{id}/output``).
    * ``DELETE /api/jobs/{id}``(또는 ``POST /api/jobs/{id}/cancel``)로 취소한다. 대기 중이면 즉시
      ``cancelled``, 실행 중이면 ``cancel_requested`` 를 세우고 다음 단계(장면 경계)에서 멈춘다.
    * 외부 실행(papercraft capture)에는 타임아웃이 걸린다(``SHORTS_PAPERCRAFT_TIMEOUT``).
* 렌더가 실패하면(취소 제외) 편 상태를 ``blocked`` 로 바꾸고 ``blocked_reason`` 에
  ``[설정]``/``[엔진]``/``[렌더]`` + 사유 요약을 남긴다(홈의 '막힌 편' 배너). ``SHORTS_AUTO_BLOCK=0``
  으로 끌 수 있고, 이미 ``done``/``trash`` 인 편은 건드리지 않는다.

잡 상태는 ``projects/{id}/jobs/{job_id}.json`` 에도 남는다(서버를 재시작해도 완료/실패 이력을
``GET /api/jobs`` 로 볼 수 있다). 산출물 경로와 상태는 ``projects/{id}/build/{job_id}`` ·
``projects/{id}/output`` 아래 파일로 남는다.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import sys
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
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
STATUS_CANCELLED = "cancelled"

#: 더 이상 진행되지 않는 상태(폴링을 멈춰도 되는 시점).
TERMINAL_STATUSES = (STATUS_SUCCEEDED, STATUS_FAILED, STATUS_UNAVAILABLE, STATUS_CANCELLED)

WORKERS_ENV = "SHORTS_RENDER_WORKERS"
DEFAULT_WORKERS = 2

#: 잡별 작업 폴더·이력이 놓이는 하위 폴더 이름.
BUILD_DIRNAME = "build"
JOBS_DIRNAME = "jobs"

AUTO_BLOCK_ENV = "SHORTS_AUTO_BLOCK"
KEEP_WORK_ENV = "SHORTS_KEEP_WORK"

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
    scene_ids: list[str] | None = None  #: 고른 씬만 다시 렌더(부분 렌더). 생략하면 전체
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
        raw_scene_ids = payload.get("scene_ids")
        if isinstance(raw_scene_ids, str):
            scene_ids = [item.strip() for item in raw_scene_ids.replace(",", " ").split() if item.strip()]
        elif isinstance(raw_scene_ids, list):
            scene_ids = [str(item).strip() for item in raw_scene_ids if str(item).strip()]
        else:
            scene_ids = None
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
            "scene_ids",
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
            scene_ids=scene_ids or None,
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
        if self.scene_ids:
            data["scene_ids"] = list(self.scene_ids)
        if self.extra:
            data["extra"] = dict(self.extra)
        return data


class JobRegistry:
    """잡 상태 보관소(스레드 안전, 최근 N개만 유지).

    ``store`` 를 주면 잡 상태를 ``projects/{id}/jobs/{job_id}.json`` 에도 쓰고, 메모리에 없는
    잡은 디스크에서 찾는다(서버 재시작 후에도 이력 조회 가능). 저장 실패는 잡을 실패시키지
    않고 경고만 남긴다(기록은 부가 기능이다).
    """

    def __init__(self, max_jobs: int = 200, store: ProjectStore | None = None) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._lock = threading.RLock()
        self._max_jobs = max_jobs
        self._store = store
        self._persist_state: dict[str, tuple[float, str]] = {}

    # -- 공개 API -----------------------------------------------------------
    def create(
        self,
        project_id: str,
        request: Mapping[str, Any],
        *,
        mode: str,
        kind: str = "render",
    ) -> dict[str, Any]:
        """잡 하나를 만든다. ``kind`` 는 같은 큐를 쓰는 다른 작업(예: ``tts_sync``)을 구분한다."""
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        job = {
            "job_id": job_id,
            "project_id": project_id,
            "kind": kind,
            "status": STATUS_QUEUED,
            "progress": 0,
            "mode": mode,
            "message": "대기열에 등록되었습니다.",
            "outputs": [],
            "warnings": [],
            "error": None,
            "cancel_requested": False,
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
            self._persist(job)
        return _copy(job)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                return _copy(job)
        stored = self._load_from_disk(job_id)
        return stored

    def update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            job.update(fields)
            self._persist(job)
            return _copy(job)

    def list(self, project_id: str | None = None, limit: int = 50, kind: str | None = None) -> list[dict[str, Any]]:
        """최신순 목록. ``kind`` 를 주면 그 종류(render/tts_sync)만. 메모리에 없는 잡은 디스크 이력에서 채운다."""
        with self._lock:
            items = [self._jobs[job_id] for job_id in reversed(self._order)]
            seen = {job["job_id"] for job in items}
            for job in self._load_project_history(project_id):
                if job["job_id"] not in seen:
                    items.append(job)
        if project_id:
            items = [job for job in items if job["project_id"] == project_id]
        if kind:
            items = [job for job in items if str(job.get("kind") or "render") == kind]
        items.sort(key=lambda job: str(job.get("created_at") or ""), reverse=True)
        return [_copy(job) for job in items[:limit]]

    def latest_for(self, project_id: str, kind: str | None = None) -> dict[str, Any] | None:
        jobs = self.list(project_id=project_id, limit=1, kind=kind)
        return jobs[0] if jobs else None

    # -- 취소 ---------------------------------------------------------------
    def cancel(self, job_id: str) -> dict[str, Any] | None:
        """취소를 요청한다. 대기 중이면 바로 ``cancelled``, 실행 중이면 플래그만 세운다.

        이미 끝난 잡은 그대로 돌려준다(호출부가 ``cancel_requested`` 와 ``status`` 로 판단).
        없는 잡은 ``None``.
        """
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return self._load_from_disk(job_id)
            if job.get("status") in TERMINAL_STATUSES:
                return _copy(job)
            job["cancel_requested"] = True
            if job.get("status") == STATUS_QUEUED:
                job.update(
                    status=STATUS_CANCELLED,
                    progress=0,
                    message="취소되었습니다. (아직 시작하지 않았습니다)",
                    finished_at=utc_now(),
                )
            else:
                job["message"] = "취소 요청을 받았습니다. 다음 단계에서 멈춥니다."
            self._persist(job, force=True)
            return _copy(job)

    def cancel_requested(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            return bool(job.get("cancel_requested"))

    # -- 영속화 -------------------------------------------------------------
    def jobs_dir(self, project_id: str) -> Path | None:
        if self._store is None:
            return None
        try:
            return self._store.project_dir(project_id) / JOBS_DIRNAME
        except Exception:  # noqa: BLE001 - 잘못된 project_id 는 저장할 곳이 없다
            return None

    def job_path(self, project_id: str, job_id: str) -> Path | None:
        folder = self.jobs_dir(project_id)
        return folder / f"{job_id}.json" if folder is not None else None

    def _persist(self, job: Mapping[str, Any], *, force: bool = False) -> None:
        """잡 상태를 디스크에 쓴다. 진행률 갱신은 0.5초에 한 번만(상태가 바뀌면 항상)."""
        if self._store is None:
            return
        job_id = str(job.get("job_id") or "")
        status = str(job.get("status") or "")
        now = time.monotonic()
        last = self._persist_state.get(job_id)
        if not force and last is not None and status == last[1] and now - last[0] < 0.5:
            return
        self._persist_state[job_id] = (now, status)
        path = self.job_path(str(job.get("project_id") or ""), job_id)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(_copy(job), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            os.replace(tmp, path)
        except OSError as exc:  # 디스크 가득·권한 문제로 잡 자체를 망치지 않는다
            log.warning("잡 상태를 저장하지 못했습니다: %s (%s)", path, exc)

    def _load_from_disk(self, job_id: str) -> dict[str, Any] | None:
        if self._store is None:
            return None
        try:
            projects = [path for path in self._store.root.iterdir() if path.is_dir()]
        except OSError:
            return None
        for project in projects:
            path = project / JOBS_DIRNAME / f"{job_id}.json"
            job = _read_job_file(path)
            if job is not None:
                return job
        return None

    def _load_project_history(self, project_id: str | None) -> list[dict[str, Any]]:
        if self._store is None:
            return []
        try:
            projects = (
                [self._store.project_dir(project_id)]
                if project_id
                else [path for path in self._store.root.iterdir() if path.is_dir()]
            )
        except Exception:  # noqa: BLE001 - 없는 프로젝트/권한 문제
            return []
        jobs: list[dict[str, Any]] = []
        for project in projects:
            folder = project / JOBS_DIRNAME
            if not folder.is_dir():
                continue
            for path in folder.glob("*.json"):
                job = _read_job_file(path)
                if job is not None:
                    jobs.append(job)
        return jobs


class PipelineUnavailable(RuntimeError):
    """파이프라인 모듈이 없는데 실제 렌더를 요구했을 때."""


class JobCancelled(RuntimeError):
    """취소 요청을 받아 잡을 중간에 멈출 때(실패가 아니라 ``cancelled``)."""


class RenderRunner:
    """프로젝트 하나를 백그라운드로 렌더하는 실행기.

    워커 수는 ``max_workers``(기본 ``SHORTS_RENDER_WORKERS`` 또는 2)로 제한한다. 작업 폴더는
    잡마다 ``projects/{id}/build/{job_id}`` 이므로 같은 편을 동시에 렌더해도 파일이 섞이지 않는다.
    """

    def __init__(
        self,
        store: ProjectStore,
        *,
        registry: JobRegistry | None = None,
        repo_root: str | Path | None = None,
        mode: str | None = None,
        max_workers: int | None = None,
    ) -> None:
        self.store = store
        self.registry = registry or JobRegistry(store=store)
        self.repo_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
        self.mode = _normalize_mode(mode or os.environ.get("SHORTS_RENDER_MODE") or MODE_AUTO)
        self.max_workers = _resolve_workers(max_workers)
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix="render",
        )

    # -- API ---------------------------------------------------------------
    def submit(self, project_id: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """잡을 등록하고 즉시 상태를 돌려준다. 없는 프로젝트면 ``ProjectNotFound``."""
        story = self.store.get_story(project_id)  # 존재 확인(없으면 ProjectNotFound)
        options = RenderOptions.from_payload(payload)
        if options.scene_ids:
            known_ids = [str(scene.get("id")) for scene in story.get("scenes") or []]
            unknown = [item for item in options.scene_ids if item not in known_ids]
            if unknown:
                raise ValueError(
                    f"대본에 없는 씬입니다: {', '.join(unknown)} (사용 가능: {', '.join(known_ids)})"
                )
        # 요청에 프로필이 없으면 프로젝트 편 프로필을 따른다(관제실·에이전트 경로).
        options.resolve_profile(story)
        if options.layout:
            # 요청에 실린 자막 위치·블러를 프로젝트 저장값으로 남긴다(다음 렌더도 같은 자리).
            self.store.save_render_layout(project_id, options.layout)
        resolved = self._resolve_mode(options.mode)
        job = self.registry.create(project_id, options.to_dict(), mode=resolved)
        self._executor.submit(self._run, job["job_id"], project_id, options, resolved)
        return job

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        """잡 취소(없는 잡은 ``None``). 대기 중이면 즉시 끝나고, 실행 중이면 다음 단계에서 멈춘다."""
        return self.registry.cancel(job_id)

    def shutdown(self, wait: bool = False) -> None:
        """워커를 정리한다(앱 종료·테스트 뒷정리용)."""
        self._executor.shutdown(wait=wait, cancel_futures=True)

    def work_dir_for(self, project_id: str, job_id: str) -> Path:
        """잡 하나의 작업 폴더 — 같은 프로젝트의 동시 렌더가 서로를 덮어쓰지 않는 자리."""
        return self.store.project_dir(project_id) / BUILD_DIRNAME / job_id

    # -- 내부 ---------------------------------------------------------------
    def _finish_cancelled(self, job_id: str, message: str = "사용자 요청으로 취소되었습니다.") -> None:
        self.registry.update(
            job_id,
            status=STATUS_CANCELLED,
            message=message,
            finished_at=utc_now(),
        )

    def _run(self, job_id: str, project_id: str, options: RenderOptions, mode: str) -> None:
        if self.registry.cancel_requested(job_id):
            self._finish_cancelled(job_id, "취소되었습니다. (시작 전에 취소 요청을 받았습니다)")
            return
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
            if self.registry.cancel_requested(job_id):
                # 마지막 단계에서 취소를 받았으면 성공으로 세지 않는다.
                self._finish_cancelled(job_id, "취소되었습니다. (렌더 마무리 단계에서 중단)")
                return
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
        except JobCancelled as exc:
            log.info("렌더 잡 취소: %s (%s)", job_id, exc)
            # 취소된 렌더의 반쪽 중간물은 쓸모가 없다 — 지운다.
            self._discard_work_dir(project_id, job_id)
            self._finish_cancelled(job_id, f"취소되었습니다: {exc}" if str(exc) else "사용자 요청으로 취소되었습니다.")
        except Exception as exc:  # noqa: BLE001 - 잡 실패는 상태로 남긴다
            log.exception("렌더 잡 실패: %s", job_id)
            if not _env_flag(KEEP_WORK_ENV, default=True):
                self._discard_work_dir(project_id, job_id)
            blocked, blocked_reason = self._mark_blocked(project_id, exc)
            self.registry.update(
                job_id,
                status=STATUS_FAILED,
                error=f"{type(exc).__name__}: {exc}",
                message=(
                    f"렌더에 실패해 편을 '막힘'으로 표시했습니다: {blocked_reason}"
                    if blocked
                    else f"렌더에 실패했습니다: {exc}"
                ),
                traceback=traceback.format_exc(limit=8),
                blocked=blocked,
                blocked_reason=blocked_reason,
                finished_at=utc_now(),
            )

    # -- 실패 -> 막힘 -------------------------------------------------------
    def _discard_work_dir(self, project_id: str, job_id: str) -> None:
        """이번 잡의 작업 폴더를 지운다(실패·취소된 반쪽 클립·자막 정리)."""
        import shutil

        try:
            shutil.rmtree(self.work_dir_for(project_id, job_id), ignore_errors=True)
        except OSError as exc:  # pragma: no cover - 권한/경합
            log.warning("작업 폴더를 지우지 못했습니다: %s (%s)", job_id, exc)

    def _mark_blocked(self, project_id: str, exc: BaseException) -> tuple[bool, str | None]:
        """사람이 풀어야 하는 실패를 편 상태 ``blocked`` 로 남긴다(홈의 '막힌 편' 배너).

        ``SHORTS_AUTO_BLOCK=0`` 이면 끔. 이미 ``done``/``trash`` 인 편은 사용자가 끝냈거나
        버린 것이므로 건드리지 않는다(실패 사실은 잡 상태에 남는다).
        """
        if not _env_flag(AUTO_BLOCK_ENV, default=True):
            return False, None
        kind = classify_failure(exc)
        reason = f"[{kind}] {exc}".strip()
        reason = reason[:240]
        try:
            story = self.store.get_story(project_id)
        except Exception as exc_read:  # noqa: BLE001 - 편을 못 읽으면 잡 상태만 남긴다
            log.warning("편 상태를 읽지 못해 막힘 표시를 건너뜁니다: %s (%s)", project_id, exc_read)
            return False, reason
        current = episode_status(story)
        if current in {"done", "trash"}:
            return False, reason
        try:
            self.store.update_episode(project_id, {"status": "blocked", "blocked_reason": reason})
        except Exception as exc_write:  # noqa: BLE001
            log.warning("편을 막힘으로 표시하지 못했습니다: %s (%s)", project_id, exc_write)
            return False, reason
        return True, reason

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
            # 잡마다 다른 작업 폴더: 동시 렌더가 클립·자막 파일을 덮어쓰지 않는다.
            work_dir=self.work_dir_for(project_id, job_id),
            out_dir=project_dir / "output",
            make_clips=not options.stills_only,
            keep_work=_env_flag(KEEP_WORK_ENV, default=True),
            dry_run=options.dry_run,
            bgm=Path(options.bgm) if options.bgm else None,
            log=self._log_hook(job_id),
            layout=SubtitleLayout.coerce(saved_layout) if saved_layout else None,
            scene_ids=list(options.scene_ids or []),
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
            if self.registry.cancel_requested(job_id):
                raise JobCancelled(f"[{lang}] 시작 전 취소")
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
                    "work_dir": str(result.work_dir) if result.work_dir else None,
                    # 드라이런은 렌더 산출물이 없으므로 계산한(선택한) 컷 수를 적는다.
                    "scenes": len(result.scenes) if not options.dry_run else len(options.scene_ids or script.scenes),
                    "scene_ids": list(options.scene_ids or []),
                    "partial": bool(options.scene_ids),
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
            if self.registry.cancel_requested(job_id):
                # 다음 장면 경계(합성·렌더 직전)에서 멈춘다 - 외부 프로세스를 강제로 죽이지 않는다.
                raise JobCancelled("장면 사이에서 멈췄습니다")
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
    partial = [item for item in outputs if item.get("partial")]
    if partial:
        count = len(partial[0].get("scene_ids") or [])
        return f"부분 렌더 완료({count}컷): {summary}"
    return f"렌더 완료: {summary}"


def episode_status(story: Mapping[str, Any] | None) -> str:
    """대본에 저장된 편 상태(``in_progress|done|blocked|trash``). 없으면 기본값."""
    from .schema import episode_meta

    try:
        return str(episode_meta(story if isinstance(story, Mapping) else {})["status"])
    except Exception:  # noqa: BLE001 - 이상한 대본이면 기본 상태로 본다
        return "in_progress"


def classify_failure(exc: BaseException) -> str:
    """잡 실패를 사람이 읽을 종류로 나눈다 — ``설정`` / ``엔진`` / ``렌더``.

    완벽한 분류가 아니라 운영자가 먼저 볼 곳을 알려 주는 어림값이다(문구 기반).
    프로필·경로 문제는 설정, TTS/음성은 엔진, 그 밖(ffmpeg·렌더러·합성)은 렌더로 본다.
    """
    text = f"{type(exc).__name__}: {exc}".lower()
    if isinstance(exc, PipelineUnavailable):
        return "설정"
    if "profile" in text or "프로필" in text:
        return "설정"
    if any(token in text for token in ("tts", "edge-tts", "공급자", "voice", "음성")):
        return "엔진"
    return "렌더"


def _resolve_workers(value: int | None = None) -> int:
    """동시 렌더 수 — 인자 > ``SHORTS_RENDER_WORKERS`` > 기본 2 (최소 1, 최대 16)."""
    raw: Any = value
    if raw is None or raw == "":
        raw = os.environ.get(WORKERS_ENV)
    try:
        workers = int(raw) if raw not in (None, "") else DEFAULT_WORKERS
    except (TypeError, ValueError):
        workers = DEFAULT_WORKERS
    return max(1, min(16, workers))


def _env_flag(name: str, *, default: bool) -> bool:
    """``0/false/off/no`` 면 False, ``1/true/on/yes`` 면 True, 없거나 이상하면 ``default``."""
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    text = str(raw).strip().lower()
    if text in {"0", "false", "off", "no", "n"}:
        return False
    if text in {"1", "true", "on", "yes", "y"}:
        return True
    return default


def _read_job_file(path: Path) -> dict[str, Any] | None:
    """``projects/{id}/jobs/{job_id}.json`` 을 읽는다(깨진 파일은 건너뜁니다)."""
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("잡 이력을 읽지 못해 건너뜁니다: %s (%s)", path, exc)
        return None
    if not isinstance(raw, Mapping):
        return None
    job = _copy(raw)
    job.setdefault("job_id", path.stem)
    job.setdefault("project_id", path.parent.parent.name)
    job.setdefault("outputs", [])
    job.setdefault("warnings", [])
    job.setdefault("request", {})
    job.setdefault("cancel_requested", False)
    return job


def _copy(job: Mapping[str, Any]) -> dict[str, Any]:
    """리스트/딕셔너리까지 얕게 복사해 호출자가 상태를 건드리지 못하게 한다."""
    copied = dict(job)
    copied["outputs"] = [dict(item) for item in job.get("outputs") or []]
    copied["warnings"] = list(job.get("warnings") or [])
    copied["request"] = dict(job.get("request") or {})
    return copied
