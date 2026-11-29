"""공통 중간 규격(intermediate representation)과 단계 사이 계약.

이 모듈은 파이프라인의 모든 단계가 공유하는 데이터 계약만 담는다. TTS 공급자,
비주얼 렌더러, FFmpeg 합성기는 모두 여기의 객체를 받고 돌려준다. 따라서 새 공급자나
새 렌더러를 붙일 때 이 파일의 규격만 지키면 나머지 단계는 그대로 쓸 수 있다.

흐름
    StoryScript ──(언어별)──> SceneSpec ──TTS──> NarrationTrack
                                    └──Renderer──> SceneRender ──Composer──> output_{lang}.mp4

계약 지도(만드는 곳 -> 쓰는 곳)
    LocalizedText      대본 JSON / 플래너        -> 모든 단계
    SceneSpec          StoryScript               -> pipeline, TTS 공급자, renderer, server
    StoryScript        대본 JSON / 플래너        -> pipeline, cli, server, mcp_bridge
    RenderRequest      pipeline                   -> VisualRenderer 구현체
    WordTiming         TTS 공급자                 -> subtitles
    NarrationTrack     TTS 공급자                 -> pipeline, composer
    SubtitleCue        subtitles                  -> composer(.ass), BuildResult
    SceneRender        VisualRenderer             -> composer, BuildResult, server
    ComposeArtifacts   Composer                   -> pipeline(-> BuildResult)
    BuildResult        pipeline                   -> cli, server.jobs

의존 규칙
    * 이 모듈은 표준 라이브러리만 import 한다(프로젝트 내부 모듈을 import 하지 않는다).
      그래야 어느 단계에서도 안전하게 import 할 수 있고, 순환 import 가 생기지 않는다.
    * 타입 힌트만 필요한 ``Profile`` 같은 객체는 ``TYPE_CHECKING`` 으로 가져와
      런타임 의존을 만들지 않는다(``RenderRequest.from_profile`` 참고).
    * 단계별 인터페이스(추상 클래스)는 각 공급자 패키지에 두고, 여기에는 "주고받는 값"만 둔다.
      - ``providers/tts/base.py``      → TTSProvider
      - ``providers/renderer/base.py`` → VisualRenderer
      - ``planner/contract.py``        → PlannerProvider

더 자세한 구조 지도는 ``docs/ARCHITECTURE.md`` 참고.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator, Mapping

if TYPE_CHECKING:  # 런타임 의존 없이 타입만 빌린다(순환 import 방지).
    from .profile import Profile

DEFAULT_LANG = "ko"

#: 씬 id 가 비어 있을 때 붙이는 기본 접두사 (scene_01, scene_02, ...)
SCENE_ID_PREFIX = "scene"


class ScriptError(ValueError):
    """스크립트 JSON 이 파이프라인이 기대하는 규격이 아닐 때."""


def normalize_lang(code: str) -> str:
    """언어 코드를 비교 가능한 형태로 정규화한다. ``ko_KR`` / ``KO-kr`` -> ``ko-kr``."""
    return (code or "").strip().replace("_", "-").lower()


def lang_primary(code: str) -> str:
    """``ko-KR`` -> ``ko``. 프로필/음성 매핑에서 지역 코드 없는 키를 찾을 때 쓴다."""
    return normalize_lang(code).split("-")[0]


@dataclass(frozen=True)
class LocalizedText(Mapping[str, str]):
    """언어별 문자열 묶음.

    스크립트 JSON 에서는 두 가지 표기를 모두 허용한다::

        "narration": "한국어 문장"                      # 기본 언어(ko)로 취급
        "narration": {"ko": "한국어", "en": "English"}  # 다국어
    """

    entries: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        cleaned: dict[str, str] = {}
        for key, value in dict(self.entries).items():
            if value is None:
                continue
            text = str(value).strip()
            if text:
                cleaned[normalize_lang(str(key))] = text
        object.__setattr__(self, "entries", cleaned)

    # -- 생성 ---------------------------------------------------------------
    @classmethod
    def coerce(cls, raw: Any) -> "LocalizedText":
        if raw is None:
            return cls({})
        if isinstance(raw, LocalizedText):
            return raw
        if isinstance(raw, str):
            return cls({DEFAULT_LANG: raw})
        if isinstance(raw, Mapping):
            return cls({str(k): str(v) for k, v in raw.items() if v is not None})
        raise ScriptError(f"다국어 텍스트는 문자열 또는 {{언어: 문자열}} 이어야 합니다: {raw!r}")

    @classmethod
    def from_dict(cls, raw: Any) -> "LocalizedText":
        return cls.coerce(raw)

    # -- Mapping ------------------------------------------------------------
    def __getitem__(self, key: str) -> str:
        return self.entries[normalize_lang(key)]

    def __iter__(self) -> Iterator[str]:
        return iter(self.entries)

    def __len__(self) -> int:
        return len(self.entries)

    def __bool__(self) -> bool:
        return bool(self.entries)

    # -- 조회 ---------------------------------------------------------------
    @property
    def languages(self) -> list[str]:
        return list(self.entries)

    def resolve(
        self,
        lang: str,
        fallback_lang: str = DEFAULT_LANG,
        default: str = "",
    ) -> str:
        """``lang`` 의 문장을 찾고, 없으면 지역 코드 제거 -> 기본 언어 -> 첫 문장 순으로 떨어진다."""
        key = normalize_lang(lang)
        if key in self.entries:
            return self.entries[key]
        primary = lang_primary(key)
        if primary in self.entries:
            return self.entries[primary]
        for stored, text in self.entries.items():
            if lang_primary(stored) == primary:
                return text
        fallback = normalize_lang(fallback_lang)
        if fallback in self.entries:
            return self.entries[fallback]
        for stored, text in self.entries.items():
            if lang_primary(stored) == lang_primary(fallback):
                return text
        return next(iter(self.entries.values()), default)

    def get_in(self, lang: str, fallback_lang: str = DEFAULT_LANG) -> str:
        """``resolve`` 의 짧은 별칭."""
        return self.resolve(lang, fallback_lang)

    def to_dict(self) -> dict[str, str]:
        return dict(self.entries)


@dataclass(frozen=True)
class WordTiming:
    """TTS 가 돌려준 단어 단위 타임스탬프(초)."""

    word: str
    start_s: float
    end_s: float

    @property
    def duration_s(self) -> float:
        return max(0.0, self.end_s - self.start_s)

    def to_dict(self) -> dict[str, Any]:
        return {"word": self.word, "start_s": round(self.start_s, 3), "end_s": round(self.end_s, 3)}


@dataclass(frozen=True)
class SubtitleCue:
    """최종 타임라인 기준 자막 한 줄(초)."""

    start_s: float
    end_s: float
    text: str

    @property
    def duration_s(self) -> float:
        return max(0.0, self.end_s - self.start_s)

    def shifted(self, offset_s: float) -> "SubtitleCue":
        return SubtitleCue(self.start_s + offset_s, self.end_s + offset_s, self.text)

    def to_dict(self) -> dict[str, Any]:
        return {"start_s": round(self.start_s, 3), "end_s": round(self.end_s, 3), "text": self.text}


@dataclass
class NarrationTrack:
    """한 장면·한 언어의 나레이션 결과."""

    lang: str
    duration_s: float
    audio_path: Path | None = None
    voice: str = ""
    provider: str = ""
    words: list[WordTiming] = field(default_factory=list)
    sample_rate: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def has_audio(self) -> bool:
        return bool(self.audio_path and Path(self.audio_path).exists())

    def to_dict(self) -> dict[str, Any]:
        return {
            "lang": self.lang,
            "duration_s": round(self.duration_s, 3),
            "audio_path": str(self.audio_path) if self.audio_path else None,
            "voice": self.voice,
            "provider": self.provider,
            "words": [w.to_dict() for w in self.words],
            "sample_rate": self.sample_rate,
            "meta": self.meta,
        }


@dataclass
class SceneSpec:
    """스크립트의 한 장면. 대본 + 비주얼 지시 + 선택적 아트 경로."""

    id: str
    narration: LocalizedText
    heading: LocalizedText | None = None
    visual: LocalizedText | None = None
    asset: LocalizedText | None = None
    duration_hint_s: float | None = None
    mood: str = "day"
    transition: str = "fade"
    notes: str = ""
    extras: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any], index: int = 1) -> "SceneSpec":
        if not isinstance(raw, Mapping):
            raise ScriptError(f"scene[{index}] 는 객체여야 합니다: {raw!r}")
        scene_id = str(raw.get("id") or f"{SCENE_ID_PREFIX}_{index:02d}").strip()
        narration = LocalizedText.coerce(raw.get("narration"))
        if not narration:
            raise ScriptError(f"scene '{scene_id}' 에 narration 이 비어 있습니다.")
        hint = raw.get("duration_hint_s", raw.get("duration_s"))
        duration_hint = float(hint) if hint not in (None, "") else None
        if duration_hint is not None and duration_hint <= 0:
            raise ScriptError(f"scene '{scene_id}' 의 duration_hint_s 는 0보다 커야 합니다.")
        extras = {k: v for k, v in raw.items() if k not in SCENE_KNOWN_KEYS}
        return cls(
            id=scene_id,
            narration=narration,
            heading=LocalizedText.coerce(raw["heading"]) if raw.get("heading") else None,
            visual=LocalizedText.coerce(raw["visual"]) if raw.get("visual") else None,
            asset=LocalizedText.coerce(raw["asset"]) if raw.get("asset") else None,
            duration_hint_s=duration_hint,
            mood=str(raw.get("mood") or "day"),
            transition=str(raw.get("transition") or "fade"),
            notes=str(raw.get("notes") or ""),
            extras=extras,
        )

    def heading_for(self, lang: str, fallback_lang: str = DEFAULT_LANG) -> str:
        return self.heading.resolve(lang, fallback_lang) if self.heading else ""

    def visual_for(self, lang: str, fallback_lang: str = DEFAULT_LANG) -> str:
        return self.visual.resolve(lang, fallback_lang) if self.visual else ""

    def asset_for(self, lang: str, fallback_lang: str = DEFAULT_LANG) -> str:
        return self.asset.resolve(lang, fallback_lang) if self.asset else ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "narration": self.narration.to_dict()}
        if self.heading:
            data["heading"] = self.heading.to_dict()
        if self.visual:
            data["visual"] = self.visual.to_dict()
        if self.asset:
            data["asset"] = self.asset.to_dict()
        if self.duration_hint_s is not None:
            data["duration_hint_s"] = self.duration_hint_s
        data["mood"] = self.mood
        data["transition"] = self.transition
        if self.notes:
            data["notes"] = self.notes
        data.update(self.extras)
        return data


#: SceneSpec 이 직접 소비하는 키. 이 밖의 키는 ``SceneSpec.extras`` 로 보존된다.
#: (서버가 대본을 정규화할 때도 같은 목록을 써야 확장 필드를 잃지 않는다.)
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


@dataclass
class StoryScript:
    """릴스/쇼츠 한 편의 대본. 언어별 문장과 장면 구성을 함께 들고 있다."""

    slug: str
    title: LocalizedText
    scenes: list[SceneSpec]
    default_lang: str = DEFAULT_LANG
    bgm: LocalizedText | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    # -- 생성 ---------------------------------------------------------------
    @classmethod
    def from_dict(cls, raw: Mapping[str, Any], source: str | Path | None = None) -> "StoryScript":
        if not isinstance(raw, Mapping):
            raise ScriptError(f"스크립트 최상위는 객체여야 합니다 (source={source})")
        scenes_raw = raw.get("scenes") or []
        if not isinstance(scenes_raw, list) or not scenes_raw:
            raise ScriptError(f"스크립트에 scenes 배열이 필요합니다 (source={source})")
        scenes = [SceneSpec.from_dict(item, i) for i, item in enumerate(scenes_raw, start=1)]
        seen: set[str] = set()
        for scene in scenes:
            if scene.id in seen:
                raise ScriptError(f"씬 id 가 중복됩니다: {scene.id}")
            seen.add(scene.id)

        slug = str(raw.get("slug") or slugify(raw.get("title") or "shorts")).strip()
        title = LocalizedText.coerce(raw.get("title") or slug)
        default_lang = normalize_lang(str(raw.get("default_lang") or DEFAULT_LANG)) or DEFAULT_LANG
        if default_lang not in title:
            # 제목에 기본 언어가 없으면 첫 문장을 기본 언어로 승격한다.
            title = LocalizedText({**title.to_dict(), default_lang: title.resolve(default_lang)})
        bgm_raw = raw.get("bgm")
        bgm = LocalizedText.coerce(bgm_raw) if bgm_raw else None
        meta = dict(raw.get("meta") or {})
        script = cls(slug=slug, title=title, scenes=scenes, default_lang=default_lang, bgm=bgm, meta=meta)
        script.validate(raise_on_error=True)
        return script

    @classmethod
    def from_json(cls, path: str | Path) -> "StoryScript":
        path = Path(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ScriptError(f"스크립트 파일을 찾을 수 없습니다: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ScriptError(f"스크립트 JSON 문법 오류 ({path}): {exc}") from exc
        return cls.from_dict(raw, source=path)

    # -- 조회 ---------------------------------------------------------------
    @property
    def languages(self) -> list[str]:
        """장면들에 등장하는 모든 언어. 기본 언어가 항상 맨 앞에 온다."""
        order: list[str] = [self.default_lang]
        for scene in self.scenes:
            for lang in scene.narration.languages:
                if lang not in order:
                    order.append(lang)
        return order

    def title_for(self, lang: str) -> str:
        return self.title.resolve(lang, self.default_lang, default=self.slug)

    def bgm_for(self, lang: str) -> str:
        return self.bgm.resolve(lang, self.default_lang) if self.bgm else ""

    def scene(self, scene_id: str) -> SceneSpec:
        for item in self.scenes:
            if item.id == scene_id:
                return item
        raise KeyError(scene_id)

    def text_for(self, scene: SceneSpec, lang: str) -> str:
        return scene.narration.resolve(lang, self.default_lang)

    # -- 검증 ---------------------------------------------------------------
    def validate(self, raise_on_error: bool = False) -> list[str]:
        """치명적 문제는 ScriptError, 언어 누락 같은 경고는 문자열 목록으로 돌려준다."""
        warnings: list[str] = []
        errors: list[str] = []
        if not self.scenes:
            errors.append("scenes 가 비어 있습니다.")
        for scene in self.scenes:
            if self.default_lang not in scene.narration:
                if not scene.narration.resolve(self.default_lang):
                    errors.append(f"scene '{scene.id}' 에 기본 언어({self.default_lang}) 문장이 없습니다.")
            for lang in self.languages:
                if lang_primary(lang) not in {lang_primary(k) for k in scene.narration.languages}:
                    warnings.append(
                        f"scene '{scene.id}' 에 '{lang}' 문장이 없어 {self.default_lang} 문장으로 대체됩니다."
                    )
            text = self.text_for(scene, self.default_lang)
            if len(text) > 600:
                warnings.append(f"scene '{scene.id}' 문장이 {len(text)}자로 깁니다(권장 200자 이하).")
        if errors and raise_on_error:
            raise ScriptError(" / ".join(errors))
        return warnings + errors

    # -- 저장 ---------------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "slug": self.slug,
            "title": self.title.to_dict(),
            "default_lang": self.default_lang,
            "scenes": [scene.to_dict() for scene in self.scenes],
        }
        if self.bgm:
            data["bgm"] = self.bgm.to_dict()
        if self.meta:
            data["meta"] = self.meta
        return data

    def to_json(self, path: str | Path, indent: int = 2) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=indent) + "\n", encoding="utf-8")
        return path


@dataclass
class RenderRequest:
    """렌더러에게 넘기는 한 장면의 모든 재료(파이프라인 -> 렌더러 계약).

    ``VisualRenderer.render_still`` / ``render_clip`` 은 이 객체만 보고 그림을 만든다.
    프로필 값은 ``from_profile`` 에서 이미 풀어 담기므로, 렌더러는 프로필 구조를 몰라도 된다.
    """

    scene: SceneSpec
    lang: str
    duration_s: float
    out_dir: Path
    size: tuple[int, int] = (1080, 1920)
    fps: int = 30
    palette: dict[str, str] = field(default_factory=dict)
    script_title: str = ""
    index: int = 0
    total: int = 1
    make_clip: bool = True
    subtitle_text: str = ""
    fallback_lang: str = "ko"
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def width(self) -> int:
        return self.size[0]

    @property
    def height(self) -> int:
        return self.size[1]

    @property
    def slug(self) -> str:
        return f"{self.index + 1:02d}_{self.scene.id}"

    def out_path(self, suffix: str) -> Path:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        return self.out_dir / f"{self.slug}_{self.lang}{suffix}"

    @classmethod
    def from_profile(
        cls,
        scene: SceneSpec,
        lang: str,
        duration_s: float,
        out_dir: Path,
        profile: "Profile",
        *,
        script_title: str = "",
        index: int = 0,
        total: int = 1,
        make_clip: bool = True,
        subtitle_text: str = "",
    ) -> "RenderRequest":
        """프로필에서 렌더러가 필요한 값만 펼쳐 담는다(렌더러는 프로필을 import 하지 않는다)."""
        return cls(
            scene=scene,
            lang=lang,
            duration_s=duration_s,
            out_dir=out_dir,
            size=profile.size,
            fps=profile.video.fps,
            palette=profile.palette_with_defaults(),
            script_title=script_title,
            index=index,
            total=total,
            make_clip=make_clip,
            subtitle_text=subtitle_text,
            fallback_lang=profile.default_lang,
            options=dict(profile.renderer.options),
        )


@dataclass
class SceneRender:
    """한 장면의 비주얼 산출물. 클립이 있으면 클립을, 없으면 스틸을 영상 소스로 쓴다."""

    scene_id: str
    lang: str
    duration_s: float
    still_path: Path | None = None
    clip_path: Path | None = None
    renderer: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    requested_renderer: str = ""  #: 폴백이 일어났을 때, 원래 프로필이 요청한 렌더러
    fallback_reason: str = ""  #: 왜 폴백했는지(사람이 읽는 문장)

    @property
    def video_source(self) -> Path:
        if self.clip_path and Path(self.clip_path).exists():
            return Path(self.clip_path)
        if self.still_path and Path(self.still_path).exists():
            return Path(self.still_path)
        raise FileNotFoundError(f"scene '{self.scene_id}' 의 렌더 산출물이 없습니다.")

    @property
    def is_still(self) -> bool:
        return not (self.clip_path and Path(self.clip_path).exists())

    @property
    def used_fallback(self) -> bool:
        return bool(self.requested_renderer)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "scene_id": self.scene_id,
            "lang": self.lang,
            "duration_s": round(self.duration_s, 3),
            "still_path": str(self.still_path) if self.still_path else None,
            "clip_path": str(self.clip_path) if self.clip_path else None,
            "renderer": self.renderer,
            "meta": self.meta,
        }
        if self.requested_renderer:
            data["requested_renderer"] = self.requested_renderer
            data["fallback_reason"] = self.fallback_reason
        return data


@dataclass
class ComposeArtifacts:
    """합성기가 돌려주는 산출물 경로 묶음(합성기 -> 파이프라인 계약).

    ``output_path`` 만 필수고, 자막/나레이션/믹스 파일은 합성기가 만들었을 때만 채운다.
    """

    output_path: Path
    subtitle_path: Path | None = None
    narration_path: Path | None = None
    mix_path: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_path": str(self.output_path),
            "subtitle_path": str(self.subtitle_path) if self.subtitle_path else None,
            "narration_path": str(self.narration_path) if self.narration_path else None,
            "mix_path": str(self.mix_path) if self.mix_path else None,
        }


@dataclass
class BuildResult:
    """한 언어 빌드의 결과 요약. CLI 가 이 객체를 출력하고, 테스트가 검증한다."""

    script_slug: str
    lang: str
    output_path: Path
    duration_s: float
    subtitle_path: Path | None = None
    narration_path: Path | None = None
    mix_path: Path | None = None
    scenes: list[SceneRender] = field(default_factory=list)
    cues: list[SubtitleCue] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    work_dir: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "script_slug": self.script_slug,
            "lang": self.lang,
            "output_path": str(self.output_path),
            "duration_s": round(self.duration_s, 3),
            "subtitle_path": str(self.subtitle_path) if self.subtitle_path else None,
            "narration_path": str(self.narration_path) if self.narration_path else None,
            "mix_path": str(self.mix_path) if self.mix_path else None,
            "scenes": [scene.to_dict() for scene in self.scenes],
            "cues": [cue.to_dict() for cue in self.cues],
            "warnings": list(self.warnings),
            "work_dir": str(self.work_dir) if self.work_dir else None,
        }


def slugify(value: Any, fallback: str = "shorts") -> str:
    """제목/아이디어를 파일·폴더 이름에 쓸 수 있는 slug 로(한글은 유지).

    서버(``src.server.schema``)도 같은 규칙을 쓰도록 공개한다(규칙이 두 벌이면 어긋난다).
    """
    text = str(value).strip().lower()
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    text = re.sub(r"[\s_]+", "-", text).strip("-")
    return text or fallback
