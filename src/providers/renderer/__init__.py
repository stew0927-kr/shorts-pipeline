"""비주얼 렌더러 레지스트리.

``create_renderer("simple_card", profile.renderer.options)`` 처럼 이름으로 만든다.
새 렌더러(예: 유료 이미지 API -> 이미지 -> 켄번즈)는 여기 한 줄만 추가한다.
"""

from __future__ import annotations

from ...profile import RendererConfig
from .base import (
    DEFAULT_NEGATIVE_PROMPT,
    RendererError,
    RenderRequest,
    VideoClip,
    VideoPrompt,
    VideoProvider,
    VideoProviderError,
    VisualRenderer,
    build_video_prompt,
)
from .clip_kenburns_provider import ClipKenburnsRenderer
from .papercraft_adapter import PapercraftAdapter
from .simple_card_renderer import SimpleCardRenderer
from .video_provider_renderer import VideoProviderRenderer

RENDERERS: dict[str, type[VisualRenderer]] = {
    SimpleCardRenderer.name: SimpleCardRenderer,
    PapercraftAdapter.name: PapercraftAdapter,
    ClipKenburnsRenderer.name: ClipKenburnsRenderer,
    # "image_api": ImageApiRenderer,   # 유료 이미지 생성 엔진을 붙일 자리
}

#: 외부 **영상 생성 API** 공급자 레지스트리(장면 프롬프트 -> 클립).
#: 유료 키가 필요한 실제 어댑터는 여기에 이름으로 등록한다. 예:
#:     VIDEO_PROVIDERS["runway"] = RunwayProvider   # VideoProvider 상속
#: 등록한 뒤 ``create_video_renderer("runway", {"api_key": ...})`` 로 렌더러를 얻는다.
VIDEO_PROVIDERS: dict[str, type[VideoProvider]] = {}

ALIASES = {
    "card": SimpleCardRenderer.name,
    "simple": SimpleCardRenderer.name,
    "pillow": SimpleCardRenderer.name,
    "papercraft_adapter": PapercraftAdapter.name,
    "paper": PapercraftAdapter.name,
    "clip": ClipKenburnsRenderer.name,
    "kenburns": ClipKenburnsRenderer.name,
    "clip_kenburns_provider": ClipKenburnsRenderer.name,
}


def renderer_names() -> list[str]:
    return sorted(RENDERERS)


def video_provider_names() -> list[str]:
    return sorted(VIDEO_PROVIDERS)


def register_video_provider(provider: type[VideoProvider]) -> type[VideoProvider]:
    """영상 생성 공급자를 레지스트리에 등록한다(데코레이터/직접 호출 둘 다).

    이름이 비어 있거나 이미 다른 클래스가 쓰는 이름이면 ``RendererError``.
    """
    name = str(getattr(provider, "name", "") or "").strip().lower()
    if not name or name == "base":
        raise RendererError(f"영상 공급자 이름이 올바르지 않습니다: {name!r}")
    existing = VIDEO_PROVIDERS.get(name)
    if existing is not None and existing is not provider:
        raise RendererError(f"영상 공급자 이름이 이미 등록되어 있습니다: {name!r}")
    VIDEO_PROVIDERS[name] = provider
    return provider


def create_video_provider(name: str | None, options: dict | None = None) -> VideoProvider:
    key = (name or "").strip().lower()
    if key not in VIDEO_PROVIDERS:
        raise RendererError(
            f"알 수 없는 영상 공급자: {name!r} (등록: {', '.join(video_provider_names()) or '없음'})"
        )
    return VIDEO_PROVIDERS[key](dict(options or {}))


def create_video_renderer(name: str | None, options: dict | None = None) -> VideoProviderRenderer:
    """영상 생성 공급자를 ``VisualRenderer`` 로 감싼 렌더러를 만든다(파이프라인용).

    ``create_video_renderer("runway", {"api_key": "..."})`` -> ``VideoProviderRenderer``.
    공급자별 파라미터는 ``options['provider_options']`` 로 넘긴다.
    """
    options = dict(options or {})
    provider = create_video_provider(name, options)
    return VideoProviderRenderer(options, provider=provider)


def create_renderer(name: str | None, config: RendererConfig | None = None, options: dict | None = None) -> VisualRenderer:
    key = (name or (config.name if config else "simple_card") or "simple_card").strip().lower()
    key = ALIASES.get(key, key)
    if key not in RENDERERS:
        raise RendererError(f"알 수 없는 렌더러: {name!r} (사용 가능: {', '.join(renderer_names())})")
    merged = dict(config.options if config else {})
    if options:
        merged.update(options)
    return RENDERERS[key](merged)


__all__ = [
    "RENDERERS",
    "RendererError",
    "RenderRequest",
    "VisualRenderer",
    "SimpleCardRenderer",
    "PapercraftAdapter",
    "ClipKenburnsRenderer",
    "VIDEO_PROVIDERS",
    "VideoClip",
    "VideoPrompt",
    "VideoProvider",
    "VideoProviderError",
    "VideoProviderRenderer",
    "build_video_prompt",
    "create_renderer",
    "create_video_provider",
    "create_video_renderer",
    "register_video_provider",
    "renderer_names",
    "video_provider_names",
]
