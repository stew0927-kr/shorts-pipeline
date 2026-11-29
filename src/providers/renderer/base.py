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
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from ...media import MediaError, find_ffmpeg, has_ffmpeg, still_to_clip
from ...models import RenderRequest, SceneRender


class RendererError(RuntimeError):
    """렌더러 실행 실패(폰트 없음, papercraft 미설치, ffmpeg 실패 등)."""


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


__all__ = [
    "RenderRequest",
    "RendererError",
    "SceneRender",
    "VisualRenderer",
]
