"""``VideoProvider`` (텍스트→영상 API) 를 파이프라인 렌더러로 감싸는 어댑터.

파이프라인은 ``VisualRenderer`` 만 안다. 그래서 영상 생성 API 를 붙이려면 두 가지가 필요하다.

    VideoProvider.generate_clip(VideoPrompt, out_path) -> VideoClip
            └─ VideoProviderRenderer(VisualRenderer)
                   render(RenderRequest) -> SceneRender(still_path, clip_path)

이 모듈은 공급자 선택·감싸기만 하고, 실제 API 호출은 공급자 구현체가 한다.
공급자는 ``src/providers/renderer/__init__.py`` 의 ``VIDEO_PROVIDERS`` 에 이름으로 등록하고
``create_video_renderer("runway", {...})`` 로 만든다(파이프라인 코드는 고치지 않는다).

클립만 돌려주는 공급자를 위해 첫 프레임을 스틸로 뽑아 둔다(스튜디오 프리뷰·합성기 폴백용).
ffmpeg 가 없거나 프레임 추출이 실패해도 클립 렌더 자체는 성공으로 둔다(스틸은 None).
"""

from __future__ import annotations

from pathlib import Path

from ...media import MediaError, clip_to_still
from ...models import RenderRequest, SceneRender
from .base import (
    DEFAULT_NEGATIVE_PROMPT,
    RendererError,
    VideoClip,
    VideoProvider,
    VideoProviderError,
    VisualRenderer,
    build_video_prompt,
)


class VideoProviderRenderer(VisualRenderer):
    """영상 생성 공급자 하나를 ``VisualRenderer`` 로 감싼다.

    ``create_video_renderer(provider_name, options)`` 로 만드는 것이 기본 경로다.
    """

    name = "video_api"

    def __init__(self, options: dict | None = None, *, provider: VideoProvider | None = None) -> None:
        super().__init__(options)
        if provider is None:
            raise RendererError("VideoProviderRenderer 는 공급자 인스턴스가 필요합니다(create_video_renderer 사용).")
        self.provider = provider

    # -- 상태 ---------------------------------------------------------------
    @property
    def provider_name(self) -> str:
        return getattr(self.provider, "name", "base")

    def available(self) -> tuple[bool, str]:
        return self.provider.available()

    # -- 렌더 ---------------------------------------------------------------
    def render_still(self, req: RenderRequest) -> Path:
        """이 렌더러는 클립 전용이다. 스틸만 필요한 경로(썸네일·드라이런)는 지원하지 않는다."""
        raise RendererError(
            f"{self.name}:{self.provider_name} 렌더러는 영상 생성 전용입니다. "
            "스틸이 필요하면 render() 를 쓰세요(첫 프레임을 뽑아 still_path 로 돌려줍니다)."
        )

    def render(self, req: RenderRequest) -> SceneRender:
        ok, reason = self.provider.available()
        if not ok:
            raise VideoProviderError(reason or f"{self.provider_name} 공급자를 쓸 수 없습니다.")

        prompt = build_video_prompt(
            req,
            negative_prompt=str(self.options.get("negative_prompt") or DEFAULT_NEGATIVE_PROMPT),
            options=self.options.get("provider_options") or {},
        )
        clip_path = req.out_path(".mp4")
        try:
            clip = self.provider.generate_clip(prompt, clip_path)
        except VideoProviderError:
            raise
        except Exception as exc:  # 어댑터가 제각각인 예외를 계약 오류로 통일
            raise VideoProviderError(f"{self.provider_name} 클립 생성 실패: {exc}") from exc
        if not isinstance(clip, VideoClip):
            raise VideoProviderError(f"{self.provider_name} 가 VideoClip 이 아닌 값을 돌려줬습니다: {type(clip).__name__}")
        path = Path(clip.path)
        if not path.exists():
            raise VideoProviderError(f"{self.provider_name} 가 만든 클립이 없습니다: {path}")

        still: Path | None
        try:
            still = clip_to_still(path, req.out_path(".png"))
        except MediaError:
            still = None  # 프레임 추출 실패는 클립 렌더를 막지 않는다(합성기는 클립을 쓴다)

        return SceneRender(
            scene_id=req.scene.id,
            lang=req.lang,
            duration_s=req.duration_s,
            still_path=still,
            clip_path=path,
            renderer=f"{self.name}:{self.provider_name}",
            meta={
                "video_provider": self.provider_name,
                "video_model": clip.model,
                "video_prompt": prompt.prompt,
                "video_duration_s": clip.duration_s,
                "video_clip": dict(clip.meta),
                "visual": req.scene.visual_for(req.lang, req.fallback_lang),
                "mood": req.scene.mood,
                "size": list(req.size),
            },
        )


__all__ = ["VideoProviderRenderer"]
