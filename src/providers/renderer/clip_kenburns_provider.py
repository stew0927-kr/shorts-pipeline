"""``clip_kenburns`` 비주얼 렌더러 — 외부 API 키 없이 "계속 움직이는 컷"을 만든다.

왜 필요한가
    정지 이미지 한 장을 그대로 이어 붙이면 화면이 멈춘 것처럼 보인다. 이 렌더러는
    이미 있는 소재(모아 둔 상품 사진/영상 클립)만으로 FFmpeg 안에서 움직임을 만든다.
    외부 영상 생성 API 키도, 네트워크도 쓰지 않는다(``video_api`` 계열과 정반대).

두 갈래
    * 정지 이미지(.png/.jpg/...) -> :func:`src.media.image_to_motion_clip`
      ``zoompan`` 으로 줌인/줌아웃/좌우·상하 패닝/대각선(zoom_pan). 9:16 1080×1920, 30fps.
    * 이미 찍힌 클립(.mp4/...) -> :func:`src.media.video_to_motion_clip`
      요청 길이로 자르고 9:16 으로 스케일·크롭(짧으면 반복). ``video_zoom`` 을 주면
      천천히 밀어 넣는 줌도 얹는다.

소재 찾는 순서
    1. 씬의 ``asset`` (대본/서버의 소재 지정)
    2. 씬 확장 필드 ``asset_path`` / ``source`` / ``clip``
    3. 옵션 ``assets`` (``{scene_id: 경로}``) 또는 옵션 ``source``
    상대 경로는 옵션 ``assets_dir`` -> 장면 출력 폴더 -> 현재 작업 폴더 순으로 찾는다.
    소재가 없으면 기본 카드 렌더러로 스틸을 만들어 그 위에 같은 움직임을 입힌다
    (컷이 비거나 렌더 잡이 실패하지 않게). ``meta["source_kind"]`` 가 그 사실을 남긴다.

프로필에서 고르는 법::

    renderer:
      name: clip_kenburns
      options:
        motion: auto          # auto | zoom_in | zoom_out | pan_left | pan_right | pan_up | pan_down | zoom_pan
        zoom: 1.14            # 정지 이미지 확대 폭
        video_zoom: 1.0       # 클립에도 줌을 얹고 싶을 때 1.02~1.10
        crf: 22
        preset: fast
        assets_dir: assets    # 소재 폴더(선택)

계약
    ``VisualRenderer.render`` 을 오버라이드하지만 폴백 계약(``requested_renderer`` /
    ``fallback_reason``)은 건드리지 않는다. 소재가 없어 카드로 대신 그린 것은 "다른 엔진으로
    폴백"이 아니라 같은 엔진의 소재 대체이므로 ``meta`` 에만 남긴다.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ...media import (
    MediaError,
    find_ffmpeg,
    has_ffmpeg,
    image_to_motion_clip,
    is_image,
    resolve_motion,
    run_ffmpeg,
    video_to_motion_clip,
)
from ...models import RenderRequest, SceneRender
from .base import RendererError, VisualRenderer
from .simple_card_renderer import SimpleCardRenderer


class ClipKenburnsRenderer(VisualRenderer):
    """이미 찍힌 소재 + FFmpeg 줌·패닝으로 움직이는 9:16 컷을 만드는 렌더러."""

    name = "clip_kenburns"

    def __init__(self, options: dict | None = None) -> None:
        super().__init__(options)
        self.motion = str(self.options.get("motion", "auto") or "auto")
        self.zoom = float(self.options.get("zoom", 1.14) or 1.14)
        self.video_zoom = float(self.options.get("video_zoom", 1.0) or 1.0)
        self.crf = int(self.options.get("crf", 20))
        self.preset = str(self.options.get("preset", "medium"))
        self.supersample = int(self.options.get("supersample", 2))
        self.assets_dir = self.options.get("assets_dir")
        self.fallback_name = str(self.options.get("fallback", "simple_card") or "")
        self.fallback_options = dict(self.options.get("fallback_options") or {})
        self._sources: dict[tuple[str, str], Path | None] = {}
        self._notes: dict[tuple[str, str], str] = {}

    # ---------------------------------------------------------------- 설치 확인
    def available(self) -> tuple[bool, str]:
        if not has_ffmpeg():
            return False, "clip_kenburns 는 ffmpeg 로 움직임을 만듭니다. ffmpeg 를 설치하거나 imageio-ffmpeg 를 쓰세요."
        return True, ""

    # ---------------------------------------------------------------- 소재 찾기
    def source_for(self, req: RenderRequest) -> Path | None:
        """이 장면에 쓸 소재 파일(이미지/클립). 없으면 ``None``."""
        key = (req.scene.id, req.lang)
        if key in self._sources:
            return self._sources[key]
        candidates: list[str] = []
        asset = req.scene.asset_for(req.lang, req.fallback_lang)
        if asset:
            candidates.append(str(asset))
        for field in ("asset_path", "source", "clip"):
            value = req.scene.extras.get(field)
            if value:
                candidates.append(str(value))
        mapping = self.options.get("assets")
        if isinstance(mapping, dict) and mapping.get(req.scene.id):
            candidates.append(str(mapping[req.scene.id]))
        if not candidates and self.options.get("source"):
            candidates.append(str(self.options["source"]))

        resolved: Path | None = None
        note = "씬에 소재(asset)가 없습니다."
        for raw in candidates:
            if raw.startswith(("http://", "https://")):
                note = f"원격 소재는 내려받지 않습니다(오프라인 렌더): {raw}"
                continue
            path = Path(os.path.expanduser(raw))
            for base in self._search_roots(req):
                candidate = path if path.is_absolute() else base / path
                if candidate.is_file():
                    resolved = candidate
                    note = ""
                    break
            if resolved is not None:
                break
            note = f"소재 파일을 찾지 못했습니다: {raw}"
        self._sources[key] = resolved
        self._notes[key] = note
        return resolved

    def _search_roots(self, req: RenderRequest) -> list[Path]:
        roots: list[Path] = []
        if self.assets_dir:
            roots.append(Path(os.path.expanduser(str(self.assets_dir))))
        roots += [Path(req.out_dir), Path.cwd(), Path(__file__).resolve().parents[3]]
        return roots

    # ---------------------------------------------------------------- 렌더
    def render(self, req: RenderRequest) -> SceneRender:
        ok, reason = self.available()
        if not ok:
            fallback = self._fallback_or_none()
            if fallback is not None:
                return self._as_fallback(fallback, req, reason, unavailable=True)
            raise RendererError(reason)

        source = self.source_for(req)
        still = self._still_for(req, source)
        motion = resolve_motion(self.motion, req.index)
        clip: Path | None = None
        source_kind = "card"
        if source is not None:
            source_kind = "image" if is_image(source) else "video"
        if req.make_clip:
            clip = self._motion_clip(req, source=source, still=still, motion=motion, source_kind=source_kind)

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
                "source": str(source) if source else None,
                "source_kind": source_kind if req.make_clip else "still",
                "motion": motion,
                "zoom": round(self.zoom if source_kind != "video" else max(1.0, self.video_zoom), 3),
                "subtitle_y": round(float(req.subtitle_y), 3),
                "blur_original_subtitles": bool(req.blur_original_subtitles),
                "note": self._notes.get((req.scene.id, req.lang), ""),
            },
        )

    def render_still(self, req: RenderRequest) -> Path:
        """스틸만 필요할 때(4단계 썸네일·검사용). 소재가 이미지면 그 파일을 그대로 쓴다."""
        return self._still_for(req, self.source_for(req))

    def render_clip(self, still: Path, req: RenderRequest) -> Path:
        source = self.source_for(req)
        source_kind = "image" if source is None or is_image(source) else "video"
        return self._motion_clip(req, source=source, still=still, motion=resolve_motion(self.motion, req.index), source_kind=source_kind)

    # ---------------------------------------------------------------- 내부
    def _still_for(self, req: RenderRequest, source: Path | None) -> Path:
        """장면 대표 스틸(이미지 소재 그대로 / 클립의 한 프레임 / 카드 그림)."""
        if source is not None and is_image(source):
            return source
        if source is not None:
            out = req.out_path(".png")
            try:
                run_ffmpeg(
                    [
                        "-ss",
                        f"{min(0.5, max(0.05, req.duration_s * 0.2)):.3f}",
                        "-i",
                        str(source),
                        "-frames:v",
                        "1",
                        str(out),
                    ]
                )
                if out.exists() and out.stat().st_size > 0:
                    return out
            except MediaError:
                pass
        fallback = self._fallback_or_none() or SimpleCardRenderer(self.fallback_options)
        return fallback.render_still(req)

    def _motion_clip(
        self,
        req: RenderRequest,
        *,
        source: Path | None,
        still: Path,
        motion: str,
        source_kind: str,
    ) -> Path:
        out = req.out_path(".mp4")
        common: dict[str, Any] = {
            "duration_s": req.duration_s,
            "size": req.size,
            "fps": req.fps,
            "crf": self.crf,
            "preset": self.preset,
        }
        try:
            if source_kind == "video" and source is not None:
                return video_to_motion_clip(
                    source,
                    out,
                    zoom=max(1.0, self.video_zoom),
                    supersample=self.supersample,
                    **common,
                )
            return image_to_motion_clip(
                still,
                out,
                motion=motion,
                index=req.index,
                zoom=max(1.0, self.zoom),
                supersample=self.supersample,
                **common,
            )
        except MediaError as exc:  # pragma: no cover - ffmpeg 실행 실패
            raise RendererError(f"clip_kenburns 클립 생성 실패: {exc}") from exc

    def _as_fallback(self, fallback: VisualRenderer, req: RenderRequest, reason: str, *, unavailable: bool) -> SceneRender:
        result = fallback.render(req)
        result.requested_renderer = self.name
        result.fallback_reason = reason
        result.meta = {**result.meta, "fallback": fallback.name, "fallback_reason": reason}
        if unavailable:
            result.meta["clip_kenburns_unavailable"] = reason
        return result

    def _fallback_or_none(self) -> VisualRenderer | None:
        if not self.fallback_name or self.fallback_name in {"none", "off"}:
            return None
        if self.fallback_name in {"simple_card", "card", "simple"}:
            return SimpleCardRenderer(dict(self.fallback_options))
        if self.fallback_name == self.name:
            return None
        raise RendererError(f"알 수 없는 fallback 렌더러: {self.fallback_name}")


__all__ = ["ClipKenburnsRenderer"]
