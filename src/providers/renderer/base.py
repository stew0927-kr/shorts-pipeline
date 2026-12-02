"""비주얼 렌더러 인터페이스.

렌더러는 "장면 하나 + 길이"를 받아 PNG 스틸과(있으면) MP4 클립을 만든다.
합성기는 클립이 있으면 클립을, 없으면 스틸을 켄번즈로 늘려 쓴다. 그래서 새 렌더러는
``render_still`` 만 구현해도 파이프라인 전체가 돈다.

    RenderRequest --render_still--> still.png
                  --render_clip--> clip.mp4   (기본 구현: 스틸 -> 켄번즈)
                  --render------> SceneRender

계약 객체 ``RenderRequest`` / ``SceneRender`` 는 ``src.models`` 에 있다(모든 단계가
같은 규격을 보도록). 이 모듈에는 인터페이스와 폴백 가능한 기본 구현만 둔다.

    class MyImageApiRenderer(VisualRenderer):
        name = "image_api"
        def render_still(self, req: RenderRequest) -> Path: ...

외부 **영상 생성 API**(텍스트→영상)는 스틸을 거치지 않으므로 계약이 따로 있다.
장면 프롬프트(:class:`VideoPrompt`) 하나를 받아 클립 한 개(:class:`VideoClip`)를 돌려주는
:class:`VideoProvider` 를 구현하고 ``src/providers/renderer/__init__.py`` 의
``VIDEO_PROVIDERS`` 레지스트리에 등록하면, :class:`VideoProviderRenderer` 가 그 공급자를
파이프라인 렌더러(``VisualRenderer``)로 감싼다. 유료 API 키가 필요한 실제 어댑터는
인터페이스만 두고 붙이지 않는다(레포지토리 규칙: 키·결제 없이 동작해야 테스트가 돈다).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from math import gcd
from pathlib import Path
from typing import Any, Mapping

from ...media import MediaError, find_ffmpeg, has_ffmpeg, still_to_clip
from ...models import RenderRequest, SceneRender

#: 장면 프롬프트에 붙는 기본 부정 프롬프트(영상 생성 API 공통 권장값).
DEFAULT_NEGATIVE_PROMPT = "text, watermark, logo, distorted hands, low quality"

#: 영상 생성 API 가 흔히 받는 초 단위 최소/최대 길이. 어댑터가 자기 모델 한도로 다시 자른다.
MIN_VIDEO_SECONDS = 1.0
MAX_VIDEO_SECONDS = 60.0


class RendererError(RuntimeError):
    """렌더러 실행 실패(폰트 없음, papercraft 미설치, ffmpeg 실패 등)."""


class VideoProviderError(RendererError):
    """외부 영상 생성 공급자 호출 실패(키 없음, 한도 초과, 응답 형식 오류 등)."""


@dataclass(frozen=True)
class VideoPrompt:
    """장면 하나를 영상 생성 API 에 넘길 때의 입력(공급자와 무관한 규격).

    어댑터는 이 객체만 보고 자기 API 요청을 만든다(모델명·파라미터 이름은 어댑터가 안다).
    """

    scene_id: str
    prompt: str
    negative_prompt: str = DEFAULT_NEGATIVE_PROMPT
    duration_s: float = 5.0
    size: tuple[int, int] = (1080, 1920)
    fps: int = 30
    lang: str = "ko_KR"
    seed: int | None = None
    #: 어댑터별 추가 파라미터(모델명, 카메라 고정, 스타일 등). 공급자가 해석한다.
    options: Mapping[str, Any] = field(default_factory=dict)

    @property
    def aspect_ratio(self) -> str:
        """'9:16' 처럼 화면 비율을 문자열로. (1080, 1920) -> '9:16'."""
        width, height = self.size
        if not width or not height:
            return "9:16"
        divisor = gcd(int(width), int(height)) or 1
        return f"{int(width) // divisor}:{int(height) // divisor}"


@dataclass
class VideoClip:
    """영상 생성 공급자가 돌려주는 클립 한 개."""

    path: Path
    provider: str = ""
    model: str = ""
    duration_s: float = 0.0
    #: 비용·요청 id 등 공급자별 부가 정보. 파이프라인은 읽지 않고 ``SceneRender.meta`` 로만 넘긴다.
    meta: dict[str, Any] = field(default_factory=dict)


def build_video_prompt(
    req: RenderRequest,
    *,
    negative_prompt: str = DEFAULT_NEGATIVE_PROMPT,
    options: Mapping[str, Any] | None = None,
) -> VideoPrompt:
    """``RenderRequest`` 한 장면을 영상 생성 프롬프트로 바꾼다(공급자와 무관).

    장면의 ``visual`` 이 있으면 그것을, 없으면 ``heading`` -> ``narration`` 순으로 쓴다.
    ``mood`` 는 촬영 분위기 지시로 덧붙인다. 화면 크기·길이·언어는 필드로 따로 넘긴다.
    """
    scene = req.scene
    base = (
        scene.visual_for(req.lang, req.fallback_lang).strip()
        or scene.heading_for(req.lang, req.fallback_lang).strip()
        or scene.narration.resolve(req.lang, req.fallback_lang).strip()
    )
    if req.script_title:
        base = f"{base} (video: {req.script_title})"
    prompt = f"{base}. Mood: {scene.mood}" if scene.mood else base
    duration = min(max(float(req.duration_s), MIN_VIDEO_SECONDS), MAX_VIDEO_SECONDS)
    return VideoPrompt(
        scene_id=scene.id,
        prompt=prompt,
        negative_prompt=negative_prompt,
        duration_s=duration,
        size=(int(req.size[0]), int(req.size[1])),
        fps=int(req.fps),
        lang=req.lang,
        seed=scene.extras.get("video_seed") if isinstance(scene.extras.get("video_seed"), int) else None,
        options=dict(options or {}),
    )


class VisualRenderer(ABC):
    name: str = "base"

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        self.options = dict(options or {})

    # -- 선택 구현 ----------------------------------------------------------
    def available(self) -> tuple[bool, str]:
        return True, ""

    def prepare(self, requests: list[RenderRequest]) -> None:
        """여러 장면을 한 번에 준비할 때(공통 프로젝트 복사 등) 쓰는 훅."""
        return None

    # -- 필수 구현 ----------------------------------------------------------
    @abstractmethod
    def render_still(self, req: RenderRequest) -> Path:
        """장면 스틸 한 장을 만들어 경로를 돌려준다."""

    # -- 기본 구현 ----------------------------------------------------------
    def render_clip(self, still: Path, req: RenderRequest) -> Path:
        if not has_ffmpeg():
            raise RendererError("클립을 만들려면 ffmpeg 가 필요합니다(스틸만 쓰려면 make_clip=False).")
        out = req.out_path(".mp4")
        try:
            return still_to_clip(
                still,
                out,
                duration_s=req.duration_s,
                fps=req.fps,
                size=req.size,
                crf=int(req.options.get("crf", 20)),
                preset=str(req.options.get("preset", "medium")),
                zoom=float(req.options.get("still_zoom", 1.06)),
                fade_in_s=float(req.options.get("fade_in_s", 0.2)),
                fade_out_s=float(req.options.get("fade_out_s", 0.2)),
            )
        except MediaError as exc:  # pragma: no cover - ffmpeg 실패
            raise RendererError(str(exc)) from exc

    def render(self, req: RenderRequest) -> SceneRender:
        """기본 흐름: 스틸 -> (옵션) 클립 -> SceneRender.

        폴백(예: 스킬 미설치 시 다른 렌더러로 그리기)이 필요한 어댑터는 이 메서드를
        오버라이드하되, 결과에 ``requested_renderer`` 와 ``fallback_reason`` 을 채워
        파이프라인이 폴백 사실을 경고로 남길 수 있게 한다(파이프라인은 어댑터별 meta 키를
        읽지 않는다).
        """
        still = self.render_still(req)
        clip: Path | None = None
        if req.make_clip:
            clip = self.render_clip(still, req)
        return SceneRender(
            scene_id=req.scene.id,
            lang=req.lang,
            duration_s=req.duration_s,
            still_path=still,
            clip_path=clip,
            renderer=self.name,
            meta={
                "visual": req.scene.visual_for(req.lang, req.fallback_lang),
                "mood": req.scene.mood,
                "size": list(req.size),
                "ffmpeg": find_ffmpeg(),
            },
        )


class VideoProvider(ABC):
    """텍스트→영상 생성 API 어댑터 계약(장면 프롬프트 한 개 -> 클립 한 개).

    구현체는 ``generate_clip`` 하나만 채우면 된다. 실제 유료 API(Runway·Pika·Veo 등)는
    키·결제가 필요하므로 이 저장소에는 어댑터를 넣지 않고, 테스트는 가짜 공급자로 계약만
    검증한다(``tests/test_video_provider.py``).
    """

    name: str = "base"
    #: 유료 키가 필요한 공급자인지. ``available()`` 기본 구현이 이 값을 참고한다.
    requires_api_key: bool = True

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        self.options = dict(options or {})

    @property
    def api_key(self) -> str:
        """``options['api_key']`` 또는 어댑터가 정한 환경변수 값. 기본은 옵션만 본다."""
        return str(self.options.get("api_key") or "")

    def available(self) -> tuple[bool, str]:
        if self.requires_api_key and not self.api_key:
            return False, f"{self.name} 공급자는 API 키가 필요합니다(options['api_key'] 또는 환경변수)."
        return True, ""

    @abstractmethod
    def generate_clip(self, prompt: VideoPrompt, out_path: Path) -> VideoClip:
        """프롬프트 하나로 클립을 만들어 ``out_path`` 에 저장하고 :class:`VideoClip` 을 돌려준다.

        실패는 :class:`VideoProviderError` 로 올린다(파이프라인이 잡 경고/막힘 사유로 쓴다).
        """


__all__ = [
    "DEFAULT_NEGATIVE_PROMPT",
    "MAX_VIDEO_SECONDS",
    "MIN_VIDEO_SECONDS",
    "RenderRequest",
    "RendererError",
    "SceneRender",
    "VideoClip",
    "VideoPrompt",
    "VideoProvider",
    "VideoProviderError",
    "VisualRenderer",
    "build_video_prompt",
]
