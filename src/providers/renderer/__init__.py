"""비주얼 렌더러 레지스트리.

``create_renderer("simple_card", profile.renderer.options)`` 처럼 이름으로 만든다.
새 렌더러(예: 유료 이미지 API -> 이미지 -> 켄번즈)는 여기 한 줄만 추가한다.
"""

from __future__ import annotations

from ...profile import RendererConfig
from .base import RendererError, RenderRequest, VisualRenderer
from .clip_kenburns_provider import ClipKenburnsRenderer
from .papercraft_adapter import PapercraftAdapter
from .simple_card_renderer import SimpleCardRenderer

RENDERERS: dict[str, type[VisualRenderer]] = {
    SimpleCardRenderer.name: SimpleCardRenderer,
    PapercraftAdapter.name: PapercraftAdapter,
    ClipKenburnsRenderer.name: ClipKenburnsRenderer,
    # "image_api": ImageApiRenderer,   # 유료 이미지 생성 엔진을 붙일 자리
}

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
    "create_renderer",
    "renderer_names",
]
