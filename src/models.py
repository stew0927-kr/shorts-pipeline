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

편(Episode) 운영 계약 — 서버·UI·에이전트가 같은 이름을 쓰도록 여기에 둔다.
    EpisodeMeta        server.store               -> server.app, UI 목록/배너, tts-sync
    SceneText          server.app                 -> cached_sentence TTS(문장 타임코드 입력)
    SentenceTiming     TTS 공급자                 -> tts-sync 응답, 3단계 타임코드표
    SceneTiming        TTS 공급자                 -> tts-sync 응답, 컷 길이 반영
    TTSSyncResult      TTS 공급자                 -> server.app, UI
    AssetRef           server.store / API         -> used_assets.json, 중복 소재 필터
    HookChip           planner.hooks              -> server.app, 3단계 후킹 칩
    HookChipResult     planner.hooks              -> server.app, UI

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
from typing import TYPE_CHECKING, Any, Callable, Iterator, Mapping

if TYPE_CHECKING:  # 런타임 의존 없이 타입만 빌린다(순환 import 방지).
    from .profile import Profile

DEFAULT_LANG = "ko"

#: 씬 id 가 비어 있을 때 붙이는 기본 접두사 (scene_01, scene_02, ...)
SCENE_ID_PREFIX = "scene"

# ---------------------------------------------------------------------------
# 편(Episode) 상태 — 6단계 워크플로우
# ---------------------------------------------------------------------------
#: 편 목록/배너가 쓰는 상태. ``blocked`` 는 "사람이 풀어야 진행"(한도 소진·로그인 필요 등).
EPISODE_STATUS_IN_PROGRESS = "in_progress"
EPISODE_STATUS_DONE = "done"
EPISODE_STATUS_BLOCKED = "blocked"
EPISODE_STATUS_TRASH = "trash"
EPISODE_STATUSES: tuple[str, ...] = (
    EPISODE_STATUS_IN_PROGRESS,
    EPISODE_STATUS_DONE,
    EPISODE_STATUS_BLOCKED,
    EPISODE_STATUS_TRASH,
)
EPISODE_STATUS_DEFAULT = EPISODE_STATUS_IN_PROGRESS
EPISODE_STATUS_LABELS: dict[str, str] = {
    EPISODE_STATUS_IN_PROGRESS: "진행 중",
    EPISODE_STATUS_DONE: "완료",
    EPISODE_STATUS_BLOCKED: "막힘",
    EPISODE_STATUS_TRASH: "휴지통",
}

#: 1:주제·링크 2:소재 3:대본·음성 4:자동편집 5:썸네일·제목 6:내보내기
EPISODE_STEPS: tuple[int, ...] = (1, 2, 3, 4, 5, 6)
EPISODE_STEP_DEFAULT = 1
EPISODE_STEP_LABELS: dict[int, str] = {
    1: "주제·링크",
    2: "소재",
    3: "대본·음성",
    4: "자동편집",
    5: "썸네일·제목",
    6: "내보내기",
}

#: 편을 만들 때 프로필을 고르지 않으면 쓰는 기본 채널 컨셉(``profiles/<id>.yaml``).
DEFAULT_PROFILE = "myth_papercraft"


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


# ===========================================================================
# 편(Episode) 운영 계약
# ===========================================================================
def normalize_episode_status(
    value: Any,
    *,
    strict: bool = False,
    default: str = EPISODE_STATUS_DEFAULT,
) -> str:
    """``in_progress|done|blocked|trash`` 로 정규화한다.

    ``strict=False``(저장된 파일을 읽을 때)는 모르는 값을 기본값으로 되돌려 편 전체를
    못 읽게 만들지 않고, ``strict=True``(API 입력)는 ``ScriptError`` 로 거부한다.
    """
    text = str(value or "").strip().lower()
    if text in EPISODE_STATUSES:
        return text
    if strict:
        raise ScriptError(f"편 상태는 {', '.join(EPISODE_STATUSES)} 중 하나여야 합니다: {value!r}")
    return default


def normalize_episode_step(
    value: Any,
    *,
    strict: bool = False,
    default: int = EPISODE_STEP_DEFAULT,
) -> int:
    """1~6 단계 번호로 정규화한다(``"3"``/``3.0`` 허용)."""
    if value in (None, ""):
        if strict:
            raise ScriptError("편 단계(step)가 비어 있습니다.")
        return default
    try:
        step = int(float(value))
    except (TypeError, ValueError):
        if strict:
            raise ScriptError(f"편 단계(step)는 1~6 숫자여야 합니다: {value!r}") from None
        return default
    if step in EPISODE_STEPS:
        return step
    if strict:
        raise ScriptError(f"편 단계(step)는 1~6 사이여야 합니다: {value!r}")
    return default


@dataclass(frozen=True)
class EpisodeMeta:
    """편 하나의 운영 상태(대본과 별개로 목록·배너가 읽는 값).

    ``story.json`` 의 ``meta.control_room.episode`` 에 저장되므로 대본 규격
    (:class:`StoryScript`)과 하위 호환이 유지된다. 값이 없는 예전 ``story.json`` 은
    기본값(진행 중·1단계·기본 프로필)으로 읽힌다.
    """

    status: str = EPISODE_STATUS_DEFAULT
    step: int = EPISODE_STEP_DEFAULT
    blocked_reason: str | None = None
    profile: str = DEFAULT_PROFILE

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", normalize_episode_status(self.status))
        object.__setattr__(self, "step", normalize_episode_step(self.step))
        reason = str(self.blocked_reason).strip() if self.blocked_reason not in (None, "") else None
        object.__setattr__(self, "blocked_reason", reason or None)
        profile = str(self.profile or "").strip() or DEFAULT_PROFILE
        object.__setattr__(self, "profile", profile)

    # -- 생성 ---------------------------------------------------------------
    @classmethod
    def coerce(cls, raw: Any, *, strict: bool = False) -> "EpisodeMeta":
        if raw is None:
            return cls()
        if isinstance(raw, EpisodeMeta):
            return raw
        if not isinstance(raw, Mapping):
            if strict:
                raise ScriptError(f"episode 는 객체여야 합니다: {raw!r}")
            return cls()
        data = dict(raw)
        return cls(
            status=normalize_episode_status(data.get("status"), strict=strict),
            step=normalize_episode_step(data.get("step"), strict=strict),
            blocked_reason=data.get("blocked_reason"),
            profile=str(data.get("profile") or DEFAULT_PROFILE),
        )

    # -- 수정 ---------------------------------------------------------------
    def with_patch(self, patch: Mapping[str, Any] | None, *, strict: bool = True) -> "EpisodeMeta":
        """넘어온 필드만 바꾼 새 값을 돌려준다(부분 수정)."""
        data = dict(patch or {})
        unknown = set(data) - set(EPISODE_META_FIELDS)
        if unknown and strict:
            raise ScriptError(f"episode 에 없는 필드입니다: {', '.join(sorted(unknown))}")
        return EpisodeMeta.coerce({**self.to_dict(), **{k: v for k, v in data.items() if k in EPISODE_META_FIELDS}}, strict=strict)

    @property
    def is_blocked(self) -> bool:
        return self.status == EPISODE_STATUS_BLOCKED

    @property
    def step_label(self) -> str:
        return EPISODE_STEP_LABELS.get(self.step, "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "step": self.step,
            "blocked_reason": self.blocked_reason,
            "profile": self.profile,
        }


#: EpisodeMeta 가 직접 소비하는 키(서버 schema 와 같은 목록이어야 한다).
EPISODE_META_FIELDS = ("status", "step", "blocked_reason", "profile")


# ===========================================================================
# 문장 단위 타임코드 (cached_sentence TTS <-> 서버/UI)
# ===========================================================================
@dataclass(frozen=True)
class SceneText:
    """문장 타임코드를 만들 장면 하나(대본 -> TTS 입력).

    문장을 나누는 것은 TTS 공급자의 몫이고, 이미 나눠 둔 문장을 넘기고 싶으면
    ``sentences`` 를 채운다(에이전트/사람이 직접 나문 대본을 주입하는 경로).
    """

    scene_id: str
    text: str
    hint_duration_s: float | None = None
    index: int = 0
    sentences: tuple[str, ...] = ()

    def resolved_sentences(self, splitter: "SentenceSplitter") -> list[str]:
        if self.sentences:
            return [item for item in (str(s).strip() for s in self.sentences) if item]
        return splitter(self.text)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"scene_id": self.scene_id, "text": self.text, "index": self.index}
        if self.hint_duration_s is not None:
            data["hint_duration_s"] = round(float(self.hint_duration_s), 3)
        if self.sentences:
            data["sentences"] = list(self.sentences)
        return data


#: ``SceneText.resolved_sentences`` 가 받는 문장 분리 함수의 모양(타입 힌트 전용).
SentenceSplitter = Callable[[str], list[str]]


@dataclass(frozen=True)
class SentenceTiming:
    """문장 하나의 합성 결과 타임코드(초).

    ``cached`` 는 이번 호출에서 합성하지 않고 캐시를 재사용했다는 뜻이다.
    ``start_s``/``end_s`` 는 전체 타임라인 기준(첫 문장이 0.0).
    """

    index: int
    text: str
    start_s: float
    end_s: float
    duration_s: float
    cached: bool = False
    scene_id: str = ""
    audio_path: Path | None = None
    voice: str = ""
    speed: float = 1.0

    def shifted(self, offset_s: float) -> "SentenceTiming":
        """다른 장면 뒤로 밀어 붙인 사본(장면 시작 offset 반영)."""
        shift = float(offset_s)
        return SentenceTiming(
            index=self.index,
            text=self.text,
            start_s=round(self.start_s + shift, 3),
            end_s=round(self.end_s + shift, 3),
            duration_s=self.duration_s,
            cached=self.cached,
            scene_id=self.scene_id,
            audio_path=self.audio_path,
            voice=self.voice,
            speed=self.speed,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "text": self.text,
            "start_s": round(self.start_s, 3),
            "end_s": round(self.end_s, 3),
            "duration_s": round(self.duration_s, 3),
            "cached": self.cached,
            "scene_id": self.scene_id,
            "audio_path": str(self.audio_path) if self.audio_path else None,
            "voice": self.voice,
            "speed": round(float(self.speed), 3),
        }


@dataclass
class SceneTiming:
    """장면 하나의 타임코드 묶음(문장들 + 실제/힌트 길이)."""

    scene_id: str
    index: int
    text: str
    start_s: float
    end_s: float
    duration_s: float  #: 나레이션 실제 길이(문장 합)
    hint_duration_s: float | None = None  #: 대본의 duration_hint_s
    sentences: list[SentenceTiming] = field(default_factory=list)

    @property
    def effective_duration_s(self) -> float:
        """4단계 컷 길이에 쓰는 값 — 나레이션과 힌트 중 긴 쪽(힌트가 여운을 만든다)."""
        return round(max(self.duration_s, float(self.hint_duration_s or 0.0)), 3)

    @property
    def cached_sentences(self) -> int:
        return sum(1 for item in self.sentences if item.cached)

    @property
    def synthesized_sentences(self) -> int:
        return sum(1 for item in self.sentences if not item.cached)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_id": self.scene_id,
            "index": self.index,
            "text": self.text,
            "start_s": round(self.start_s, 3),
            "end_s": round(self.end_s, 3),
            "duration_s": round(self.duration_s, 3),
            "effective_duration_s": self.effective_duration_s,
            "hint_duration_s": round(float(self.hint_duration_s), 3) if self.hint_duration_s else None,
            "cached_sentences": self.cached_sentences,
            "synthesized_sentences": self.synthesized_sentences,
            "sentences": [item.to_dict() for item in self.sentences],
        }


@dataclass
class TTSSyncResult:
    """문장별 TTS 동기화 한 번의 결과(timeline).

    UI 3단계의 타임코드표와 4단계 컷 길이가 모두 이 객체에서 나온다.
    """

    lang: str
    scenes: list[SceneTiming] = field(default_factory=list)
    total_duration_s: float = 0.0
    profile: str = ""
    provider: str = ""
    inner_provider: str = ""
    voice: str = ""
    speed: float = 1.0
    cache_dir: Path | None = None
    warnings: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def sentences(self) -> list[SentenceTiming]:
        return [item for scene in self.scenes for item in scene.sentences]

    @property
    def cached_sentences(self) -> int:
        return sum(scene.cached_sentences for scene in self.scenes)

    @property
    def synthesized_sentences(self) -> int:
        return sum(scene.synthesized_sentences for scene in self.scenes)

    def to_dict(self) -> dict[str, Any]:
        sentences = self.sentences
        return {
            "lang": self.lang,
            "profile": self.profile,
            "provider": self.provider,
            "inner_provider": self.inner_provider,
            "voice": self.voice,
            "speed": round(float(self.speed), 3),
            "total_duration_s": round(float(self.total_duration_s), 3),
            "sentence_count": len(sentences),
            "cached_sentences": self.cached_sentences,
            "synthesized_sentences": self.synthesized_sentences,
            "cache_dir": str(self.cache_dir) if self.cache_dir else None,
            "scenes": [scene.to_dict() for scene in self.scenes],
            "sentences": [item.to_dict() for item in sentences],
            "warnings": list(self.warnings),
            "meta": self.meta,
        }


# ===========================================================================
# 사용 소재(중복 필터) 계약
# ===========================================================================
#: 소재 식별 키의 접두사. ``url:...`` / ``sha256:...`` / ``path:...``
ASSET_KEY_PREFIXES: tuple[str, ...] = ("url:", "sha256:", "path:")


def normalize_asset_url(value: Any) -> str:
    """소재 URL 비교용 정규화 — 소문자 scheme/host, fragment 제거, 끝 슬래시 제거."""
    text = str(value or "").strip().split("#", 1)[0]
    if not text:
        return ""
    match = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*)://([^/?#]*)(.*)$", text)
    if match:
        text = f"{match.group(1).lower()}://{match.group(2).lower()}{match.group(3)}"
    return text.rstrip("/")


def asset_key(*, url: Any = "", asset_hash: Any = "", path: Any = "") -> str:
    """소재를 식별하는 키. url > sha256 해시 > 경로 순으로 하나를 쓴다.

    사람이 읽고 손으로 비교할 수 있도록 해시 대신 원문을 담는다(파일 이름이 아니라
    ``used_assets.json`` 의 값이므로 길이 문제가 없다).
    """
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
    raise ScriptError("소재는 url / asset_hash / path 중 하나가 있어야 식별할 수 있습니다.")


@dataclass(frozen=True)
class AssetRef:
    """이미 쓴 소재 하나(중복 소재 필터의 단위).

    ``key`` 는 url/hash/path 에서 만든 식별자이며, 같은 키가 두 번 들어오면 한 번만 남긴다.
    ``used_at`` 은 서버가 기록 시각을 채운다(계약만 여기서 정의).
    """

    key: str = ""
    url: str = ""
    asset_hash: str = ""
    path: str = ""
    label: str = ""
    source: str = ""
    scene_id: str = ""
    used_at: str = ""

    def __post_init__(self) -> None:
        key = str(self.key or "").strip() or asset_key(url=self.url, asset_hash=self.asset_hash, path=self.path)
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "url", normalize_asset_url(self.url))
        object.__setattr__(self, "asset_hash", str(self.asset_hash or "").strip().lower())
        object.__setattr__(self, "path", str(self.path or "").strip().replace("\\", "/"))

    @classmethod
    def from_dict(cls, raw: Any) -> "AssetRef":
        if isinstance(raw, AssetRef):
            return raw
        if isinstance(raw, str):
            text = raw.strip()
            return cls(asset_hash=text) if text.lower().startswith("sha256:") else cls(url=text)
        if not isinstance(raw, Mapping):
            raise ScriptError(f"소재는 문자열 또는 객체여야 합니다: {raw!r}")
        data = dict(raw)
        return cls(
            key=str(data.get("key") or ""),
            url=data.get("url") or data.get("href") or "",
            asset_hash=data.get("asset_hash") or data.get("sha256") or data.get("hash") or "",
            path=data.get("path") or data.get("file") or "",
            label=str(data.get("label") or data.get("title") or ""),
            source=str(data.get("source") or ""),
            scene_id=str(data.get("scene_id") or ""),
            used_at=str(data.get("used_at") or ""),
        )

    def with_used_at(self, stamp: str) -> "AssetRef":
        return AssetRef(
            key=self.key,
            url=self.url,
            asset_hash=self.asset_hash,
            path=self.path,
            label=self.label,
            source=self.source,
            scene_id=self.scene_id,
            used_at=stamp or self.used_at,
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"key": self.key}
        if self.url:
            data["url"] = self.url
        if self.asset_hash:
            data["asset_hash"] = self.asset_hash
        if self.path:
            data["path"] = self.path
        if self.label:
            data["label"] = self.label
        if self.source:
            data["source"] = self.source
        if self.scene_id:
            data["scene_id"] = self.scene_id
        if self.used_at:
            data["used_at"] = self.used_at
        return data


# ===========================================================================
# 후킹 첫 문장 칩
# ===========================================================================
@dataclass(frozen=True)
class HookChip:
    """3단계 첫 문장 후보 하나(원클릭 교체 단위)."""

    index: int
    text: str
    tone: str = ""
    pattern: str = ""
    reason: str = ""
    source: str = "rule"  #: ``rule``(규칙 생성) | ``injected``(사람/에이전트가 직접 준 문장)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "text": self.text,
            "tone": self.tone,
            "pattern": self.pattern,
            "reason": self.reason,
            "source": self.source,
        }


@dataclass
class HookChipResult:
    """후킹 칩 3개 묶음. ``known_tone`` 이 False 면 기본 톤 템플릿으로 대신 만들었다는 뜻."""

    topic: str
    tone: str
    chips: list[HookChip] = field(default_factory=list)
    profile: str = ""
    known_tone: bool = True
    source: str = "rule"
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "tone": self.tone,
            "profile": self.profile,
            "known_tone": self.known_tone,
            "source": self.source,
            "chips": [chip.to_dict() for chip in self.chips],
            "warnings": list(self.warnings),
        }


def slugify(value: Any, fallback: str = "shorts") -> str:
    """제목/아이디어를 파일·폴더 이름에 쓸 수 있는 slug 로(한글은 유지).

    서버(``src.server.schema``)도 같은 규칙을 쓰도록 공개한다(규칙이 두 벌이면 어긋난다).
    """
    text = str(value).strip().lower()
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    text = re.sub(r"[\s_]+", "-", text).strip("-")
    return text or fallback
