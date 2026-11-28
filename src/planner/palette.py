"""``presets/myth_palettes.yaml`` 로더.

팔레트는 "이 이야기가 어떤 종이·색·소리로 만들어지는가"를 담은 데이터다. 플래너는
팔레트 이름만 대본에 남기고, 렌더러·TTS·BGM 단계가 같은 YAML 을 읽어 실제 색과 소리를
고른다. 그래서 팔레트 파일 하나를 고치면 대본부터 최종 영상까지 톤이 같이 움직인다.

사용::

    from src.planner.palette import get_palette, resolve_palette, palette_names

    palette = get_palette("cthulhu_abyss")
    palette.colors["subject"]          # '#2f6b6a'
    palette.light("night")             # {'key': ..., 'fill': ..., 'leak': ..., 'haze': ...}
    palette.localized("bgm.tone", "ko") # 중첩 키도 문자열 경로로 읽는다
    resolve_palette("도깨비가 사는 마을") # -> korean_folktale (키워드 매칭)
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

#: 저장소 기준 ``presets/myth_palettes.yaml`` (환경변수 ``SHORTS_PALETTES`` 로 바꿀 수 있다).
DEFAULT_PRESET_PATH = Path(__file__).resolve().parents[2] / "presets" / "myth_palettes.yaml"

#: 팔레트가 반드시 채워야 하는 색 역할. papercraft 팔레트 규칙(roles)과 같다.
REQUIRED_COLORS = (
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
REQUIRED_LIGHT_KEYS = ("key", "fill", "leak", "haze")
SCENE_PART_GROUPS = ("sky", "far", "mid", "near", "props")

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_MOOD_ALIASES = {
    "dawn": "dawn",
    "morning": "day",
    "noon": "day",
    "afternoon": "day",
    "sunset": "dusk",
    "evening": "dusk",
    "twilight": "dusk",
    "golden_hour": "golden",
    "golden": "golden",
    "fog": "mist",
    "foggy": "mist",
    "underwater": "aquatic",
    "deep": "aquatic",
    "sea": "aquatic",
    "dark": "night",
    "midnight": "night",
}


class PaletteError(ValueError):
    """팔레트 YAML 이 규격에 맞지 않거나 이름을 찾을 수 없을 때."""


def _require_hex(value: Any, where: str) -> str:
    text = str(value or "").strip()
    if not _HEX_RE.match(text):
        raise PaletteError(f"{where} 색은 #rrggbb 형식이어야 합니다: {value!r}")
    lowered = text.lower()
    if lowered in ("#ffffff", "#000000"):
        raise PaletteError(f"{where} 에 순백/순검정을 쓸 수 없습니다(크림·잉크로 대체): {value!r}")
    return lowered


def _localized_pair(value: Any, where: str) -> dict[str, str]:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise PaletteError(f"{where} 가 비어 있습니다.")
        return {"ko": text, "en": text}
    if not isinstance(value, Mapping):
        raise PaletteError(f"{where} 는 문자열 또는 {{ko, en}} 여야 합니다: {value!r}")
    pair: dict[str, str] = {}
    for lang in ("ko", "en"):
        text = str(value.get(lang) or "").strip()
        if text:
            pair[lang] = text
    if not pair:
        raise PaletteError(f"{where} 에 ko/en 문구가 없습니다.")
    return pair


@dataclass(frozen=True)
class Palette:
    """한 프리셋. 색·종이·조명·BGM·효과음·장면 부품을 함께 들고 있다."""

    name: str
    template: str
    label: dict[str, str]
    series: dict[str, str]
    description: dict[str, str]
    keywords: tuple[str, ...]
    paper: dict[str, Any]
    colors: dict[str, str]
    swatches: tuple[dict[str, Any], ...]
    visual_words: dict[str, str]
    lights: dict[str, dict[str, str]]
    bgm: dict[str, Any]
    sfx: tuple[dict[str, Any], ...]
    scene_parts: dict[str, tuple[dict[str, Any], ...]]
    motifs: tuple[dict[str, str], ...]
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    # -- 조회 ---------------------------------------------------------------
    def localize(self, text: Mapping[str, str], lang: str = "ko") -> str:
        """``{'ko': ..., 'en': ...}`` 에서 언어 문구를 꺼낸다. 없으면 ko -> 첫 값."""
        return str(text.get(lang) or text.get("ko") or next(iter(text.values()), ""))

    def localized(self, key: str, lang: str = "ko") -> str:
        """점(.) 경로로 값을 꺼내 언어 문구로 돌려준다. ``palette.localized('bgm.tone', 'en')``."""
        value: Any = self.raw
        for part in key.split("."):
            if not isinstance(value, Mapping) or part not in value:
                raise PaletteError(f"'{self.name}' 팔레트에 '{key}' 키가 없습니다.")
            value = value[part]
        if isinstance(value, Mapping):
            return self.localize(value, lang)
        return str(value)

    def keyword_list(self) -> tuple[str, ...]:
        return self.keywords

    def matches(self, text: str) -> int:
        """``text`` 안에 들어 있는 키워드 개수. 긴 키워드가 더 세게(2배) 세어진다."""
        lowered = (text or "").lower()
        score = 0
        for keyword in self.keywords:
            key = keyword.lower()
            if key and key in lowered:
                score += 2 if len(key) >= 4 else 1
        return score

    def light(self, mood: str | None) -> dict[str, str]:
        """무드에 맞는 조명. 없는 무드는 별칭 -> dusk -> night -> day 순으로 떨어진다."""
        wanted = (mood or "").strip().lower().replace("-", "_")
        candidates = [_MOOD_ALIASES.get(wanted, wanted), wanted]
        candidates += ["dusk", "night", "day"]
        for candidate in candidates:
            if candidate and candidate in self.lights:
                return dict(self.lights[candidate])
        if self.lights:
            return dict(next(iter(self.lights.values())))
        raise PaletteError(f"'{self.name}' 팔레트에 lights 가 없습니다.")

    def light_name(self, mood: str | None) -> str:
        """``light()`` 가 고른 실제 프리셋 이름(프롬프트에 적기 좋다)."""
        wanted = (mood or "").strip().lower().replace("-", "_")
        candidates = [_MOOD_ALIASES.get(wanted, wanted), wanted, "dusk", "night", "day"]
        for candidate in candidates:
            if candidate and candidate in self.lights:
                return candidate
        return next(iter(self.lights), "")

    def parts(self, group: str) -> tuple[dict[str, Any], ...]:
        return tuple(self.scene_parts.get(group, ()))

    def bgm_for(self, lang: str = "ko") -> str:
        tone = self.bgm.get("tone")
        if isinstance(tone, Mapping):
            return self.localize(tone, lang)
        return str(tone or "")


# ---------------------------------------------------------------------------
# 로딩
# ---------------------------------------------------------------------------
def preset_path(path: str | Path | None = None) -> Path:
    """프리셋 파일 경로. 인자 > ``SHORTS_PALETTES`` 환경변수 > 저장소 기본값."""
    if path:
        return Path(path)
    env = os.environ.get("SHORTS_PALETTES")
    return Path(env) if env else DEFAULT_PRESET_PATH


def _parse_palette(name: str, raw: Mapping[str, Any]) -> Palette:
    if not isinstance(raw, Mapping):
        raise PaletteError(f"palette '{name}' 는 객체여야 합니다: {raw!r}")

    colors_raw = raw.get("colors")
    if not isinstance(colors_raw, Mapping):
        raise PaletteError(f"palette '{name}' 에 colors 가 없습니다.")
    colors = {str(k): _require_hex(v, f"{name}.colors.{k}") for k, v in colors_raw.items()}
    missing = [role for role in REQUIRED_COLORS if role not in colors]
    if missing:
        raise PaletteError(f"palette '{name}' 에 색 역할이 빠졌습니다: {', '.join(missing)}")

    lights_raw = raw.get("lights") or {}
    if not isinstance(lights_raw, Mapping) or not lights_raw:
        raise PaletteError(f"palette '{name}' 에 lights 가 없습니다.")
    lights: dict[str, dict[str, str]] = {}
    for mood, values in lights_raw.items():
        if not isinstance(values, Mapping):
            raise PaletteError(f"{name}.lights.{mood} 는 객체여야 합니다.")
        light = {key: _require_hex(values.get(key), f"{name}.lights.{mood}.{key}") for key in REQUIRED_LIGHT_KEYS}
        lights[str(mood)] = light

    bgm_raw = raw.get("bgm") or {}
    if not isinstance(bgm_raw, Mapping):
        raise PaletteError(f"{name}.bgm 은 객체여야 합니다.")
    if not bgm_raw.get("tone"):
        raise PaletteError(f"palette '{name}' 에 bgm.tone 이 없습니다.")
    instruments = [str(item) for item in (bgm_raw.get("instruments") or []) if str(item).strip()]
    if not instruments:
        raise PaletteError(f"palette '{name}' 에 bgm.instruments 가 없습니다.")
    bgm = dict(bgm_raw)
    bgm["tone"] = _localized_pair(bgm_raw["tone"], f"{name}.bgm.tone")
    bgm["instruments"] = instruments

    scene_parts_raw = raw.get("scene_parts") or {}
    if not isinstance(scene_parts_raw, Mapping):
        raise PaletteError(f"{name}.scene_parts 는 객체여야 합니다.")
    scene_parts: dict[str, tuple[dict[str, Any], ...]] = {}
    for group in SCENE_PART_GROUPS:
        entries = scene_parts_raw.get(group) or []
        parsed: list[dict[str, Any]] = []
        for index, entry in enumerate(entries):
            where = f"{name}.scene_parts.{group}[{index}]"
            if not isinstance(entry, Mapping):
                raise PaletteError(f"{where} 는 객체여야 합니다.")
            names = _localized_pair(entry, where)
            parsed.append(
                {
                    "name": names,
                    "material": str(entry.get("material") or "card"),
                    "motion": str(entry.get("motion") or "none"),
                }
            )
        if parsed:
            scene_parts[group] = tuple(parsed)

    motifs_raw = raw.get("motifs") or []
    motifs: list[dict[str, str]] = []
    for index, entry in enumerate(motifs_raw):
        motifs.append(_localized_pair(entry, f"{name}.motifs[{index}]"))
    if not motifs:
        raise PaletteError(f"palette '{name}' 에 motifs 가 없습니다.")

    swatches: list[dict[str, Any]] = []
    for index, entry in enumerate(raw.get("swatches") or []):
        if not isinstance(entry, Mapping):
            raise PaletteError(f"{name}.swatches[{index}] 는 객체여야 합니다.")
        swatches.append(
            {
                "name": _localized_pair(entry.get("name"), f"{name}.swatches[{index}].name"),
                "hex": _require_hex(entry.get("hex"), f"{name}.swatches[{index}].hex"),
            }
        )

    keywords = tuple(str(k).strip().lower() for k in (raw.get("keywords") or []) if str(k).strip())
    if not keywords:
        raise PaletteError(f"palette '{name}' 에 keywords 가 없습니다(장르 자동 판별에 필요).")

    return Palette(
        name=name,
        template=str(raw.get("template") or "generic"),
        label=_localized_pair(raw.get("label"), f"{name}.label"),
        series=_localized_pair(raw.get("series"), f"{name}.series"),
        description=_localized_pair(raw.get("description") or raw.get("label"), f"{name}.description"),
        keywords=keywords,
        paper=dict(raw.get("paper") or {}),
        colors=colors,
        swatches=tuple(swatches),
        visual_words=_localized_pair(raw.get("visual_words") or raw.get("description"), f"{name}.visual_words"),
        lights=lights,
        bgm=bgm,
        sfx=tuple(dict(item) for item in (raw.get("sfx") or []) if isinstance(item, Mapping)),
        scene_parts=scene_parts,
        motifs=tuple(motifs),
        raw=dict(raw),
    )


def load_palettes(path: str | Path | None = None) -> dict[str, Palette]:
    """프리셋 파일을 읽어 ``{이름: Palette}`` 로 돌려준다."""
    source = preset_path(path)
    if not source.exists():
        raise PaletteError(
            f"팔레트 프리셋 파일을 찾을 수 없습니다: {source}\n"
            "저장소의 presets/myth_palettes.yaml 을 확인하거나 SHORTS_PALETTES 로 경로를 지정하세요."
        )
    try:
        raw = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise PaletteError(f"팔레트 YAML 문법 오류 ({source}): {exc}") from exc

    palettes_raw = raw.get("palettes")
    if not isinstance(palettes_raw, Mapping) or not palettes_raw:
        raise PaletteError(f"{source} 에 palettes 항목이 없습니다.")
    palettes = {str(name): _parse_palette(str(name), value) for name, value in palettes_raw.items()}
    default = str(raw.get("default") or "").strip()
    if default and default not in palettes:
        raise PaletteError(f"default 팔레트 '{default}' 가 palettes 에 없습니다.")
    return palettes


def palette_names(path: str | Path | None = None) -> list[str]:
    return list(load_palettes(path))


def default_palette_name(path: str | Path | None = None) -> str:
    source = preset_path(path)
    try:
        raw = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return "greek_olympus"
    default = str(raw.get("default") or "").strip()
    return default or "greek_olympus"


def get_palette(name: str | None = None, path: str | Path | None = None) -> Palette:
    """이름으로 팔레트를 꺼낸다. 이름이 없으면 파일의 default 를 쓴다."""
    palettes = load_palettes(path)
    key = (name or "").strip()
    if not key:
        key = default_palette_name(path)
    if key not in palettes:
        raise PaletteError(
            f"'{key}' 팔레트가 없습니다. 사용 가능: {', '.join(palettes)}\n"
            "새 톤을 쓰려면 presets/myth_palettes.yaml 에 항목을 추가하세요."
        )
    return palettes[key]


def resolve_palette(
    idea: str = "",
    name: str | None = None,
    path: str | Path | None = None,
) -> tuple[Palette, list[str]]:
    """팔레트를 고른다. 이름이 있으면 그대로, 없으면 아이디어 키워드로 판별한다.

    돌려주는 두 번째 값은 경고 목록(키워드로도 못 골라 기본값을 쓴 경우 등).
    """
    palettes = load_palettes(path)
    warnings: list[str] = []
    key = (name or "").strip()
    if key:
        if key not in palettes:
            raise PaletteError(
                f"'{key}' 팔레트가 없습니다. 사용 가능: {', '.join(palettes)}"
            )
        return palettes[key], warnings

    scored = sorted(
        ((palette.matches(idea), palette.name) for palette in palettes.values()),
        key=lambda item: (-item[0], item[1]),
    )
    best_score, best_name = scored[0] if scored else (0, default_palette_name(path))
    if best_score <= 0:
        fallback = default_palette_name(path)
        warnings.append(
            f"아이디어에서 장르 키워드를 찾지 못해 기본 팔레트 '{fallback}' 를 씁니다. "
            "profile['palette'] 로 직접 지정하거나 아이디어에 장르 단어를 넣어 주세요."
        )
        best_name = fallback if fallback in palettes else next(iter(palettes))
    return palettes[best_name], warnings
