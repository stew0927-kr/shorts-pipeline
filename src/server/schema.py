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

# ---------------------------------------------------------------------------
# 편(Episode) 상태 — ``src.models`` 와 같은 규칙이어야 한다
# ---------------------------------------------------------------------------
#: 서버는 파이프라인 패키지(``src.models``) 없이도 떠야 해서 규칙을 여기에 한 번 더 둔다.
#: 두 벌이 어긋나지 않는지는 ``tests/test_architecture_boundaries.py`` 가 검사한다.
EPISODE_STATUSES = ("in_progress", "done", "blocked", "trash")
EPISODE_STATUS_DEFAULT = "in_progress"
EPISODE_STATUS_LABELS = {
    "in_progress": "진행 중",
    "done": "완료",
    "blocked": "막힘",
    "trash": "휴지통",
}
EPISODE_STEPS = (1, 2, 3, 4, 5, 6)
EPISODE_STEP_DEFAULT = 1
EPISODE_STEP_LABELS = {1: "주제·링크", 2: "소재", 3: "대본·음성", 4: "자동편집", 5: "썸네일·제목", 6: "내보내기"}
EPISODE_META_FIELDS = ("status", "step", "blocked_reason", "profile")
DEFAULT_PROFILE = "myth_papercraft"

#: 편 상태가 저장되는 자리(``story.json`` -> ``meta.control_room.episode``).
CONTROL_ROOM_NAMESPACE = "control_room"
EPISODE_META_KEY = "episode"

# ---------------------------------------------------------------------------
# 렌더 배치(자막 위치·원어 자막 블러) — ``src.models`` 와 같은 규칙이어야 한다
# ---------------------------------------------------------------------------
#: 렌더 배치가 저장되는 자리(``story.json`` -> ``meta.control_room.render``).
RENDER_LAYOUT_KEY = "render"
RENDER_LAYOUT_FIELDS = ("subtitle_y", "blur_original_subtitles", "blur_box")
BLUR_MODES = ("blur", "band")
BLUR_MODE_DEFAULT = "blur"
BLUR_BOX_FIELDS = ("x", "y", "width", "height", "mode", "strength")
DEFAULT_SUBTITLE_Y = 0.82
DEFAULT_BLUR_BOX = {
    "x": 0.0,
    "y": 0.74,
    "width": 1.0,
    "height": 0.18,
    "mode": BLUR_MODE_DEFAULT,
    "strength": 24.0,
}

# ---------------------------------------------------------------------------
# 계획서 팔레트(P2-3) — ``src.models`` 와 같은 규칙이어야 한다
# ---------------------------------------------------------------------------
#: 계획서가 저장되는 자리(``story.json`` -> ``meta.control_room.plan``).
PLAN_META_KEY = "plan"
PALETTE_ROLES = (
    "page",
    "page_dark",
    "ground_light",
    "ground_dark",
    "subject",
    "subject_dark",
    "accent",
    "accent_alt",
    "ink",
    "edge_light",
    "haze",
    "leak",
    "key_light",
)
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def plan_from_meta(meta: Any) -> dict[str, Any] | None:
    """``meta.control_room.plan`` (계획서 또는 요약)을 꺼낸다(없으면 None)."""
    if not isinstance(meta, Mapping):
        return None
    control = meta.get(CONTROL_ROOM_NAMESPACE)
    if not isinstance(control, Mapping):
        return None
    raw = control.get(PLAN_META_KEY)
    return dict(raw) if isinstance(raw, Mapping) else None


def plan_palette_name(plan: Any) -> str:
    """계획서 팔레트 프리셋 이름(없으면 빈 문자열)."""
    if not isinstance(plan, Mapping):
        return ""
    palette = plan.get("palette")
    if not isinstance(palette, Mapping):
        return ""
    return str(palette.get("name") or "").strip()


def plan_palette_colors(plan: Any) -> dict[str, str]:
    """계획서 팔레트에서 렌더러가 아는 역할 키 + 올바른 hex 만 꺼낸다."""
    if not isinstance(plan, Mapping):
        return {}
    palette = plan.get("palette")
    if not isinstance(palette, Mapping):
        return {}
    colors: Mapping[str, Any] = palette.get("colors") if isinstance(palette.get("colors"), Mapping) else palette
    found: dict[str, str] = {}
    for role in PALETTE_ROLES:
        value = colors.get(role)
        if isinstance(value, str) and _HEX_COLOR_RE.match(value.strip()):
            found[role] = value.strip()
    return found


def resolve_render_palette(profile_palette: Any, plan: Any) -> tuple[dict[str, str], list[str]]:
    """렌더 팔레트 = 프로필 색 + 계획서 색(계획서 우선) + 적용 경고."""
    merged = {str(key): str(value) for key, value in dict(profile_palette or {}).items()}
    colors = plan_palette_colors(plan)
    if not colors:
        return merged, []
    changed = [role for role, value in colors.items() if merged.get(role) != value]
    merged.update(colors)
    if not changed:
        return merged, []
    name = plan_palette_name(plan) or "custom"
    return merged, [f"계획서 팔레트 '{name}' 를 렌더에 적용했습니다(프로필 색 {len(changed)}개 대체)."]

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


# ---------------------------------------------------------------------------
# 편 상태
# ---------------------------------------------------------------------------
def normalize_episode_status(value: Any, *, strict: bool = False, default: str = EPISODE_STATUS_DEFAULT) -> str:
    """``in_progress|done|blocked|trash`` 로 정규화(``src.models`` 와 같은 규칙)."""
    text = str(value or "").strip().lower()
    if text in EPISODE_STATUSES:
        return text
    if strict:
        raise StoryValidationError(
            f"편 상태(status)는 {', '.join(EPISODE_STATUSES)} 중 하나여야 합니다: {value!r}"
        )
    return default


def normalize_episode_step(value: Any, *, strict: bool = False, default: int = EPISODE_STEP_DEFAULT) -> int:
    """1~6 단계 번호로 정규화(``"3"``/``3.0`` 허용)."""
    if value in (None, ""):
        if strict:
            raise StoryValidationError("편 단계(step)가 비어 있습니다.")
        return default
    try:
        step = int(float(value))
    except (TypeError, ValueError):
        if strict:
            raise StoryValidationError(f"편 단계(step)는 1~6 숫자여야 합니다: {value!r}") from None
        return default
    if step in EPISODE_STEPS:
        return step
    if strict:
        raise StoryValidationError(f"편 단계(step)는 1~6 사이여야 합니다: {value!r}")
    return default


def normalize_episode_meta(
    raw: Any = None,
    base: Any = None,
    *,
    strict: bool = True,
) -> dict[str, Any]:
    """편 메타를 기본값이 채워진 dict 로 만든다(base 위에 raw 를 덮어쓴다).

    ``strict=False`` 는 저장된 파일을 읽을 때 쓴다(모르는 값이 편 전체를 막지 않게).
    """
    merged: dict[str, Any] = {}
    if isinstance(base, Mapping):
        merged.update({key: base[key] for key in EPISODE_META_FIELDS if key in base})
    if raw is not None:
        if not isinstance(raw, Mapping):
            if strict:
                raise StoryValidationError(f"episode 는 객체여야 합니다: {raw!r}")
        else:
            unknown = set(raw) - set(EPISODE_META_FIELDS)
            if unknown and strict:
                raise StoryValidationError(f"episode 에 없는 필드입니다: {', '.join(sorted(unknown))}")
            merged.update({key: raw[key] for key in EPISODE_META_FIELDS if key in raw})
    reason_raw = merged.get("blocked_reason")
    reason = str(reason_raw).strip() if reason_raw not in (None, "") else None
    profile = str(merged.get("profile") or "").strip() or DEFAULT_PROFILE
    if strict and not re.match(r"^[a-z0-9][a-z0-9._-]{0,63}$", profile):
        raise StoryValidationError(f"프로필 id 로 쓸 수 없는 값입니다: {profile!r}")
    status_raw = merged.get("status")
    step_raw = merged.get("step")
    return {
        "status": (
            EPISODE_STATUS_DEFAULT
            if status_raw in (None, "")
            else normalize_episode_status(status_raw, strict=strict)
        ),
        "step": (EPISODE_STEP_DEFAULT if step_raw in (None, "") else normalize_episode_step(step_raw, strict=strict)),
        "blocked_reason": reason or None,
        "profile": profile,
    }


def episode_meta(story: Mapping[str, Any]) -> dict[str, Any]:
    """``story.json`` 에서 편 메타를 꺼낸다(없거나 예전 형식이면 기본값)."""
    meta = story.get("meta") if isinstance(story, Mapping) else None
    control = (meta or {}).get(CONTROL_ROOM_NAMESPACE) if isinstance(meta, Mapping) else None
    raw = (control or {}).get(EPISODE_META_KEY) if isinstance(control, Mapping) else None
    return normalize_episode_meta(raw, strict=False)


# ---------------------------------------------------------------------------
# 렌더 배치(자막 위치·원어 자막 블러) — ``src.models.SubtitleLayout`` 과 같은 규칙
# ---------------------------------------------------------------------------
def _unit(value: Any, field: str, *, strict: bool, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        if strict:
            raise StoryValidationError(f"{field} 는 숫자여야 합니다: {value!r}") from None
        return default
    if number != number or number in (float("inf"), float("-inf")):
        if strict:
            raise StoryValidationError(f"{field} 는 유한한 숫자여야 합니다: {value!r}")
        return default
    if not 0.0 <= number <= 1.0:
        if strict:
            raise StoryValidationError(f"{field} 는 0.0~1.0 사이여야 합니다: {value!r}")
        return default
    return number


def normalize_blur_box(raw: Any = None, base: Any = None, *, strict: bool = True) -> dict[str, Any] | None:
    """원어 자막을 가릴 영역(화면 비율 0~1)을 정규화한다.

    ``None``/빈 값이면 ``None`` (지정 없음 = 블러 때 기본 영역). ``base`` 가 있으면
    넘어온 키만 덮어쓴다.
    """
    current = dict(base) if isinstance(base, Mapping) else dict(DEFAULT_BLUR_BOX)
    if isinstance(raw, str) and not raw.strip():
        return None
    if raw is None:
        return None if base is None else current
    if isinstance(raw, Mapping):
        for key, value in raw.items():
            if key in BLUR_BOX_FIELDS:
                current[key] = value
    elif strict:
        raise StoryValidationError(f"blur_box 는 객체여야 합니다: {raw!r}")
    box = {
        "x": _unit(current.get("x", 0.0), "blur_box.x", strict=strict, default=DEFAULT_BLUR_BOX["x"]),
        "y": _unit(current.get("y"), "blur_box.y", strict=strict, default=DEFAULT_BLUR_BOX["y"]),
        "width": _unit(current.get("width", 1.0), "blur_box.width", strict=strict, default=DEFAULT_BLUR_BOX["width"]),
        "height": _unit(current.get("height"), "blur_box.height", strict=strict, default=DEFAULT_BLUR_BOX["height"]),
        "mode": str(current.get("mode") or BLUR_MODE_DEFAULT).strip().lower(),
        "strength": current.get("strength", DEFAULT_BLUR_BOX["strength"]),
    }
    if box["width"] <= 0 or box["height"] <= 0:
        if strict:
            raise StoryValidationError("blur_box.width/height 는 0보다 커야 합니다.")
        box["width"] = box["width"] or DEFAULT_BLUR_BOX["width"]
        box["height"] = box["height"] or DEFAULT_BLUR_BOX["height"]
    if box["mode"] not in BLUR_MODES:
        if strict:
            raise StoryValidationError(f"blur_box.mode 는 {', '.join(BLUR_MODES)} 중 하나여야 합니다: {box['mode']!r}")
        box["mode"] = BLUR_MODE_DEFAULT
    try:
        strength = float(box["strength"])
    except (TypeError, ValueError):
        if strict:
            raise StoryValidationError(f"blur_box.strength 는 숫자여야 합니다: {box['strength']!r}") from None
        strength = float(DEFAULT_BLUR_BOX["strength"])
    if strength <= 0:
        if strict:
            raise StoryValidationError("blur_box.strength 는 0보다 커야 합니다.")
        strength = float(DEFAULT_BLUR_BOX["strength"])
    return {
        "x": round(box["x"], 4),
        "y": round(box["y"], 4),
        "width": round(box["width"], 4),
        "height": round(box["height"], 4),
        "mode": box["mode"],
        "strength": round(strength, 3),
    }


def normalize_render_layout(raw: Any = None, base: Any = None, *, strict: bool = True) -> dict[str, Any]:
    """자막 위치·원어 자막 블러 설정을 기본값이 채워진 dict 로 만든다(base 위에 raw 를 덮어쓴다).

    ``src.models.SubtitleLayout`` 과 같은 결과를 내야 한다(경계 테스트가 검사). 모르는 키는
    무시한다(``top_title_lines`` 같은 프리뷰 전용 값이 섞여 들어와도 렌더를 막지 않게).
    """
    current: dict[str, Any] = {
        "subtitle_y": DEFAULT_SUBTITLE_Y,
        "blur_original_subtitles": False,
        "blur_box": None,
    }
    if isinstance(base, Mapping):
        current["subtitle_y"] = base.get("subtitle_y", current["subtitle_y"])
        current["blur_original_subtitles"] = base.get(
            "blur_original_subtitles", base.get("blur_original_subtitle", current["blur_original_subtitles"])
        )
        current["blur_box"] = base.get("blur_box")
    if raw is not None:
        if not isinstance(raw, Mapping):
            if strict:
                raise StoryValidationError(f"layout 은 객체여야 합니다: {raw!r}")
        else:
            if "subtitle_y" in raw:
                current["subtitle_y"] = raw["subtitle_y"]
            for key in ("blur_original_subtitles", "blur_original_subtitle"):
                if key in raw:
                    current["blur_original_subtitles"] = raw[key]
            if "blur_box" in raw:
                current["blur_box"] = normalize_blur_box(raw.get("blur_box"), current.get("blur_box"), strict=strict)
    subtitle_y = _unit(
        current["subtitle_y"], "subtitle_y", strict=strict, default=DEFAULT_SUBTITLE_Y
    )
    return {
        "subtitle_y": round(subtitle_y, 4),
        "blur_original_subtitles": bool(current.get("blur_original_subtitles")),
        "blur_box": (
            normalize_blur_box(current["blur_box"], None, strict=strict)
            if current.get("blur_box") not in (None, "")
            else None
        ),
    }


def render_layout_patch_from(payload: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """렌더 요청 본문에서 배치 수정 값만 뽑는다(최상위 필드가 ``layout`` 객체보다 우선).

    웹 UI 가 ``{subtitle_y, blur_original_subtitles}`` 를 바로 보내는 경우와
    ``{layout: {...}}`` 로 보내는 경우를 모두 같은 규칙으로 받기 위해 쓴다.
    """
    if not isinstance(payload, Mapping):
        return None
    nested = payload.get("layout")
    patch: dict[str, Any] = dict(nested) if isinstance(nested, Mapping) else {}
    for key in ("subtitle_y", "blur_original_subtitles", "blur_original_subtitle", "blur_box"):
        if key in payload and payload[key] is not None:
            patch[key] = payload[key]
    return patch or None


def story_render_layout(story: Mapping[str, Any]) -> dict[str, Any] | None:
    """``story.json`` 의 ``meta.control_room.render`` (없으면 None)."""
    meta = story.get("meta") if isinstance(story, Mapping) else None
    control = (meta or {}).get(CONTROL_ROOM_NAMESPACE) if isinstance(meta, Mapping) else None
    raw = (control or {}).get(RENDER_LAYOUT_KEY) if isinstance(control, Mapping) else None
    if not isinstance(raw, Mapping):
        return None
    return normalize_render_layout(raw, strict=False)



# ---------------------------------------------------------------------------
# 사용 소재(중복 필터)
# ---------------------------------------------------------------------------
def normalize_asset_url(value: Any) -> str:
    """소재 URL 정규화 — 소문자 scheme/host, fragment 제거, 끝 슬래시 제거(``models`` 와 같은 규칙)."""
    text = str(value or "").strip().split("#", 1)[0]
    if not text:
        return ""
    match = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*)://([^/?#]*)(.*)$", text)
    if match:
        text = f"{match.group(1).lower()}://{match.group(2).lower()}{match.group(3)}"
    return text.rstrip("/")


def asset_key(*, url: Any = "", asset_hash: Any = "", path: Any = "") -> str:
    """소재 식별자(``url:`` > ``sha256:`` > ``path:``). ``models.asset_key`` 와 같은 규칙."""
    normalized = normalize_asset_url(url)
    if normalized:
        return f"url:{normalized}"
    digest = str(asset_hash or "").strip().lower()
    if digest.startswith("sha256:"):
        digest = digest[len("sha256:") :].strip()
    if digest:
        return f"sha256:{digest}"
    text = str(path or "").strip().replace("\\", "/")
    if text:
        return f"path:{text}"
    raise StoryValidationError("소재는 url / asset_hash / path 중 하나가 있어야 식별할 수 있습니다.")


def normalize_asset_ref(raw: Any, *, source: str = "", scene_id: str = "") -> dict[str, Any]:
    """소재 하나를 ``used_assets.json`` 항목(``{key, url, asset_hash, path, label, ...}``)으로.

    문자열은 URL 로 본다. 키가 계산되므로 같은 소재를 두 번 보내도 같은 항목이 된다.
    """
    if isinstance(raw, str):
        text = raw.strip()
        raw = {"asset_hash": text} if text.lower().startswith("sha256:") else {"url": text}
    if not isinstance(raw, Mapping):
        raise StoryValidationError(f"소재는 문자열 또는 객체여야 합니다: {raw!r}")
    url = normalize_asset_url(raw.get("url") or raw.get("href") or "")
    asset_hash = str(raw.get("asset_hash") or raw.get("sha256") or raw.get("hash") or "").strip().lower()
    if asset_hash.startswith("sha256:"):
        asset_hash = asset_hash[len("sha256:") :].strip()
    path = str(raw.get("path") or raw.get("file") or "").strip().replace("\\", "/")
    key = str(raw.get("key") or "").strip() or asset_key(url=url, asset_hash=asset_hash, path=path)
    entry: dict[str, Any] = {"key": key}
    if url:
        entry["url"] = url
    if asset_hash:
        entry["asset_hash"] = asset_hash
    if path:
        entry["path"] = path
    label = str(raw.get("label") or raw.get("title") or "").strip()
    if label:
        entry["label"] = label[:200]
    source_text = str(raw.get("source") or source or "").strip()
    if source_text:
        entry["source"] = source_text[:80]
    scene = str(raw.get("scene_id") or scene_id or "").strip()
    if scene:
        entry["scene_id"] = scene[:64]
    used_at = str(raw.get("used_at") or "").strip()
    if used_at:
        entry["used_at"] = used_at
    return entry


def normalize_asset_refs(raw: Any, *, source: str = "", scene_id: str = "") -> list[dict[str, Any]]:
    """소재 목록 정규화(순서 유지, 같은 키는 처음 것만)."""
    if raw is None:
        return []
    if isinstance(raw, Mapping) or isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        raise StoryValidationError("assets 는 배열이어야 합니다.")
    seen: set[str] = set()
    entries: list[dict[str, Any]] = []
    for item in raw:
        entry = normalize_asset_ref(item, source=source, scene_id=scene_id)
        if entry["key"] in seen:
            continue
        seen.add(entry["key"])
        entries.append(entry)
    return entries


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

    # 계획서(plan@1)를 그대로 저장했을 때도 팔레트를 잃지 않게 계획서 자리로 옮긴다
    # (``src.models.StoryScript.from_dict`` 와 같은 규칙).
    inline_plan: dict[str, Any] = {
        key: raw[key] for key in ("palette", "audio") if isinstance(raw.get(key), Mapping)
    }
    if isinstance(raw.get("warnings"), list):
        inline_plan["warnings"] = list(raw["warnings"])
    meta = dict(story.get("meta") or {})
    control = dict(meta.get(CONTROL_ROOM_NAMESPACE) or {})
    if inline_plan and not isinstance(control.get(PLAN_META_KEY), Mapping):
        control[PLAN_META_KEY] = inline_plan
        meta[CONTROL_ROOM_NAMESPACE] = control
        story["meta"] = meta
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
