"""대본(story.json) 정규화·검증.

``projects/{id}/story.json`` 은 파이프라인의 ``src.models.StoryScript`` 가 그대로 읽을 수
있는 형식(slug / title / default_lang / scenes / bgm / meta)이어야 한다. 관제실·웹 UI 는
조금 느슨한 입력을 보내므로, 저장 직전에 이 모듈이 규격에 맞춰 정리한다.

정리 규칙
    * 다국어 텍스트는 ``{"ko": "...", "en": "..."}`` 형태로 통일한다(문자열 -> 기본 언어).
    * 씬 id 가 없으면 ``scene_01``, ``scene_02`` ... 를 붙이고, 중복은 거부한다.
    * 기본 언어 문장이 빠진 씬은 첫 번째 언어 문장으로 채운다(파이프라인 요구사항).
    * 파이프라인이 모르는 씬 키(확장 필드)는 그대로 보존한다.

검증 실패는 ``StoryValidationError`` 로 올리고, API 계층이 400 으로 변환한다.

검증은 API 계층에 맞춘 **엄격한** 판정(길이 제한, id 허용 문자 등)이고, 규칙 자체
(언어 정규화·slug·씬 예약 키)는 ``src.models`` 와 같아야 한다. 서버는 파이프라인 패키지
없이도 떠야 해서(다른 브랜치에 서버만 있는 경우) models 를 import 하지 않는다 대신,
두 규칙이 어긋나지 않는지를 ``tests/test_architecture_boundaries.py`` 가 확인한다.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

DEFAULT_LANG = "ko"
SCENE_ID_PREFIX = "scene"
MAX_TEXT_LEN = 4000

#: 프로젝트 폴더 이름으로 쓸 수 있는 id (경로 탈출 방지를 위해 ASCII 만 허용)
PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

#: 씬 확장 필드로 넘기면 안 되는 예약 키. ``src.models.SCENE_KNOWN_KEYS`` 와 같은 목록이며,
#: 두 벌이 어긋나지 않는지는 ``tests/test_architecture_boundaries.py`` 가 검사한다.
#: (서버는 파이프라인 패키지 없이도 떠야 해서 models 를 import 하지 않는다.)
SCENE_KNOWN_KEYS = {
    "id",
    "narration",
    "heading",
    "visual",
    "asset",
    "duration_hint_s",
    "duration_s",
    "mood",
    "transition",
    "notes",
}


class StoryValidationError(ValueError):
    """대본 JSON 이 파이프라인 규격이 아닐 때(400)."""


def slugify(value: Any) -> str:
    """제목 -> 슬러그. 한글은 유지하고 공백/기호만 정리한다(``src.models.slugify`` 와 같은 규칙)."""
    text = str(value or "").strip().lower()
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    text = re.sub(r"[\s_]+", "-", text).strip("-")
    return text or "shorts"


def project_id_from(value: Any, default_lang: str = DEFAULT_LANG) -> str:
    """제목/슬러그 -> 폴더 id.

    제목이 ``{언어: 문장}`` 이면 기본 언어를 먼저 보고, ASCII 슬러그가 가장 잘 나오는 문장을
    고른다(한글 제목 + 영어 제목이 같이 있으면 영어 쪽이 파일 이름이 된다).
    어느 것도 쓸 만한 슬러그를 못 만들면 ``shorts-xxxxxxxx`` 로 대체한다.
    """
    candidates: list[str] = []
    if isinstance(value, Mapping):
        key = normalize_lang(default_lang)
        if key in value:
            candidates.append(str(value[key]))
        candidates.extend(str(text) for lang, text in value.items() if normalize_lang(lang) != key)
    elif value is not None:
        candidates.append(str(value))

    best = ""
    for text in candidates:
        slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")[:60].strip("-")
        if len(slug) >= 2 and len(slug) > len(best):
            best = slug
    if best and PROJECT_ID_RE.match(best):
        return best
    import uuid

    return f"shorts-{uuid.uuid4().hex[:8]}"


def normalize_lang(code: Any) -> str:
    """``ko_KR`` / ``KO-kr`` -> ``ko-kr`` (``src.models.normalize_lang`` 과 같은 규칙)."""
    return str(code or "").strip().replace("_", "-").lower()


def is_valid_project_id(value: str) -> bool:
    return bool(PROJECT_ID_RE.match(str(value or "")))


def resolve_text(value: Any, lang: str, default: str = "") -> str:
    """정규화된 다국어 텍스트에서 ``lang`` 문장을 고른다(없으면 첫 문장)."""
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        key = normalize_lang(lang)
        if key in value:
            return str(value[key])
        primary = key.split("-")[0]
        for stored, text in value.items():
            if normalize_lang(stored).split("-")[0] == primary:
                return str(text)
        for text in value.values():
            return str(text)
    return default


def coerce_localized(
    raw: Any,
    default_lang: str,
    field: str,
    *,
    required: bool = False,
) -> dict[str, str] | None:
    """다국어 텍스트를 ``{언어: 문장}`` 으로 정리한다."""
    if raw is None:
        if required:
            raise StoryValidationError(f"{field} 이(가) 비어 있습니다.")
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            if required:
                raise StoryValidationError(f"{field} 이(가) 비어 있습니다.")
            return None
        return {default_lang: _clip(text, field)}
    if isinstance(raw, Mapping):
        cleaned: dict[str, str] = {}
        for key, value in raw.items():
            if value is None:
                continue
            text = str(value).strip()
            if not text:
                continue
            cleaned[normalize_lang(key) or default_lang] = _clip(text, field)
        if not cleaned:
            if required:
                raise StoryValidationError(f"{field} 이(가) 비어 있습니다.")
            return None
        return cleaned
    raise StoryValidationError(f"{field} 은 문자열 또는 {{언어: 문자열}} 이어야 합니다: {raw!r}")


def normalize_title(raw: Any, default_lang: str, fallback: str) -> dict[str, str]:
    """제목을 정리하고 기본 언어 문장을 반드시 채운다(파이프라인과 같은 규칙)."""
    title = coerce_localized(raw, default_lang, "title") or {}
    if not title:
        title = {default_lang: fallback}
    if default_lang not in title:
        title[default_lang] = resolve_text(title, default_lang, fallback)
    return title


def normalize_scene(raw: Any, index: int, default_lang: str) -> dict[str, Any]:
    """씬 하나를 정리한다. 확장 필드는 보존한다."""
    if not isinstance(raw, Mapping):
        raise StoryValidationError(f"scenes[{index}] 는 객체여야 합니다: {raw!r}")

    scene_id = str(raw.get("id") or "").strip()
    if not scene_id:
        scene_id = f"{SCENE_ID_PREFIX}_{index:02d}"
    if "/" in scene_id or "\\" in scene_id or len(scene_id) > 64:
        raise StoryValidationError(f"씬 id 로 쓸 수 없는 값입니다: {scene_id!r}")

    narration = coerce_localized(raw.get("narration"), default_lang, f"scene '{scene_id}' narration", required=True)

    hint_raw = raw.get("duration_hint_s", raw.get("duration_s"))
    duration_hint: float | None = None
    if hint_raw not in (None, ""):
        try:
            duration_hint = float(hint_raw)
        except (TypeError, ValueError) as exc:
            raise StoryValidationError(f"scene '{scene_id}' 의 duration_hint_s 는 숫자여야 합니다: {hint_raw!r}") from exc
        if duration_hint <= 0:
            raise StoryValidationError(f"scene '{scene_id}' 의 duration_hint_s 는 0보다 커야 합니다.")

    scene: dict[str, Any] = {
        "id": scene_id,
        "narration": narration,
    }
    for field in ("heading", "visual", "asset"):
        text = coerce_localized(raw.get(field), default_lang, f"scene '{scene_id}' {field}")
        if text:
            scene[field] = text
    if duration_hint is not None:
        scene["duration_hint_s"] = duration_hint
    scene["mood"] = str(raw.get("mood") or "day")
    scene["transition"] = str(raw.get("transition") or "fade")
    notes = str(raw.get("notes") or "").strip()
    if notes:
        scene["notes"] = notes

    for key, value in raw.items():
        if key not in SCENE_KNOWN_KEYS:
            scene[key] = value
    return scene


def normalize_story(raw: Any, *, project_id: str | None = None) -> dict[str, Any]:
    """대본 JSON 전체를 파이프라인 규격으로 정리한다."""
    if not isinstance(raw, Mapping):
        raise StoryValidationError("대본 JSON 최상위는 객체여야 합니다.")

    default_lang = normalize_lang(raw.get("default_lang")) or DEFAULT_LANG
    slug = str(raw.get("slug") or "").strip() or slugify(resolve_text(raw.get("title"), default_lang) or project_id or "shorts")
    title = normalize_title(raw.get("title"), default_lang, slug)

    scenes_raw = raw.get("scenes")
    if scenes_raw in (None, []):
        raise StoryValidationError("scenes 배열이 필요합니다(최소 1개).")
    if not isinstance(scenes_raw, list):
        raise StoryValidationError("scenes 는 배열이어야 합니다.")

    scenes = [normalize_scene(item, index, default_lang) for index, item in enumerate(scenes_raw, start=1)]

    seen: set[str] = set()
    for scene in scenes:
        if scene["id"] in seen:
            raise StoryValidationError(f"씬 id 가 중복됩니다: {scene['id']}")
        seen.add(scene["id"])

    # 기본 언어 문장이 빠진 씬은 첫 문장으로 채워 파이프라인이 거부하지 않게 한다.
    for scene in scenes:
        narration = scene["narration"]
        if default_lang not in narration:
            narration[default_lang] = resolve_text(narration, default_lang)

    story: dict[str, Any] = {
        "slug": slug,
        "title": title,
        "default_lang": default_lang,
        "scenes": scenes,
    }
    bgm = coerce_localized(raw.get("bgm"), default_lang, "bgm")
    if bgm:
        story["bgm"] = bgm

    meta_raw = raw.get("meta")
    if meta_raw is not None and not isinstance(meta_raw, Mapping):
        raise StoryValidationError("meta 는 객체여야 합니다.")
    if meta_raw:
        story["meta"] = dict(meta_raw)
    return story


def story_languages(story: Mapping[str, Any]) -> list[str]:
    """기본 언어를 맨 앞에 둔 언어 목록."""
    order: list[str] = []
    default_lang = normalize_lang(story.get("default_lang")) or DEFAULT_LANG
    order.append(default_lang)
    for source in [story.get("title")] + [scene.get("narration") for scene in story.get("scenes") or []]:
        if isinstance(source, Mapping):
            for lang in source:
                key = normalize_lang(lang)
                if key and key not in order:
                    order.append(key)
    return order


def display_title(story: Mapping[str, Any], fallback: str = "") -> str:
    default_lang = normalize_lang(story.get("default_lang")) or DEFAULT_LANG
    return resolve_text(story.get("title"), default_lang, fallback or str(story.get("slug") or ""))


def _clip(text: str, field: str) -> str:
    if len(text) > MAX_TEXT_LEN:
        raise StoryValidationError(f"{field} 문장이 너무 깁니다({len(text)}자, 최대 {MAX_TEXT_LEN}자).")
    return text
