"""프로필(``profiles/*.yaml``) 로딩과 스타일 값.

프로필은 "이 채널은 어떤 모양으로 나가는가"만 담는다. 코드는 프로필에 이름으로만
의존하므로, 새 채널 컨셉은 YAML 하나를 추가하는 것으로 끝난다.

``extends`` 로 부모 프로필을 상속할 수 있다(깊은 병합, 자식 우선).
"""

from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

from .models import DEFAULT_LANG, lang_primary, normalize_lang

PROFILE_DIR = Path(__file__).resolve().parent.parent / "profiles"
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


class ProfileError(ValueError):
    """프로필 YAML 이 규격에 맞지 않을 때."""


# ---------------------------------------------------------------------------
# 색 유틸 (Pillow 렌더러와 ASS 자막이 함께 쓴다)
# ---------------------------------------------------------------------------
def hex_to_rgb(value: str) -> tuple[int, int, int]:
    """``#rrggbb`` / ``#rgb`` / ``#rrggbbaa`` -> (r, g, b). 알파는 무시한다."""
    match = _HEX_RE.match(str(value or "").strip())
    if not match:
        raise ProfileError(f"색상 값은 #rrggbb 형식이어야 합니다: {value!r}")
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return tuple(int(digits[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def hex_to_ass(value: str, alpha: int = 0) -> str:
    """``#rrggbb`` -> ASS 색 표기 ``&HAABBGGRR`` (alpha 0=불투명, 255=투명)."""
    r, g, b = hex_to_rgb(value)
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def mix(color_a: str, color_b: str, ratio: float) -> str:
    """``ratio`` 0 -> a, 1 -> b 로 섞은 색."""
    ratio = max(0.0, min(1.0, float(ratio)))
    a, b = hex_to_rgb(color_a), hex_to_rgb(color_b)
    return "#" + "".join(f"{int(round(x + (y - x) * ratio)):02x}" for x, y in zip(a, b))


def shade(color: str, ratio: float = 0.3, ink: str = "#2b1a0e") -> str:
    """잉크 쪽으로 어둡게. 회색이 아니라 umber 로 가야 종이처럼 보인다."""
    return mix(color, ink, ratio)


def tint(color: str, ratio: float = 0.2, cream: str = "#fff7e8") -> str:
    """크림 쪽으로 밝게."""
    return mix(color, cream, ratio)


def relative_luminance(color: str) -> float:
    r, g, b = hex_to_rgb(color)

    def channel(value: int) -> float:
        c = value / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


# ---------------------------------------------------------------------------
# 스펙
# ---------------------------------------------------------------------------
@dataclass
class VideoSpec:
    width: int = 1080
    height: int = 1920
    fps: int = 30
    crf: int = 20
    preset: str = "medium"
    pix_fmt: str = "yuv420p"
    audio_bitrate: str = "192k"
    video_bitrate: str | None = None
    faststart: bool = True

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> "VideoSpec":
        raw = dict(raw or {})
        spec = cls(
            width=int(raw.get("width", 1080)),
            height=int(raw.get("height", 1920)),
            fps=int(raw.get("fps", 30)),
            crf=int(raw.get("crf", 20)),
            preset=str(raw.get("preset", "medium")),
            pix_fmt=str(raw.get("pix_fmt", "yuv420p")),
            audio_bitrate=str(raw.get("audio_bitrate", "192k")),
            video_bitrate=raw.get("video_bitrate"),
            faststart=bool(raw.get("faststart", True)),
        )
        if spec.width % 2 or spec.height % 2:
            raise ProfileError("video.width/height 는 짝수여야 합니다(H.264 yuv420p).")
        if spec.fps <= 0:
            raise ProfileError("video.fps 는 0보다 커야 합니다.")
        return spec


@dataclass
class SubtitleStyle:
    enabled: bool = True
    font_name: str = "Noto Sans KR"
    font_file: str | None = None  # libass fontsdir 로 넘길 파일 경로(선택)
    font_size: int = 58
    bold: bool = False
    italic: bool = False
    primary_colour: str = "#fff6e8"
    secondary_colour: str = "#e8c97a"
    outline_colour: str = "#2b1a0e"
    back_colour: str = "#000000"
    back_alpha: int = 0x66
    outline: float = 3.0
    shadow: float = 1.5
    border_style: int = 1  # 1=외곽선, 3=반투명 박스
    alignment: int = 2  # 2=아래 가운데
    margin_v: int = 260
    margin_h: int = 90
    max_chars_per_line: int = 16
    max_lines: int = 2
    uppercase: bool = False
    fade_ms: int = 120
    extra_style: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> "SubtitleStyle":
        raw = dict(raw or {})
        known = set(cls.__dataclass_fields__) - {"extra_style"}
        extra = {k: v for k, v in raw.items() if k not in known}
        style = cls(
            enabled=bool(raw.get("enabled", True)),
            font_name=str(raw.get("font_name", raw.get("font", "Noto Sans KR"))),
            font_file=raw.get("font_file"),
            font_size=int(raw.get("font_size", raw.get("size", 58))),
            bold=bool(raw.get("bold", False)),
            italic=bool(raw.get("italic", False)),
            primary_colour=str(raw.get("primary_colour", raw.get("primary_color", "#fff6e8"))),
            secondary_colour=str(raw.get("secondary_colour", raw.get("secondary_color", "#e8c97a"))),
            outline_colour=str(raw.get("outline_colour", raw.get("outline_color", "#2b1a0e"))),
            back_colour=str(raw.get("back_colour", raw.get("back_color", "#000000"))),
            back_alpha=int(raw.get("back_alpha", 0x66)),
            outline=float(raw.get("outline", 3.0)),
            shadow=float(raw.get("shadow", 1.5)),
            border_style=int(raw.get("border_style", 1)),
            alignment=int(raw.get("alignment", 2)),
            margin_v=int(raw.get("margin_v", 260)),
            margin_h=int(raw.get("margin_h", 90)),
            max_chars_per_line=int(raw.get("max_chars_per_line", 16)),
            max_lines=int(raw.get("max_lines", 2)),
            uppercase=bool(raw.get("uppercase", False)),
            fade_ms=int(raw.get("fade_ms", 120)),
            extra_style=extra,
        )
        for name in ("primary_colour", "secondary_colour", "outline_colour", "back_colour"):
            hex_to_rgb(getattr(style, name))
        if style.max_chars_per_line < 4:
            raise ProfileError("subtitles.max_chars_per_line 는 4 이상이어야 합니다.")
        if style.max_lines < 1:
            raise ProfileError("subtitles.max_lines 는 1 이상이어야 합니다.")
        return style


@dataclass
class DuckingSpec:
    enabled: bool = True
    threshold: float = 0.04
    ratio: float = 8.0
    attack_ms: int = 25
    release_ms: int = 350
    makeup: float = 1.0

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> "DuckingSpec":
        raw = dict(raw or {})
        duck = cls(
            enabled=bool(raw.get("enabled", True)),
            threshold=float(raw.get("threshold", 0.04)),
            ratio=float(raw.get("ratio", 8.0)),
            attack_ms=int(raw.get("attack_ms", 25)),
            release_ms=int(raw.get("release_ms", 350)),
            makeup=float(raw.get("makeup", 1.0)),
        )
        if not (0.0 < duck.threshold <= 1.0):
            raise ProfileError("audio.ducking.threshold 는 0과 1 사이여야 합니다.")
        return duck


@dataclass
class AudioSpec:
    narration_gain_db: float = 0.0
    bgm_gain_db: float = -20.0
    ducking: DuckingSpec = field(default_factory=DuckingSpec)
    head_padding_s: float = 0.25
    tail_padding_s: float = 0.5
    fade_in_s: float = 0.0
    fade_out_s: float = 0.6
    sample_rate: int = 48000
    channels: int = 2
    target_lufs: float | None = None
    limiter: float = 0.95

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> "AudioSpec":
        raw = dict(raw or {})
        return cls(
            narration_gain_db=float(raw.get("narration_gain_db", 0.0)),
            bgm_gain_db=float(raw.get("bgm_gain_db", -20.0)),
            ducking=DuckingSpec.from_dict(raw.get("ducking")),
            head_padding_s=float(raw.get("head_padding_s", 0.25)),
            tail_padding_s=float(raw.get("tail_padding_s", 0.5)),
            fade_in_s=float(raw.get("fade_in_s", 0.0)),
            fade_out_s=float(raw.get("fade_out_s", 0.6)),
            sample_rate=int(raw.get("sample_rate", 48000)),
            channels=int(raw.get("channels", 2)),
            target_lufs=(float(raw["target_lufs"]) if raw.get("target_lufs") not in (None, "") else None),
            limiter=float(raw.get("limiter", 0.95)),
        )


@dataclass
class TTSConfig:
    provider: str = "edge_tts"
    voice_by_lang: dict[str, str] = field(default_factory=dict)
    rate: str = "+0%"
    pitch: str = "+0Hz"
    volume: str = "+0%"
    speed: float = 1.0  #: 숫자 배속(1.0=원속). ``rate`` 문자열과 함께 쓰며, 캐시 키의 일부다.
    options: dict[str, Any] = field(default_factory=dict)

    def voice_for(self, lang: str) -> str | None:
        """``ko-KR`` -> ko-KR -> ko -> ko-* 순으로 음성을 찾는다."""
        if not self.voice_by_lang:
            return None
        wanted = normalize_lang(lang)
        table = {normalize_lang(k): v for k, v in self.voice_by_lang.items()}
        if wanted in table:
            return table[wanted]
        primary = lang_primary(wanted)
        if primary in table:
            return table[primary]
        for key, voice in table.items():
            if lang_primary(key) == primary:
                return voice
        return None

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> "TTSConfig":
        raw = dict(raw or {})
        known = {"provider", "voice_by_lang", "voices", "rate", "pitch", "volume", "speed"}
        options = {k: v for k, v in raw.items() if k not in known}
        try:
            speed = float(raw.get("speed", 1.0) or 1.0)
        except (TypeError, ValueError) as exc:
            raise ProfileError(f"tts.speed 는 숫자여야 합니다: {raw.get('speed')!r}") from exc
        if not 0.5 <= speed <= 2.0:
            raise ProfileError("tts.speed 는 0.5~2.0 사이여야 합니다(1.0 = 원속).")
        return cls(
            provider=str(raw.get("provider", "edge_tts")),
            voice_by_lang={str(k): str(v) for k, v in dict(raw.get("voice_by_lang") or raw.get("voices") or {}).items()},
            rate=str(raw.get("rate", "+0%")),
            pitch=str(raw.get("pitch", "+0Hz")),
            volume=str(raw.get("volume", "+0%")),
            speed=speed,
            options=options,
        )


@dataclass
class RendererConfig:
    name: str = "simple_card"
    options: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> "RendererConfig":
        raw = dict(raw or {})
        return cls(name=str(raw.get("name", "simple_card")), options=dict(raw.get("options") or {}))


@dataclass
class LayoutSpec:
    """화면 배치 기본값(9:16 프리뷰·4단계 자동편집·합성기가 함께 읽는다).

    이 값은 ``models.SubtitleLayout`` 으로 풀려 렌더까지 전달된다(자막은 ``\\pos`` 로,
    원어 자막 블러는 FFmpeg crop+boxblur/drawbox 로 실제 영상에 반영).
    요청 override 와 프로젝트 저장값(``meta.control_room.render``)이 있으면 그것이 우선한다.
    """

    top_title_lines: int = 2  #: 상단 고정 제목 줄 수(0 이면 상단 제목 없음)
    subtitle_y: float = 0.82  #: 자막 기본 세로 위치(0=맨 위, 1=맨 아래, 블록 가운데 기준)
    blur_original_subtitles: bool = False  #: 원어 자막이 박힌 소재에서 지울 영역 사용
    blur_box: dict[str, Any] | None = None  #: 블러 영역(비율 0~1). 없으면 기본 영역

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> "LayoutSpec":
        raw = dict(raw or {})
        box_raw = raw.get("blur_box")
        if box_raw is not None and not isinstance(box_raw, Mapping):
            raise ProfileError("layout.blur_box 는 객체여야 합니다(x/y/width/height/mode/strength).")
        layout = cls(
            top_title_lines=int(raw.get("top_title_lines", 2)),
            subtitle_y=float(raw.get("subtitle_y", 0.82)),
            blur_original_subtitles=bool(raw.get("blur_original_subtitles", False)),
            blur_box=dict(box_raw) if isinstance(box_raw, Mapping) else None,
        )
        if not 0.0 <= layout.subtitle_y <= 1.0:
            raise ProfileError("layout.subtitle_y 는 0.0~1.0 사이여야 합니다(0=맨 위, 1=맨 아래).")
        if layout.top_title_lines < 0:
            raise ProfileError("layout.top_title_lines 는 0 이상이어야 합니다.")
        return layout

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "top_title_lines": self.top_title_lines,
            "subtitle_y": round(float(self.subtitle_y), 3),
            "blur_original_subtitles": self.blur_original_subtitles,
        }
        if self.blur_box:
            data["blur_box"] = dict(self.blur_box)
        return data


@dataclass
class Profile:
    """한 채널 컨셉의 모든 스타일 값.

    ``id`` 는 파일 이름·프로필 선택 값(``profiles/<id>.yaml``)이고, ``name`` 은 합성기
    출력 파일명에 들어가는 이름이다. 기존 프로필은 ``name`` 만 있으므로 ``id`` 가 비면
    ``name``/파일 이름을 그대로 쓴다(하위 호환).
    """

    name: str
    description: str = ""
    video: VideoSpec = field(default_factory=VideoSpec)
    audio: AudioSpec = field(default_factory=AudioSpec)
    subtitles: SubtitleStyle = field(default_factory=SubtitleStyle)
    tts: TTSConfig = field(default_factory=TTSConfig)
    renderer: RendererConfig = field(default_factory=RendererConfig)
    palette: dict[str, str] = field(default_factory=dict)
    output_dir: str = "output"
    work_dir: str = "build"
    output_filename: str = "output_{lang}.mp4"
    default_lang: str = DEFAULT_LANG
    source_path: Path | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    # -- 채널 컨셉(계획 단계의 값) -----------------------------------------
    profile_id: str = ""  #: 프로필 선택 값(``profiles/<id>.yaml``)
    label: str = ""  #: UI 에 보이는 이름("상품 · 판촉/리뷰")
    sourcing_mode: str = "palette_prompt"  #: ``palette_prompt`` | ``media_basket`` | ``manual``
    visual_renderer: str = ""  #: 비우면 ``renderer.name``
    planner_tone: str = "epic_story"  #: 후킹/대본 톤(``src/planner/hooks.py``)
    tts_default_speed: float = 1.0  #: 이 채널의 기본 배속(프로필 ``tts.speed`` 가 없을 때)
    layout: LayoutSpec = field(default_factory=LayoutSpec)

    @property
    def size(self) -> tuple[int, int]:
        return self.video.size

    @property
    def renderer_name(self) -> str:
        """실제로 렌더링할 엔진 이름(프로필이 ``visual_renderer`` 로 덮어쓸 수 있다)."""
        return self.visual_renderer or self.renderer.name

    def color(self, role: str, default: str = "#e8dcc4") -> str:
        value = self.palette.get(role, default)
        hex_to_rgb(value)
        return value

    def palette_with_defaults(self) -> dict[str, str]:
        merged = dict(DEFAULT_PALETTE)
        merged.update(self.palette)
        return merged

    def summary(self) -> dict[str, Any]:
        """UI 선택 목록용 요약(API 키·네트워크 없이 파일만으로 만든다)."""
        return {
            "id": self.profile_id or self.name,
            "name": self.name,
            "label": self.label or self.name,
            "description": self.description,
            "sourcing_mode": self.sourcing_mode,
            "visual_renderer": self.renderer_name,
            "planner_tone": self.planner_tone,
            "tts_provider": self.tts.provider,
            "tts_default_speed": round(float(self.tts_default_speed or self.tts.speed or 1.0), 3),
            "default_lang": self.default_lang,
            "languages": sorted(self.tts.voice_by_lang),
            "size": list(self.size),
            "layout": self.layout.to_dict(),
            "audio": {
                # 렌더·tts-sync 가 장면마다 넣는 여백(UI 가 프리뷰·타임코드에서 같은 값을 쓴다).
                "head_padding_s": round(float(self.audio.head_padding_s), 3),
                "tail_padding_s": round(float(self.audio.tail_padding_s), 3),
            },
            "source_path": str(self.source_path) if self.source_path else None,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any], source: Path | None = None) -> "Profile":
        data = dict(raw or {})
        name = str(data.get("name") or (source.stem if source else "default"))
        palette = {}
        for key, value in dict(data.get("palette") or {}).items():
            hex_to_rgb(value)
            palette[str(key)] = str(value)
        output = dict(data.get("output") or {})
        tts = TTSConfig.from_dict(data.get("tts"))
        try:
            tts_default_speed = float(data.get("tts_default_speed", tts.speed) or tts.speed)
        except (TypeError, ValueError) as exc:
            raise ProfileError(f"tts_default_speed 는 숫자여야 합니다: {data.get('tts_default_speed')!r}") from exc
        if not 0.5 <= tts_default_speed <= 2.0:
            raise ProfileError("tts_default_speed 는 0.5~2.0 사이여야 합니다(1.0 = 원속).")
        profile = cls(
            name=name,
            description=str(data.get("description") or ""),
            video=VideoSpec.from_dict(data.get("video")),
            audio=AudioSpec.from_dict(data.get("audio")),
            subtitles=SubtitleStyle.from_dict(data.get("subtitles")),
            tts=tts,
            renderer=RendererConfig.from_dict(data.get("renderer")),
            palette=palette,
            output_dir=str(output.get("dir", data.get("output_dir", "output"))),
            work_dir=str(output.get("work_dir", data.get("work_dir", "build"))),
            output_filename=str(output.get("filename", data.get("output_filename", "output_{lang}.mp4"))),
            default_lang=normalize_lang(str(data.get("default_lang") or DEFAULT_LANG)) or DEFAULT_LANG,
            source_path=source,
            raw=data,
            profile_id=str(data.get("id") or (source.stem if source else name)).strip() or name,
            label=str(data.get("label") or ""),
            sourcing_mode=str(data.get("sourcing_mode") or "palette_prompt"),
            visual_renderer=str(data.get("visual_renderer") or ""),
            planner_tone=str(data.get("planner_tone") or "epic_story"),
            tts_default_speed=tts_default_speed,
            layout=LayoutSpec.from_dict(data.get("layout")),
        )
        if "{lang}" not in profile.output_filename:
            raise ProfileError("output.filename 에는 {lang} 자리표시자가 필요합니다(예: output_{lang}.mp4).")
        return profile


#: 프로필이 일부만 지정해도 렌더러가 동작하도록 두는 종이 팔레트 기본값.
DEFAULT_PALETTE: dict[str, str] = {
    "page": "#efe3cb",
    "page_dark": "#e2d3b6",
    "ground_light": "#d9c9a8",
    "ground_dark": "#b9a684",
    "subject": "#8c6b45",
    "subject_dark": "#6b4f33",
    "accent": "#b4553c",
    "accent_alt": "#6d7f57",
    "ink": "#2b1a0e",
    "edge_light": "#fff5e2",
    "haze": "#c8b696",
    "leak": "#c98f52",
    "key_light": "#ffdcb2",
}


# ---------------------------------------------------------------------------
# 로딩
# ---------------------------------------------------------------------------
def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError as exc:
        raise ProfileError(f"프로필 파일을 찾을 수 없습니다: {path}") from exc
    except yaml.YAMLError as exc:
        raise ProfileError(f"프로필 YAML 문법 오류 ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ProfileError(f"프로필 최상위는 매핑이어야 합니다: {path}")
    return data


def _deep_merge(base: Mapping[str, Any], child: Mapping[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(dict(base))
    for key, value in child.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _deep_merge(merged[key], value)  # type: ignore[arg-type]
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def profile_path(ref: str | Path, search_dirs: list[Path] | None = None) -> Path:
    """프로필 이름(``myth_papercraft``) 또는 경로를 실제 파일 경로로 해석한다."""
    candidate = Path(ref).expanduser()
    if candidate.suffix in {".yaml", ".yml"}:
        if candidate.exists():
            return candidate.resolve()
        for folder in search_dirs or []:
            if (folder / candidate).exists():
                return (folder / candidate).resolve()
        raise ProfileError(f"프로필 파일을 찾을 수 없습니다: {ref}")
    for folder in [candidate, *(search_dirs or []), PROFILE_DIR]:
        for suffix in (".yaml", ".yml"):
            path = folder / f"{candidate.name}{suffix}"
            if path.exists():
                return path.resolve()
    raise ProfileError(f"프로필을 찾을 수 없습니다: {ref} (profiles/ 폴더 확인)")


def load_profile(ref: str | Path, search_dirs: list[Path] | None = None, _seen: tuple[Path, ...] = ()) -> Profile:
    """프로필을 읽고 ``extends`` 체인을 해석해 완성된 Profile 을 돌려준다."""
    path = profile_path(ref, search_dirs)
    if path in _seen:
        chain = " -> ".join(str(p.name) for p in (*_seen, path))
        raise ProfileError(f"프로필 extends 순환이 있습니다: {chain}")
    data = _read_yaml(path)
    parent_ref = data.pop("extends", None)
    if parent_ref:
        parent = load_profile(str(parent_ref), search_dirs=[path.parent, *(search_dirs or [])], _seen=(*_seen, path))
        merged = _deep_merge(parent.raw, data)
        merged.setdefault("name", data.get("name") or path.stem)
        profile = Profile.from_dict(merged, source=path)
        return profile
    return Profile.from_dict(data, source=path)


def list_profiles(search_dirs: list[Path] | None = None) -> list[Path]:
    seen: dict[str, Path] = {}
    for folder in [*(search_dirs or []), PROFILE_DIR]:
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.y*ml")):
            seen.setdefault(path.stem, path)
    return list(seen.values())


def profile_summaries(search_dirs: list[Path] | None = None) -> list[dict[str, Any]]:
    """``profiles/*.yaml`` 을 읽어 UI 선택 목록용 요약을 만든다(API 키·네트워크 불필요).

    깨진 프로필 하나가 목록 전체를 막지 않도록, 읽지 못한 파일은 ``error`` 키를 달아
    돌려준다(선택 목록에서 바로 고칠 수 있게).
    """
    summaries: list[dict[str, Any]] = []
    for path in list_profiles(search_dirs):
        try:
            summaries.append(load_profile(path).summary())
        except (ProfileError, OSError) as exc:
            summaries.append(
                {
                    "id": path.stem,
                    "name": path.stem,
                    "label": path.stem,
                    "source_path": str(path),
                    "error": str(exc),
                }
            )
    summaries.sort(key=lambda item: (item.get("error") is not None, str(item.get("id"))))
    return summaries


def default_profile_dir() -> Path:
    return Path(os.environ.get("SHORTS_PROFILE_DIR", PROFILE_DIR))
