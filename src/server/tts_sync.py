"""대본(story.json) -> 문장 타임코드 어댑터 (``POST /api/projects/{id}/tts-sync`` 의 본체).

이 모듈은 HTTP 를 모르고, 파이프라인 패키지(``src.models``/``src.providers``)도 **함수 안에서만**
import 한다. 그래야 서버만 있는 배포(파이프라인 코드가 없는 브랜치)에서도 API 가 뜨고,
실제 호출 때만 "왜 안 되는지"를 사람이 읽을 수 있는 오류로 돌려준다.

하는 일
    1. ``story.json`` + 편 메타(프로필)를 읽어 장면별 ``SceneText`` 를 만든다.
    2. ``cached_sentence`` TTS 로 문장별 타임코드를 받는다(바뀐 문장만 합성, 나머지는 캐시).
    3. ``TTSSyncResult`` 를 dict 로 돌려준다(UI 3단계 타임코드표 / 4단계 컷 길이).

외부 키/네트워크 없는 경로
    * ``inner="silent"`` (또는 프로필 ``tts.options.inner``) 이면 오프라인 길이 어림으로 동작한다.
    * 이미 나눈 문장은 ``sentences={scene_id: [...]}`` 로 주입할 수 있다(사람/에이전트 경로).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from .schema import StoryValidationError, normalize_lang, resolve_text


class PipelineFeatureUnavailable(RuntimeError):
    """이 배포에 파이프라인 패키지(src.models/providers/profile)가 없을 때(503)."""


class EngineUnavailable(RuntimeError):
    """TTS 엔진을 실제로 쓸 수 없을 때(설치/키/네트워크 문제, 502)."""

    def __init__(self, message: str, *, engine: str = "") -> None:
        super().__init__(message)
        self.engine = engine


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _prepare_paths() -> None:
    root = str(_repo_root())
    if root not in sys.path:
        sys.path.insert(0, root)


def build_scene_texts(
    story: Mapping[str, Any],
    *,
    lang: str,
    sentences: Mapping[str, Sequence[str]] | None = None,
    scene_durations: Mapping[str, Any] | None = None,
) -> list[Any]:
    """``story.json`` 을 장면별 ``SceneText`` 목록으로 바꾼다(문장 주입/길이 힌트 반영)."""
    _prepare_paths()
    try:
        from src.models import SceneText  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001 - 어떤 이유든 서버는 이유를 알려 준다
        raise PipelineFeatureUnavailable(f"src.models 을 불러올 수 없습니다: {exc}") from exc

    scenes_raw = story.get("scenes") or []
    if not scenes_raw:
        raise StoryValidationError("대본에 scenes 가 없습니다.")
    overrides = {str(key): value for key, value in dict(sentences or {}).items()}
    durations = {str(key): value for key, value in dict(scene_durations or {}).items()}

    items: list[Any] = []
    for index, scene in enumerate(scenes_raw, start=1):
        if not isinstance(scene, Mapping):
            raise StoryValidationError(f"scenes[{index}] 는 객체여야 합니다.")
        scene_id = str(scene.get("id") or f"scene_{index:02d}")
        text = resolve_text(scene.get("narration"), lang)
        if not text.strip():
            raise StoryValidationError(f"scene '{scene_id}' 에 '{lang}' 나레이션이 없습니다.")
        hint_raw = durations.get(scene_id, scene.get("duration_hint_s", scene.get("duration_s")))
        hint: float | None = None
        if hint_raw not in (None, ""):
            try:
                hint = float(hint_raw)
            except (TypeError, ValueError) as exc:
                raise StoryValidationError(f"scene '{scene_id}' 의 길이 힌트는 숫자여야 합니다: {hint_raw!r}") from exc
            if hint <= 0:
                raise StoryValidationError(f"scene '{scene_id}' 의 길이 힌트는 0보다 커야 합니다.")
        injected = tuple(str(item).strip() for item in (overrides.get(scene_id) or []) if str(item).strip())
        items.append(SceneText(scene_id=scene_id, text=text, hint_duration_s=hint, index=index, sentences=injected))
    return items


def _resolve_inner(profile: Any, inner: str | None) -> str:
    """실제 합성 엔진 이름 — 요청 > 프로필(``cached_sentence`` 면 그 inner) > edge_tts."""
    if inner:
        return str(inner).strip()
    provider = str(getattr(getattr(profile, "tts", None), "provider", "") or "").strip()
    options = dict(getattr(getattr(profile, "tts", None), "options", {}) or {})
    if provider and provider not in ("cached_sentence", "cached", "sentence_cache"):
        return provider
    return str(options.get("inner") or "edge_tts").strip()


def sync_project(
    store: Any,
    project_id: str,
    *,
    lang: str | None = None,
    profile: str | None = None,
    inner: str | None = None,
    speed: float | None = None,
    voice: str | None = None,
    force: bool = False,
    scene_durations: Mapping[str, Any] | None = None,
    sentences: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """문장 타임코드를 만들고 ``TTSSyncResult.to_dict()`` 를 돌려준다(대본은 바꾸지 않는다)."""
    _prepare_paths()
    try:
        from src.models import SentenceTiming  # noqa: F401  (계약 로딩 확인)
        from src.profile import ProfileError, load_profile
        from src.providers.tts import TTSError, create_tts
    except Exception as exc:  # noqa: BLE001
        raise PipelineFeatureUnavailable(f"TTS 파이프라인을 불러올 수 없습니다: {exc}") from exc

    detail = store.get_project(project_id)
    story = store.get_story(project_id)
    resolved_lang = normalize_lang(lang) or normalize_lang(story.get("default_lang")) or "ko"
    profile_id = str(profile or detail.get("profile") or "").strip()
    try:
        loaded = load_profile(profile_id) if profile_id else None
    except (ProfileError, OSError) as exc:
        raise StoryValidationError(f"프로필을 읽을 수 없습니다({profile_id}): {exc}") from exc
    if loaded is None:
        raise StoryValidationError("프로필 id 가 비어 있습니다.")

    engine = _resolve_inner(loaded, inner)
    if speed is not None:
        try:
            speed_value = float(speed)
        except (TypeError, ValueError) as exc:
            raise StoryValidationError(f"speed 는 숫자여야 합니다: {speed!r}") from exc
        if not 0.5 <= speed_value <= 2.0:
            raise StoryValidationError(f"speed 는 0.5~2.0 사이여야 합니다(1.0 = 원속): {speed!r}")
        speed = speed_value
    scenes = build_scene_texts(story, lang=resolved_lang, sentences=sentences, scene_durations=scene_durations)
    known_ids = {item.scene_id for item in scenes}
    warnings: list[str] = []
    for key in dict(scene_durations or {}):
        if str(key) not in known_ids:
            warnings.append(f"씬 '{key}' 는 대본에 없어 길이 힌트를 무시했습니다.")
    for key in dict(sentences or {}):
        if str(key) not in known_ids:
            warnings.append(f"씬 '{key}' 는 대본에 없어 주입한 문장을 무시했습니다.")

    project_dir = store.project_dir(project_id)
    cache_dir = project_dir / "tts_cache"
    out_dir = project_dir / "build" / "tts" / resolved_lang
    try:
        engine_tts = create_tts(
            "cached_sentence",
            loaded.tts,
            inner=engine,
            cache_dir=cache_dir,
            speed=speed,
        )
        ok, reason = engine_tts.available()
        if not ok:
            raise EngineUnavailable(
                f"TTS 엔진 '{engine}' 을 쓸 수 없습니다: {reason}",
                engine=engine,
            )
        result = engine_tts.synthesize_timeline(
            scenes,
            resolved_lang,
            out_dir,
            voice=voice,
            speed=speed,
            force=force,
            profile=profile_id,
            # 렌더(pipeline.build_language)와 같은 패딩을 넣어야 타임코드가 실제 mp4 길이와 맞는다.
            head_padding_s=float(getattr(loaded.audio, "head_padding_s", 0.0) or 0.0),
            tail_padding_s=float(getattr(loaded.audio, "tail_padding_s", 0.0) or 0.0),
        )
    except TTSError as exc:
        raise EngineUnavailable(f"TTS 합성에 실패했습니다({engine}): {exc}", engine=engine) from exc
    except StoryValidationError:
        raise
    except EngineUnavailable:
        raise

    data = result.to_dict()
    data["project_id"] = project_id
    data["scene_count"] = len(result.scenes)
    data["episode_step"] = 3
    data["warnings"] = [*warnings, *data.get("warnings", [])]
    return data
