"""플래너 공통 규격: 계획서(plan) 스키마, 검증, 방향(카메라·조명·종이 요소) 합성.

플래너 구현은 두 가지뿐이지만, 둘이 돌려주는 **계획서 모양은 하나**여야 한다. 이 모듈이
그 모양을 정의하고, 빠진 값을 채우고, 렌더러가 바로 먹을 수 있는지 검사한다.

계획서(plan)는 기존 파이프라인의 스크립트 JSON(`StoryScript`) 상위 호환이다::

    {
      "schema": "shorts-pipeline/plan@1",
      "slug": "...", "title": {"ko": ..., "en": ...}, "default_lang": "ko",
      "palette": {"name": ..., "colors": {...}, ...},
      "audio": {"preset": ..., "bgm": {...}, "sfx": [...]},
      "meta": {"planner": "rule", "idea": ..., "duration_s": 38.0, ...},
      "scenes": [
        {"id": "scene_01", "role": "hook", "time_range_s": [0.0, 3.4],
         "heading": {...}, "narration": {...}, "visual": {...},
         "camera": {"move": ..., "speed": ..., "describe": {...}},
         "lighting": {"preset": "night", "key": "#c8d6ff", ...},
         "papercraft_elements": [{"name": {...}, "layer": 4, "depth": "far", ...}],
         "mood": "night", "transition": "cut", "duration_hint_s": 3.4}
      ],
      "warnings": [...]
    }

기존 ``StoryScript.from_dict(plan)`` 는 모르는 키(camera, lighting, papercraft_elements,
role, time_range_s ...)를 extras 로 보존하므로, 이 계획서를 그대로 스크립트로 쓸 수 있다.
"""

from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Iterable, Mapping, Sequence

from . import templates
from .palette import REQUIRED_LIGHT_KEYS, Palette

PLAN_SCHEMA = "shorts-pipeline/plan@1"

#: 컷 수 기본값과 허용 범위(브리프: 5~6컷).
DEFAULT_SCENE_COUNT = 6
MIN_SCENES = 5
MAX_SCENES = 6

#: 컷 수별 기본 목표 길이(초).
DEFAULT_DURATION_S = {5: 32.0, 6: 38.0}

#: 무드별 기본 카메라(비트에 카메라가 없을 때).
ROLE_CAMERA = {
    "hook": "slow_push_in",
    "setup": "lateral_pan_right",
    "rise": "crane_up",
    "turn": "orbit_parallax",
    "climax": "pop_up_reveal",
    "resolve": "slow_pull_out",
}

#: 비트별 길이 가중치(훅은 3초 안에 끝나도록 묶고, 나머지에 길이를 나눈다).
ROLE_WEIGHT = {
    "hook": 0.62,
    "setup": 1.15,
    "rise": 1.1,
    "turn": 1.0,
    "climax": 1.25,
    "resolve": 1.1,
}

#: 발화 속도 추정치. TTS 음성·말 속도에 따라 달라지므로 '대략'으로만 쓴다.
KO_CHARS_PER_SEC = 5.2
EN_WORDS_PER_SEC = 2.6
SPEECH_LEAD_S = 0.25

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")


class PlanError(ValueError):
    """계획서가 규격에 맞지 않을 때. 메시지에 문제 장면을 함께 적는다."""


class PlannerConfigError(RuntimeError):
    """플래너를 실행할 설정(API 키 등)이 없을 때. 사용자가 바로 고칠 수 있게 안내한다."""


# ---------------------------------------------------------------------------
# 작은 텍스트 유틸
# ---------------------------------------------------------------------------
def normalize_languages(languages: Sequence[str] | str | None, default: str = "ko") -> list[str]:
    """언어 목록을 ``['ko', 'en']`` 처럼 정리한다(소문자, 지역코드 제거, 중복 제거)."""
    if languages is None:
        return ["ko", "en"]
    if isinstance(languages, str):
        languages = [languages]
    ordered: list[str] = []
    for raw in languages:
        code = str(raw or "").strip().replace("_", "-").lower()
        if not code:
            continue
        primary = code.split("-")[0]
        if primary and primary not in ordered:
            ordered.append(primary)
    if not ordered:
        ordered = [default]
    if default and default not in ordered:
        ordered.insert(0, default)
    return ordered


def detect_language(text: str) -> str:
    """한글이 있으면 ko, 아니면 en. 아이디어 한 줄의 언어를 짐작할 때만 쓴다."""
    return "ko" if _HANGUL_RE.search(text or "") else "en"


def slugify(value: Any, fallback: str = "shorts-plan") -> str:
    """제목/아이디어를 파일·URL 에 쓸 수 있는 slug 로. 한글은 남긴다(기존 모델과 동일 규칙)."""
    text = str(value or "").strip().lower()
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    text = re.sub(r"[\s_]+", "-", text).strip("-")
    return text or fallback


def clean_phrase(text: str) -> str:
    """아이디어 한 줄에서 따옴표·말줄임·마침표를 걷어 낸다."""
    cleaned = str(text or "").strip()
    cleaned = cleaned.strip("\"'“”‘’「」『』 ")
    cleaned = cleaned.rstrip(".。!?！？ ")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def _stable_ratio(*parts: Any) -> float:
    """같은 입력이면 언제나 같은 0~1 값. 무작위 대신 결정적 선택에 쓴다."""
    digest = hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def stable_pick(seq: Sequence[Any], *seed_parts: Any) -> Any:
    """시드 문자열로 목록에서 하나를 결정적으로 고른다(비어 있으면 None)."""
    if not seq:
        return None
    return seq[int(_stable_ratio(*seed_parts) * len(seq)) % len(seq)]


def estimate_speech_s(text: str, lang: str = "ko") -> float:
    """TTS 없이 나레이션 길이를 대략 잰다. 훅 3초 같은 길이 예산을 볼 때 쓴다."""
    body = str(text or "").strip()
    if not body:
        return 0.0
    if lang.startswith("ko") or _HANGUL_RE.search(body):
        chars = len(re.sub(r"\s+", "", body))
        return round(SPEECH_LEAD_S + chars / KO_CHARS_PER_SEC, 2)
    words = len(body.split())
    return round(SPEECH_LEAD_S + words / EN_WORDS_PER_SEC, 2)


def glossary_terms(text: str, source_lang: str, target_lang: str) -> list[str]:
    """고유명사 표에서 ``text`` 에 들어 있는 항목을 target 언어 표기로 돌려준다.

    긴 표기(고유명사)를 먼저 고른다. '바다 밑의 크툴루'에서 '바다'보다 '크툴루'를
    주제어로 쓰기 위해서다.
    """
    if source_lang == target_lang:
        return []
    pairs = sorted(templates.GLOSSARY, key=lambda pair: len(pair[0]), reverse=True)
    found: list[tuple[int, int, int, str]] = []
    lowered = (text or "").lower()
    for ko, en in pairs:
        source, target = (ko, en) if source_lang == "ko" else (en, ko)
        needle = source.lower()
        if not needle or (source_lang == "ko" and len(needle) < 2):
            # 한 글자 표기('신', '달')는 다른 단어 안에서도 걸리므로 건너뛴다.
            continue
        index = lowered.find(needle)
        if index >= 0:
            # 영어 고유명사(대문자 시작)를 일반명사보다 먼저 고른다: Zeus > prophecy
            proper = 1 if source[:1].isupper() else 0
            found.append((proper, len(needle), index, target))
    found.sort(key=lambda item: (-item[0], -item[1], item[2]))
    terms: list[str] = []
    for _, _, _, target in found:
        if target not in terms:
            terms.append(target)
    return terms


def short_subject(text: str, lang: str = "ko", limit: int | None = None) -> str:
    """나레이션에 끼워 넣을 짧은 주제어. 길면 뒤쪽(핵심 명사)을 남긴다.

    '바다 밑에서 잠든 크툴루의 도시' -> '크툴루의 도시' (한국어는 어미가 뒤에 오므로)
    """
    cleaned = clean_phrase(text)
    limit = limit or (22 if lang.startswith("ko") else 48)
    if len(cleaned) <= limit:
        return cleaned
    tokens = cleaned.split(" ")
    kept: list[str] = []
    for token in reversed(tokens):
        candidate = " ".join([token, *kept])
        if len(candidate) > limit and kept:
            break
        kept.insert(0, token)
        if len(" ".join(kept)) >= limit * 0.6:
            break
    result = " ".join(kept).strip()
    return result or cleaned[:limit]


def cta_is_redundant(narration: str, cta: str) -> bool:
    """CTA 가 이미 나레이션에 녹아 있으면 덧붙이지 않는다(같은 말 두 번 방지)."""
    body = str(narration or "")
    addition = str(cta or "").strip()
    if not addition:
        return True
    if addition in body:
        return True
    tokens = [token for token in re.split(r"[\s,.!?\"'·]+", addition) if len(token) >= 2]
    if not tokens:
        return False
    hits = sum(1 for token in tokens if token in body)
    return hits / len(tokens) >= 0.6


def localized_subject(
    idea: str,
    lang: str,
    fallback: Mapping[str, str],
    warnings: list[str] | None = None,
) -> str:
    """대본에 끼워 넣을 주제어.

    * 아이디어가 그 언어로 쓰였으면 그대로 쓴다.
    * 다른 언어면 고유명사 표로 옮긴다. 못 옮기면 장르별 일반 표현으로 대체하고 경고한다.
    """
    cleaned = clean_phrase(idea)
    source_lang = detect_language(cleaned)
    if lang.startswith("ko") and source_lang == "ko":
        return short_subject(cleaned, "ko")
    if lang.startswith("en") and source_lang == "en":
        return short_subject(cleaned, "en")
    terms = glossary_terms(cleaned, source_lang, "ko" if lang.startswith("ko") else "en")
    if terms:
        if warnings is not None:
            extra = f" (다른 후보: {', '.join(terms[1:])})" if len(terms) > 1 else ""
            warnings.append(
                f"'{lang}' 대본의 주제어를 고유명사 표 기준 '{terms[0]}'로 옮겼습니다{extra}. "
                "원문 전체를 번역하려면 LLM 플래너를 쓰세요."
            )
        if lang.startswith("en") and len(terms) > 1 and all(term[:1].isupper() for term in terms[:2]):
            return " and ".join(terms[:2])
        return terms[0]
    if warnings is not None:
        warnings.append(
            f"'{lang}' 대본의 주제어를 고유명사 표에서 찾지 못해 일반 표현"
            f"('{fallback.get(lang, '')}')으로 대체했습니다. LLM 플래너를 연결하면 정확히 번역됩니다."
        )
    return str(fallback.get(lang) or fallback.get("ko") or clean_phrase(idea))


def _trim(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def title_term(term: str) -> str:
    """제목에 쓸 고유명사 표기. 관사(a/an/the)를 빼고 첫 글자를 대문자로."""
    text = str(term or "").strip()
    for article in ("the ", "an ", "a "):
        if text.lower().startswith(article):
            text = text[len(article) :]
            break
    return text[:1].upper() + text[1:] if text else text


def build_title(
    idea: str,
    template: Mapping[str, Any],
    languages: Sequence[str],
    default_lang: str,
    warnings: list[str] | None = None,
) -> dict[str, str]:
    """언어별 제목. 다른 언어는 고유명사 + 장르 태그라인으로 만든다(과장 없이)."""
    cleaned = clean_phrase(idea)
    source_lang = detect_language(cleaned)
    tagline = template.get("tagline") or {}
    fallback = template.get("title_fallback") or {}
    title: dict[str, str] = {}
    for lang in languages:
        if lang not in ("ko", "en"):
            # 규칙 기반 플래너는 ko/en 문장만 갖고 있다. 다른 언어는 영어 제목으로 채운다.
            title[lang] = title.get("en") or build_title(idea, template, ["en"], "en", warnings).get("en", base_fallback(lang))
            continue
        if lang == source_lang:
            title[lang] = _trim(cleaned, 28 if lang == "ko" else 64)
            continue
        terms = glossary_terms(cleaned, source_lang, lang)
        tag = str(tagline.get(lang) or "").strip()
        if terms:
            base = title_term(terms[0])
            title[lang] = f"{base} — {tag}" if tag and len(base) <= 24 else base
        else:
            title[lang] = str(fallback.get(lang) or tag or base_fallback(lang))
    if default_lang not in title or not title[default_lang]:
        title[default_lang] = _trim(cleaned, 28) or "shorts"
    return title


def base_fallback(lang: str) -> str:
    return "이름 없는 이야기" if lang.startswith("ko") else "A Story With No Name"


# ---------------------------------------------------------------------------
# 플래너 인터페이스
# ---------------------------------------------------------------------------
class PlannerProvider(ABC):
    """대본 플래너 인터페이스.

    구현체는 ``generate_plan(idea, profile, languages)`` 하나만 만들면 된다.
    돌려주는 값은 이 모듈의 계획서 규격(dict)이며, 나머지 파이프라인 단계는
    플래너가 규칙 기반인지 LLM 인지 알 필요가 없다.
    """

    name: ClassVar[str] = "base"
    description: ClassVar[str] = ""

    @property
    def available(self) -> bool:
        """지금 실행 가능한가. 설정이 없으면 False(예외는 generate_plan 에서)."""
        return True

    def resolve_languages(self, languages: Sequence[str] | str | None) -> list[str]:
        return normalize_languages(languages)

    @abstractmethod
    def generate_plan(
        self,
        idea: str,
        profile: Mapping[str, Any] | None = None,
        languages: Sequence[str] | str | None = None,
    ) -> dict[str, Any]:
        """아이디어 한 줄 -> 계획서 dict."""

    def __repr__(self) -> str:  # pragma: no cover - 디버그용
        return f"{type(self).__name__}(name={self.name!r})"


def scene_count_from(profile: Mapping[str, Any] | None, default: int = DEFAULT_SCENE_COUNT) -> int:
    """프로필에서 컷 수를 읽는다(``scenes`` 또는 ``scene_count``). 5~6 밖이면 PlanError."""
    raw = None
    if profile:
        raw = profile.get("scenes", profile.get("scene_count", profile.get("cuts")))
    if raw in (None, ""):
        return default
    try:
        count = int(raw)
    except (TypeError, ValueError) as exc:
        raise PlanError(f"컷 수는 숫자여야 합니다: {raw!r}") from exc
    if not (MIN_SCENES <= count <= MAX_SCENES):
        raise PlanError(f"컷 수는 {MIN_SCENES}~{MAX_SCENES} 사이여야 합니다: {count}")
    return count


def target_duration_from(profile: Mapping[str, Any] | None, scene_count: int) -> float:
    """프로필의 목표 길이(초). 없으면 컷 수별 기본값."""
    raw = None
    if profile:
        raw = profile.get("duration_s", profile.get("duration", profile.get("seconds")))
    if raw in (None, ""):
        return DEFAULT_DURATION_S.get(scene_count, 38.0)
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise PlanError(f"목표 길이는 숫자(초)여야 합니다: {raw!r}") from exc
    if value <= 0:
        raise PlanError(f"목표 길이는 0보다 커야 합니다: {value}")
    return value


# ---------------------------------------------------------------------------
# 방향(카메라·조명·종이 요소) 합성
# ---------------------------------------------------------------------------
def normalize_camera(raw: Any, role: str = "setup") -> dict[str, Any]:
    """카메라 지시를 ``{move, speed, easing, label, describe}`` 로 정리한다.

    문자열(``"crane_up"``)만 와도 되고, LLM 이 준 dict 도 받는다. 모르는 이동 이름은
    비트 기본값으로 바꾼다.
    """
    default_move = ROLE_CAMERA.get(role, "slow_push_in")
    data: dict[str, Any] = {}
    if isinstance(raw, Mapping):
        data = dict(raw)
    elif isinstance(raw, str) and raw.strip():
        data = {"move": raw.strip()}
    move = str(data.get("move") or data.get("camera") or default_move).strip()
    if move not in templates.CAMERA_MOVES:
        move = default_move
    preset = templates.CAMERA_MOVES[move]
    describe = data.get("describe")
    if isinstance(describe, str):
        describe = {"ko": describe, "en": describe}
    elif not isinstance(describe, Mapping) or not describe:
        describe = preset["describe"]
    label = data.get("label")
    if not isinstance(label, Mapping) or not label:
        label = preset["label"]
    return {
        "move": move,
        "speed": str(data.get("speed") or preset["speed"]),
        "easing": str(data.get("easing") or preset["easing"]),
        "label": {str(k): str(v) for k, v in label.items()},
        "describe": {str(k): str(v) for k, v in describe.items()},
    }


def normalize_lighting(raw: Any, palette: Palette, mood: str) -> dict[str, Any]:
    """조명을 ``{preset, key, fill, leak, haze}`` 로 정리한다. 팔레트 무드 조명이 기본값."""
    base = palette.light(mood)
    preset_name = palette.light_name(mood)
    data = dict(raw) if isinstance(raw, Mapping) else {}
    lighting = {"preset": str(data.get("preset") or preset_name)}
    for key in REQUIRED_LIGHT_KEYS:
        value = str(data.get(key) or base.get(key) or "").strip()
        if not _HEX_RE.match(value):
            value = base.get(key, palette.colors["key_light"])
        lighting[key] = value.lower()
    note = data.get("note") or data.get("describe")
    if note:
        lighting["note"] = {"ko": str(note), "en": str(note)} if isinstance(note, str) else dict(note)
    return lighting


def _element(name: Mapping[str, str], group: str, material: str, motion: str) -> dict[str, Any]:
    depth = templates.DEPTH_BY_PART.get(group, "mid")
    return {
        "name": {str(k): str(v) for k, v in name.items()},
        "layer": templates.DEPTH_LAYER[depth],
        "depth": depth,
        "group": group,
        "material": material,
        "motion": motion,
    }


def build_papercraft_elements(
    palette: Palette,
    groups: Iterable[str],
    *,
    figure: Mapping[str, Any] | None = None,
    seed_parts: Sequence[Any] = (),
    per_group: int = 1,
) -> list[dict[str, Any]]:
    """팔레트의 장면 부품에서 레이어를 골라 ``papercraft_elements`` 를 만든다.

    ``groups`` 는 ``sky/far/mid/near/props`` 중 일부. ``figure`` 가 있으면 중간 레이어에
    주인공 종이 인형을 하나 더 놓는다(항상 화면 중심).
    """
    elements: list[dict[str, Any]] = []
    for group in groups:
        parts = palette.parts(group)
        if not parts:
            continue
        for slot in range(max(1, per_group if group in ("props", "mid") else 1)):
            picked = stable_pick(parts, palette.name, group, slot, *seed_parts)
            if picked is None:
                continue
            elements.append(_element(picked["name"], group, picked["material"], picked["motion"]))
    if figure:
        name = figure.get("name") if isinstance(figure.get("name"), Mapping) else figure
        if isinstance(name, Mapping):
            elements.append(
                _element(
                    name,
                    "mid",
                    str(figure.get("material") or "card"),
                    str(figure.get("motion") or "sway"),
                )
            )
    # 먼 레이어부터 정렬해 두면 렌더러가 뒤에서 앞으로 쌓기 좋다.
    elements.sort(key=lambda item: -int(item["layer"]))
    return elements


def compose_visual(
    *,
    stage: Mapping[str, str] | str,
    elements: Sequence[Mapping[str, Any]],
    palette: Palette,
    camera: Mapping[str, Any],
    lighting: Mapping[str, Any],
    languages: Sequence[str],
) -> dict[str, str]:
    """무대 설명 + 레이어 + 팔레트 + 카메라/조명을 언어별 비주얼 프롬프트 한 덩어리로."""
    if isinstance(stage, Mapping):
        stage_map = {str(k): str(v) for k, v in stage.items()}
    else:
        stage_map = {lang: str(stage) for lang in languages}

    visual: dict[str, str] = {}
    for lang in languages:
        stage_text = stage_map.get(lang) or next(iter(stage_map.values()), "")
        names = [str(item["name"].get(lang) or item["name"].get("ko") or "") for item in elements]
        names = [name for name in names if name]
        camera_text = str(camera.get("describe", {}).get(lang) or camera.get("describe", {}).get("ko") or "")
        light_name = str(lighting.get("preset") or "")
        light_label = templates.LIGHT_LABELS.get(light_name, {}).get(lang) or light_name
        caption_taken = "1/3" in stage_text or "lower third" in stage_text.lower()
        if lang.startswith("ko"):
            caption = "하단 1/3은 플랫폼 자막을 위해 비워 둔다."
            parts = [
                stage_text,
                f"레이어(앞->뒤): {', '.join(reversed(names))}." if names else "",
                f"팔레트: {palette.localize(palette.visual_words, lang)}.",
                f"조명 {light_label}({light_name}), {camera_text}",
                "" if caption_taken else caption,
            ]
        else:
            caption = "Keep the lower third clear for platform captions."
            parts = [
                stage_text,
                f"Layers (front to back): {', '.join(reversed(names))}." if names else "",
                f"Palette: {palette.localize(palette.visual_words, lang)}.",
                f"Lighting {light_label} ({light_name}). {camera_text}",
                "" if caption_taken else caption,
            ]
        visual[lang] = " ".join(part.strip() for part in parts if part and part.strip())
    return visual


# ---------------------------------------------------------------------------
# 계획서 완성 · 검증
# ---------------------------------------------------------------------------
def finalize_plan(
    *,
    idea: str,
    scenes: Sequence[Mapping[str, Any]],
    palette: Palette,
    languages: Sequence[str] | str | None,
    template: Mapping[str, Any] | None = None,
    title: Mapping[str, str] | None = None,
    slug: str | None = None,
    planner_name: str = "rule",
    profile: Mapping[str, Any] | None = None,
    warnings: Sequence[str] | None = None,
    target_duration_s: float | None = None,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """장면 초안을 계획서 규격으로 완성한다(빠진 방향·길이·시간표를 채운다).

    플래너는 자기 방식으로 장면 문장만 만들고 이 함수에 넘기면 된다. 렌더러가 필요로
    하는 camera/lighting/papercraft_elements/시간표는 여기서 한 번에 채워진다.
    """
    if not scenes:
        raise PlanError("장면이 하나도 없습니다.")
    if len(scenes) < MIN_SCENES or len(scenes) > MAX_SCENES:
        raise PlanError(
            f"장면은 {MIN_SCENES}~{MAX_SCENES}컷이어야 합니다(받은 값: {len(scenes)})."
        )

    langs = normalize_languages(languages)
    default_lang = langs[0]
    tpl = template or templates.template_for(palette.name, palette.template)
    collected: list[str] = list(warnings or [])

    title_map = {str(k): str(v) for k, v in (title or {}).items() if str(v or "").strip()}
    if not title_map:
        title_map = build_title(idea, tpl, langs, default_lang, collected)
    for lang in langs:
        if not title_map.get(lang):
            title_map[lang] = title_map.get(default_lang) or base_fallback(lang)

    beat_roles = templates.beat_roles(len(scenes))
    prepared: list[dict[str, Any]] = []
    for index, raw in enumerate(scenes):
        if not isinstance(raw, Mapping):
            raise PlanError(f"scene[{index}] 는 객체여야 합니다.")
        role = str(raw.get("role") or raw.get("beat") or beat_roles[index]).strip()
        if role not in templates.BEAT_ROLES_6:
            role = beat_roles[index]
        scene_id = str(raw.get("id") or f"scene_{index + 1:02d}").strip()

        narration = _localized_text(raw.get("narration"), langs, default_lang, scene_id, "narration", collected)
        heading = _localized_text(raw.get("heading"), langs, default_lang, scene_id, "heading", collected, required=False)
        mood = str(raw.get("mood") or "day").strip() or "day"
        camera = normalize_camera(raw.get("camera"), role)
        lighting = normalize_lighting(raw.get("lighting"), palette, mood)

        elements = _localized_elements(raw.get("papercraft_elements"))
        if not elements:
            figure = tpl.get("figure")
            figure_arg = None
            if isinstance(figure, Mapping):
                figure_arg = {"name": {"ko": figure.get("ko", ""), "en": figure.get("en", "")}, **figure}
            groups = raw.get("parts") or _default_parts(role)
            elements = build_papercraft_elements(
                palette,
                [str(group) for group in groups],
                figure=figure_arg,
                seed_parts=(scene_id, role),
            )
        if not elements:
            raise PlanError(f"scene '{scene_id}' 에 papercraft_elements 를 만들 재료가 없습니다.")

        visual = _localized_text(raw.get("visual"), langs, default_lang, scene_id, "visual", collected, required=False)
        if not visual:
            stage = raw.get("stage") or _stage_for(tpl, role)
            visual = compose_visual(
                stage=stage,
                elements=elements,
                palette=palette,
                camera=camera,
                lighting=lighting,
                languages=langs,
            )

        prepared.append(
            {
                "id": scene_id,
                "role": role,
                "heading": heading,
                "narration": narration,
                "visual": visual,
                "camera": camera,
                "lighting": lighting,
                "papercraft_elements": elements,
                "mood": mood,
                "transition": _transition(raw.get("transition")),
                "notes": str(raw.get("notes") or ""),
                "weight": float(raw.get("weight") or ROLE_WEIGHT.get(role, 1.0)),
                "duration_hint_s": raw.get("duration_hint_s"),
            }
        )

    _assign_timings(prepared, langs, default_lang, target_duration_s, collected)
    effective_target = float(target_duration_s or DEFAULT_DURATION_S.get(len(scenes), 38.0))

    plan: dict[str, Any] = {
        "schema": PLAN_SCHEMA,
        "slug": slugify(slug or title_map.get(default_lang) or idea),
        "title": title_map,
        "default_lang": default_lang,
        "languages": langs,
        "palette": _palette_block(palette),
        "audio": {
            "preset": palette.name,
            "bgm": _localized_bgm(palette, langs),
            "tempo_bpm": palette.bgm.get("tempo_bpm"),
            "key": palette.bgm.get("key"),
            "sfx": [dict(item) for item in palette.sfx],
        },
        "scenes": [_scene_public(scene) for scene in prepared],
        "meta": {
            "planner": planner_name,
            "idea": clean_phrase(idea),
            "template": str(tpl.get("label", {}).get(default_lang, palette.template)),
            "palette": palette.name,
            "scene_count": len(prepared),
            "target_duration_s": round(effective_target, 2),
            "duration_s": round(sum(scene["duration_hint_s"] for scene in prepared), 2),
            "languages": langs,
            "beats": [scene["role"] for scene in prepared],
            "profile": dict(profile) if profile else {},
            **{str(k): v for k, v in (meta or {}).items()},
        },
        "warnings": _dedupe(collected),
    }
    plan["meta"]["duration_s"] = round(sum(scene["duration_hint_s"] for scene in prepared), 2)
    plan["warnings"] = _dedupe(collected + validate_plan(plan, langs))
    return plan


def _stage_for(template: Mapping[str, Any], role: str) -> Mapping[str, str]:
    """템플릿에서 비트의 무대 설명을 꺼낸다(LLM 이 visual 을 비웠을 때)."""
    for beat in template.get("beats", []):
        if beat.get("role") == role:
            stage = beat.get("stage")
            if isinstance(stage, Mapping):
                return {str(k): str(v) for k, v in stage.items()}
            if isinstance(stage, str):
                return {"ko": stage, "en": stage}
    return {}


def _default_parts(role: str) -> tuple[str, ...]:
    return {
        "hook": ("sky", "far", "mid"),
        "setup": ("mid", "near", "props"),
        "rise": ("far", "mid", "near"),
        "turn": ("mid", "near", "props"),
        "climax": ("sky", "mid", "props"),
        "resolve": ("sky", "far", "mid"),
    }.get(role, ("mid", "near"))


def _transition(value: Any) -> str:
    text = str(value or "fade").strip().lower()
    return text if text in templates.TRANSITIONS else "fade"


def _localized_text(
    raw: Any,
    languages: Sequence[str],
    default_lang: str,
    scene_id: str,
    field: str,
    warnings: list[str],
    *,
    required: bool = True,
) -> dict[str, str]:
    """문자열/언어별 dict 를 모든 언어가 채워진 dict 로. 없으면 기본 언어로 대체(경고)."""
    if raw is None:
        if required:
            raise PlanError(f"scene '{scene_id}' 에 {field} 가 없습니다.")
        return {}
    if isinstance(raw, str):
        data = {default_lang: raw}
    elif isinstance(raw, Mapping):
        data = {str(k): str(v) for k, v in raw.items() if str(v or "").strip()}
    else:
        raise PlanError(f"scene '{scene_id}' 의 {field} 는 문자열 또는 {{언어: 문자열}} 이어야 합니다: {raw!r}")
    if not data:
        if required:
            raise PlanError(f"scene '{scene_id}' 의 {field} 가 비어 있습니다.")
        return {}
    for lang in languages:
        if not data.get(lang):
            data[lang] = next(iter(data.values()))
            if required:
                warnings.append(f"scene '{scene_id}' 의 {field} '{lang}' 문장이 없어 기본 문장으로 채웠습니다.")
    return {lang: data[lang].strip() for lang in languages}


def _localized_elements(raw: Any) -> list[dict[str, Any]]:
    """LLM 이 준 papercraft_elements 를 검사해 정규화한다(잘못된 항목은 버린다)."""
    if not isinstance(raw, (list, tuple)):
        return []
    elements: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        name = item.get("name")
        if isinstance(name, str):
            name = {"ko": name, "en": name}
        if not isinstance(name, Mapping) or not name:
            continue
        depth = str(item.get("depth") or "").strip().lower()
        if depth not in templates.DEPTH_LAYER:
            try:
                layer_num = int(item.get("layer") or 3)
            except (TypeError, ValueError):
                layer_num = 3
            depth = next((key for key, value in templates.DEPTH_LAYER.items() if value == layer_num), "mid")
        elements.append(
            {
                "name": {str(k): str(v) for k, v in name.items()},
                "layer": templates.DEPTH_LAYER[depth],
                "depth": depth,
                "group": str(item.get("group") or depth),
                "material": str(item.get("material") or "card"),
                "motion": str(item.get("motion") or "none"),
            }
        )
    return elements


def _assign_timings(
    scenes: list[dict[str, Any]],
    languages: Sequence[str],
    default_lang: str,
    target_duration_s: float | None,
    warnings: list[str],
) -> None:
    """비트 가중치로 길이를 나누고, 발화 추정치가 더 길면 그만큼 늘린다."""
    target = float(target_duration_s or DEFAULT_DURATION_S.get(len(scenes), 38.0))
    weights = [max(0.1, float(scene["weight"])) for scene in scenes]
    total_weight = sum(weights)

    durations: list[float] = []
    for scene, weight in zip(scenes, weights):
        share = target * weight / total_weight
        # 나레이션을 실제로 읽는 시간을 넘지 않게(짧으면 자막이 비어 보인다).
        speech = max(
            estimate_speech_s(scene["narration"].get(lang, ""), lang) for lang in languages
        )
        wanted = max(share, speech + 0.2)
        hint = scene.get("duration_hint_s")
        if hint not in (None, ""):
            try:
                hint_value = float(hint)
                if hint_value > 0:
                    wanted = max(wanted, hint_value)
            except (TypeError, ValueError):
                warnings.append(f"scene '{scene['id']}' 의 duration_hint_s 를 무시했습니다: {hint!r}")
        durations.append(round(max(2.2, wanted), 1))

    total = sum(durations)
    if abs(total - target) / target > 0.25:
        warnings.append(
            f"장면 길이 합계가 목표({target:.1f}s)에서 {total:.1f}s 로 벌어졌습니다. "
            "나레이션이 길거나 목표가 짧습니다(프로필 duration_s 로 조정)."
        )

    cursor = 0.0
    for scene, duration in zip(scenes, durations):
        scene["duration_hint_s"] = duration
        scene["time_range_s"] = [round(cursor, 2), round(cursor + duration, 2)]
        cursor += duration


def _palette_block(palette: Palette) -> dict[str, Any]:
    return {
        "name": palette.name,
        "label": dict(palette.label),
        "series": dict(palette.series),
        "colors": dict(palette.colors),
        "swatches": [dict(item) for item in palette.swatches],
        "paper": {
            key: dict(value) if isinstance(value, Mapping) else value
            for key, value in palette.paper.items()
        },
        "visual_words": dict(palette.visual_words),
    }


def _localized_bgm(palette: Palette, languages: Sequence[str]) -> dict[str, str]:
    """StoryScript.bgm 에 넣을 수 있는 짧은 BGM 설명(언어별)."""
    tempo = palette.bgm.get("tempo_bpm")
    key_name = palette.bgm.get("key")
    suffix = ", ".join(str(item) for item in (f"{tempo} BPM" if tempo else "", str(key_name or "")) if item)
    return {
        lang: (f"{palette.bgm_for(lang)} ({suffix})" if suffix else palette.bgm_for(lang))
        for lang in languages
    }


def _scene_public(scene: Mapping[str, Any]) -> dict[str, Any]:
    """scene dict 에서 빈 optional 필드만 덜어 낸다."""
    data: dict[str, Any] = {
        "id": scene["id"],
        "role": scene["role"],
        "time_range_s": list(scene["time_range_s"]),
        "narration": dict(scene["narration"]),
        "camera": dict(scene["camera"]),
        "lighting": dict(scene["lighting"]),
        "papercraft_elements": [dict(item) for item in scene["papercraft_elements"]],
        "mood": scene["mood"],
        "transition": scene["transition"],
        "duration_hint_s": scene["duration_hint_s"],
    }
    for key in ("heading", "visual"):
        if scene.get(key):
            data[key] = dict(scene[key])
    if scene.get("notes"):
        data["notes"] = scene["notes"]
    return data


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def validate_plan(
    plan: Mapping[str, Any],
    languages: Sequence[str] | str | None = None,
    *,
    strict: bool = True,
) -> list[str]:
    """계획서를 검사한다. 치명적 문제는 PlanError, 권장 사항은 경고 목록으로 돌려준다.

    ``strict=False`` 면 구조 문제도 예외 대신 경고로 모은다(LLM 출력 검사용).
    """
    warnings: list[str] = []
    errors: list[str] = []

    def fail(message: str) -> None:
        (errors if strict else warnings).append(message)

    if not isinstance(plan, Mapping):
        raise PlanError("계획서는 dict 여야 합니다.")
    if plan.get("schema") != PLAN_SCHEMA:
        warnings.append(f"schema 가 '{PLAN_SCHEMA}' 가 아닙니다: {plan.get('schema')!r}")

    langs = normalize_languages(languages) if languages else normalize_languages(plan.get("languages"))
    default_lang = str(plan.get("default_lang") or langs[0])
    if default_lang not in langs:
        fail(f"default_lang '{default_lang}' 이 languages({langs})에 없습니다.")

    title = plan.get("title")
    if not isinstance(title, Mapping) or not str(title.get(default_lang) or "").strip():
        fail(f"title 에 기본 언어({default_lang}) 제목이 없습니다.")

    palette = plan.get("palette")
    if not isinstance(palette, Mapping) or not palette.get("colors"):
        fail("palette.colors 가 없습니다(렌더러가 색을 고를 수 없습니다).")
    else:
        for role in ("page", "ink", "accent", "subject"):
            value = str(palette["colors"].get(role) or "")
            if not _HEX_RE.match(value):
                fail(f"palette.colors.{role} 가 #rrggbb 가 아닙니다: {value!r}")

    audio = plan.get("audio")
    if not isinstance(audio, Mapping) or not audio.get("bgm"):
        fail("audio.bgm 이 없습니다.")

    scenes = plan.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        fail("scenes 가 비어 있습니다.")
        scenes = []
    elif not (MIN_SCENES <= len(scenes) <= MAX_SCENES):
        fail(f"장면 수가 {MIN_SCENES}~{MAX_SCENES} 밖입니다: {len(scenes)}")

    seen_ids: set[str] = set()
    previous_end = 0.0
    for index, scene in enumerate(scenes):
        label = f"scene[{index}]"
        if not isinstance(scene, Mapping):
            fail(f"{label} 는 객체여야 합니다.")
            continue
        scene_id = str(scene.get("id") or "")
        label = f"scene '{scene_id or index}'"
        if scene_id in seen_ids:
            fail(f"{label}: id 가 중복됩니다.")
        seen_ids.add(scene_id)

        narration = scene.get("narration")
        if not isinstance(narration, Mapping) or not narration:
            fail(f"{label}: narration 이 없습니다.")
        else:
            for lang in langs:
                text = str(narration.get(lang) or "").strip()
                if not text:
                    fail(f"{label}: narration 에 '{lang}' 문장이 없습니다.")
                elif len(text) > 600:
                    warnings.append(f"{label}: '{lang}' 나레이션이 {len(text)}자로 깁니다(200자 이하 권장).")

        camera = scene.get("camera")
        if not isinstance(camera, Mapping) or camera.get("move") not in templates.CAMERA_MOVES:
            fail(f"{label}: camera.move 가 올바르지 않습니다: {camera!r}")

        lighting = scene.get("lighting")
        if not isinstance(lighting, Mapping):
            fail(f"{label}: lighting 이 없습니다.")
        else:
            for key in REQUIRED_LIGHT_KEYS:
                if not _HEX_RE.match(str(lighting.get(key) or "")):
                    fail(f"{label}: lighting.{key} 가 #rrggbb 가 아닙니다.")

        elements = scene.get("papercraft_elements")
        if not isinstance(elements, list) or not elements:
            fail(f"{label}: papercraft_elements 가 비어 있습니다.")
        else:
            for element in elements:
                if not isinstance(element, Mapping) or not element.get("name"):
                    fail(f"{label}: papercraft_elements 항목에 name 이 없습니다.")
                    continue
                if isinstance(element.get("layer"), (int, float)) and int(element["layer"]) in templates.DEPTH_LAYER.values():
                    pass
                else:
                    warnings.append(f"{label}: layer 값이 1~5 밖입니다: {element.get('layer')!r}")
                if str(element.get("depth") or "") not in templates.DEPTH_LAYER:
                    warnings.append(f"{label}: depth 값이 이상합니다: {element.get('depth')!r}")

        duration = scene.get("duration_hint_s")
        try:
            duration_value = float(duration)
        except (TypeError, ValueError):
            duration_value = 0.0
        if duration_value <= 0:
            fail(f"{label}: duration_hint_s 가 0 이하입니다: {duration!r}")
        else:
            if index == 0 and duration_value > 4.2:
                warnings.append(f"{label}: 훅이 {duration_value:.1f}s 로 깁니다(0~3초 권장).")
            for lang in langs:
                estimate = estimate_speech_s(str((narration or {}).get(lang, "")), lang)
                if estimate > duration_value + 0.4:
                    warnings.append(
                        f"{label}: '{lang}' 나레이션 추정 {estimate:.1f}s 가 장면 길이 {duration_value:.1f}s 보다 깁니다."
                    )

        span = scene.get("time_range_s")
        if isinstance(span, (list, tuple)) and len(span) == 2:
            start, end = float(span[0]), float(span[1])
            if start < previous_end - 0.01:
                warnings.append(f"{label}: time_range_s 가 앞 장면과 겹칩니다({start} < {previous_end}).")
            if end <= start:
                fail(f"{label}: time_range_s 끝이 시작보다 빠릅니다: {span!r}")
            previous_end = end

    if errors and strict:
        raise PlanError("계획서 검증 실패:\n - " + "\n - ".join(errors))
    return warnings + errors


def plan_to_json(plan: Mapping[str, Any], indent: int = 2) -> str:
    """계획서를 저장용 JSON 문자열로(한글 그대로)."""
    import json

    return json.dumps(plan, ensure_ascii=False, indent=indent) + "\n"
