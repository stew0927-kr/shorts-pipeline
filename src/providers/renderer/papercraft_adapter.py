"""``xikhar/papercraft`` (MIT) 연동 어댑터.

papercraft 는 three.js 로 "사진 찍은 종이 모형" 같은 3D 디오라마를 만들고, ``scripts/capture.py``
로 9:16 클립/스틸을 뽑는 에이전트 스킬이다. 이 어댑터는 그 사이의 배관만 담당한다.

    1. papercraft 프로젝트 폴더(템플릿 또는 직접 만든 세계)를 작업 폴더로 복사
    2. 장면 계약 파일 ``shorts_scene.json`` 을 써 넣는다
       (프롬프트, 팔레트, 나레이션, 언어, 길이, 프레임 크기 -> 페이지의 scene.js 가 읽는 값)
    3. ``capture.py`` 를 ``--size reel`` + ``timeline=<길이>,<fps>`` 로 실행
    4. 결과 ``frames/<name>.mp4`` / ``frames/<name>.png`` 를 수거

papercraft 프로젝트 자체(세계, 소품, 조명, 카메라)는 이 파이프라인이 만들지 않는다. 그건
papercraft 스킬(SKILL.md, references/*)로 한 번 만들어 두고, 여기서는 장면별 프롬프트/팔레트만
바꿔 끼운다. 아직 프로젝트가 없으면 ``fallback: simple_card`` 로 기본 렌더러에 위임한다.

실행/실패/폴백 계약
    * ``PAPERCRAFT_HOME``(또는 ``renderer.options.papercraft_home``) 이 없거나 그 안에
      ``scripts/capture.py`` 가 없으면: ``available()`` 이 ``(False, 사유)`` 를 돌려주고,
      ``fallback`` 렌더러가 있으면 그것으로 그린 뒤 ``SceneRender.requested_renderer`` 와
      ``fallback_reason`` 을 채운다(파이프라인이 경고로 남긴다). ``fallback: none`` 이면
      ``RendererError`` 로 실패한다(조용히 다른 그림을 만들지 않는다).
    * capture 가 0이 아닌 코드로 끝나거나 산출물이 없으면 같은 폴백 계약을 타되
      ``meta.papercraft_error`` 에 capture 의 마지막 출력을 남긴다.
    * capture 는 성공했지만 클립만 있으면 그 프레임에서 스틸을 뽑는다(``_extract_still``).
    * 상태를 사람이 먼저 보고 싶으면 :meth:`contract` 를 부른다(설치/프로젝트/폴백/움직임 요약).

움직임 파라미터(카메라 패닝·레이어 흔들림)
    capture 쪽 page 가 읽도록 ``shorts_scene.json`` 에 ``motion`` 을 함께 쓴다::

        renderer:
          options:
            motion:
              camera: {pan: left, orbit_deg: 6, push_in: 0.08}
              layers: {wobble: 0.35, sway: 0.15, parallax: 1.0}
              particles: true
    이 파이프라인은 값을 해석하지 않고 그대로 전달한다(papercraft 의 세계·카메라가 주인).
    값을 주지 않으면 프로필 기본 움직임(``DEFAULT_MOTION``)이 들어간다.

출처: https://github.com/xikhar/papercraft (MIT License, Copyright (c) 2025 the papercraft authors)
이 저장소는 papercraft 코드를 포함/재배포하지 않고, 설치된 사본을 실행만 한다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

from ...media import MediaError
from ...models import RenderRequest, SceneRender
from .base import RendererError, VisualRenderer
from .simple_card_renderer import SimpleCardRenderer

MANIFEST_NAME = "shorts_scene.json"

#: 움직임 옵션을 주지 않았을 때 papercraft page 에 넘기는 기본값(카메라·종이 레이어).
DEFAULT_MOTION: dict[str, Any] = {
    "camera": {"pan": "right", "orbit_deg": 6.0, "push_in": 0.08},
    "layers": {"wobble": 0.35, "sway": 0.15, "parallax": 1.0},
    "particles": True,
}


def _merge_motion(base: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    """움직임 옵션을 한 겹만 겹친다(카메라/레이어 하위 키 단위)."""
    merged: dict[str, Any] = {key: (dict(value) if isinstance(value, Mapping) else value) for key, value in base.items()}
    for key, value in patch.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = {**merged[key], **dict(value)}
        else:
            merged[key] = value
    return merged


class PapercraftAdapter(VisualRenderer):
    name = "papercraft"

    def __init__(self, options: dict | None = None) -> None:
        super().__init__(options)
        self.home = self.options.get("papercraft_home") or os.environ.get("PAPERCRAFT_HOME")
        self.capture_script = self.options.get("capture_script")
        self.project_template = self.options.get("project") or self.options.get("template")
        self.page = str(self.options.get("page", "index.html"))
        self.size_arg = str(self.options.get("size", "reel"))
        self.shot_timeline = str(self.options.get("shot_timeline", "scene:timeline={duration},{fps}"))
        self.shot_still = str(self.options.get("shot_still", "still:time={still_time}"))
        self.extra_args: list[str] = list(self.options.get("extra_args") or [])
        self.fallback_name = str(self.options.get("fallback", "simple_card") or "")
        self.keep_project = bool(self.options.get("keep_project", False))
        # capture 는 Playwright/Chromium 을 돌린다. 멈추면 잡 스레드가 영원히 기다리지 않도록
        # timeout 을 둔다(프로필 renderer.options.capture_timeout_s > SHORTS_PAPERCRAFT_TIMEOUT > 900).
        self.timeout_s = float(
            self.options.get("capture_timeout_s") or os.environ.get("SHORTS_PAPERCRAFT_TIMEOUT") or 900
        )
        raw_motion = self.options.get("motion")
        self.motion = _merge_motion(DEFAULT_MOTION, dict(raw_motion) if isinstance(raw_motion, Mapping) else {})
        self._cache: dict[tuple[str, str], dict[str, Path]] = {}

    # ---------------------------------------------------------------- 상태 요약
    def contract(self) -> dict[str, Any]:
        """지금 이 어댑터로 렌더할 수 있는지/무엇으로 폴백하는지를 한 번에 보여 준다."""
        ok, reason = self.available()
        capture = self._find_capture()
        project = self._project_source()
        return {
            "renderer": self.name,
            "available": ok,
            "reason": reason,
            "papercraft_home": str(self.home) if self.home else None,
            "capture_script": str(capture) if capture else None,
            "project": str(project) if project else None,
            "fallback": self.fallback_name or None,
            "motion": json.loads(json.dumps(self.motion)),
            "size": self.size_arg,
            "timeout_s": self.timeout_s,
        }

    def motion_payload(self, req: RenderRequest | None = None) -> dict[str, Any]:
        """장면별 움직임 값(장면 순서에 따라 패닝 방향을 돌려 같은 움직임 반복을 피한다)."""
        motion = json.loads(json.dumps(self.motion))
        if req is None:
            return motion
        camera = motion.setdefault("camera", {})
        if str(camera.get("pan", "right")).lower() in {"auto", "cycle"}:
            camera["pan"] = ("right", "left", "up", "down")[max(0, int(req.index)) % 4]
        return motion

    # ---------------------------------------------------------------- 설치 확인
    def _find_capture(self) -> Path | None:
        candidates: list[Path] = []
        if self.capture_script:
            candidates.append(Path(os.path.expanduser(str(self.capture_script))))
        if self.home:
            home = Path(os.path.expanduser(str(self.home)))
            candidates += [
                home / "scripts" / "capture.py",
                home / "skills" / "papercraft" / "scripts" / "capture.py",
            ]
        # 이 저장소 안에 벤더링한 경우(선택)
        candidates.append(Path(__file__).resolve().parents[3] / "vendor" / "papercraft" / "scripts" / "capture.py")
        for path in candidates:
            if path.is_file():
                return path
        return None

    def available(self) -> tuple[bool, str]:
        capture = self._find_capture()
        if capture is None:
            return False, (
                "papercraft capture.py 를 찾지 못했습니다. PAPERCRAFT_HOME(또는 renderer.options.papercraft_home)에 "
                "`npx skills add xikhar/papercraft` 로 받은 스킬 폴더를 지정하세요."
            )
        if not self._project_source():
            return False, (
                "papercraft 프로젝트 폴더가 없습니다. renderer.options.project 에 papercraft 로 만든 프로젝트 경로를 "
                "지정하거나 fallback: simple_card 로 두세요."
            )
        return True, str(capture)

    # ---------------------------------------------------------------- 프로젝트
    def _project_source(self) -> Path | None:
        if not self.project_template:
            return None
        path = Path(os.path.expanduser(str(self.project_template)))
        if not path.is_absolute():
            root = self.options.get("project_root")
            if root:
                candidate = Path(os.path.expanduser(str(root))) / path
                if candidate.exists():
                    return candidate
            for base in (Path.cwd(), Path(__file__).resolve().parents[3]):
                candidate = base / path
                if candidate.exists():
                    return candidate
        return path if path.exists() else None

    def _work_project(self, req: RenderRequest) -> Path:
        """장면별 작업 폴더를 만들고 장면 계약 파일을 써 넣는다."""
        source = self._project_source()
        if source is None:
            raise RendererError("papercraft 프로젝트 폴더를 찾지 못했습니다.")
        target = req.out_dir / f"papercraft_{req.slug}_{req.lang}"
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, ignore=shutil.ignore_patterns("frames", "node_modules", ".git"))
        else:
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target / "index.html")
        self.write_scene_manifest(target, req)
        return target

    def write_scene_manifest(self, project_dir: Path, req: RenderRequest) -> Path:
        """page 가 읽는 장면 계약 파일. papercraft 쪽 scene.js 는 이 JSON 만 보면 된다."""
        manifest: dict[str, Any] = {
            "schema": "shorts-pipeline/scene@1",
            "scene_id": req.scene.id,
            "index": req.index,
            "total": req.total,
            "lang": req.lang,
            "heading": req.scene.heading_for(req.lang, req.fallback_lang),
            "narration": req.scene.narration.resolve(req.lang, req.fallback_lang),
            "subtitle_text": req.subtitle_text,
            "prompt": req.scene.visual_for(req.lang, req.fallback_lang),
            "mood": req.scene.mood,
            "notes": req.scene.notes,
            "duration_s": round(req.duration_s, 3),
            "fps": req.fps,
            "width": req.width,
            "height": req.height,
            "palette": dict(req.palette),
            "script_title": req.script_title,
            "asset": req.scene.asset_for(req.lang, req.fallback_lang) or None,
            "motion": self.motion_payload(req),
            "layout": {
                "subtitle_y": round(float(req.subtitle_y), 3),
                "blur_original_subtitles": bool(req.blur_original_subtitles),
            },
        }
        path = project_dir / MANIFEST_NAME
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (project_dir / "narration.txt").write_text(manifest["narration"] + "\n", encoding="utf-8")
        return path

    # ---------------------------------------------------------------- 렌더
    def render(self, req: RenderRequest) -> SceneRender:
        """papercraft capture 로 장면을 만들고, 실패하면 ``fallback`` 렌더러로 대신 그린다.

        폴백 사실은 ``SceneRender.requested_renderer`` / ``fallback_reason`` 에 남긴다.
        ``meta`` 의 ``fallback`` / ``papercraft_error`` 키는 기존 외부 소비자를 위해 유지한다.
        """
        ok, reason = self.available()
        if not ok:
            fallback = self._fallback_or_none()
            if fallback is not None:
                return self._as_fallback(fallback, req, reason, unavailable=True)
            raise RendererError(reason)
        try:
            outputs = self._capture(req)
        except (RendererError, MediaError) as exc:
            fallback = self._fallback_or_none()
            if fallback is not None:
                return self._as_fallback(fallback, req, str(exc), unavailable=False)
            raise
        clip = outputs.get("scene")
        still = outputs.get("still")
        if still is None and clip is not None:
            still = self._extract_still(clip, req)
        if not req.make_clip:
            clip = None
        return SceneRender(
            scene_id=req.scene.id,
            lang=req.lang,
            duration_s=req.duration_s,
            still_path=still,
            clip_path=clip,
            renderer=self.name,
            meta={"manifest": str(outputs.get("project", ""))},
        )

    def render_still(self, req: RenderRequest) -> Path:
        render = self.render(replace(req, make_clip=False))
        if not render.still_path:
            raise RendererError("papercraft 가 스틸을 만들지 못했습니다.")
        return render.still_path

    def render_clip(self, still: Path, req: RenderRequest) -> Path:
        render = self.render(req)
        if not render.clip_path:
            raise RendererError("papercraft 가 클립을 만들지 못했습니다.")
        return render.clip_path

    def _as_fallback(
        self,
        fallback: VisualRenderer,
        req: RenderRequest,
        reason: str,
        *,
        unavailable: bool,
    ) -> SceneRender:
        """대신 쓸 렌더러로 그리고, 폴백 사실을 계약 필드에 남긴다."""
        result = fallback.render(req)
        result.requested_renderer = self.name
        result.fallback_reason = reason
        result.meta = {
            **result.meta,
            "fallback": fallback.name,
            "fallback_reason": reason,
            "papercraft_unavailable" if unavailable else "papercraft_error": reason,
        }
        return result

    def _fallback_or_none(self) -> VisualRenderer | None:
        if self.fallback_name and self.fallback_name not in {"none", "off"}:
            return self._fallback()
        return None

    def _fallback(self) -> VisualRenderer:
        if self.fallback_name in {"simple_card", "card", "simple"}:
            return SimpleCardRenderer(dict(self.options.get("fallback_options") or {}))
        raise RendererError(f"알 수 없는 fallback 렌더러: {self.fallback_name}")

    def _capture(self, req: RenderRequest) -> dict[str, Path]:
        key = (req.scene.id, req.lang, req.make_clip)
        if key in self._cache:
            return self._cache[key]
        capture = self._find_capture()
        if capture is None:
            raise RendererError("capture.py 를 찾지 못했습니다.")
        project = self._work_project(req)
        shots = [self.shot_still.format(still_time=min(1.0, max(0.2, req.duration_s * 0.35)))]
        if req.make_clip:
            shots.append(self.shot_timeline.format(duration=f"{req.duration_s:.2f}", fps=req.fps, still_time=1.0))
        cmd = [
            sys.executable,
            str(capture),
            str(project),
            *shots,
            "--page",
            self.page,
            "--size",
            self.size_arg,
            "--out",
            "frames",
            *[str(arg) for arg in self.extra_args],
        ]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(project),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=self.timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            raise RendererError(
                f"papercraft capture 시간 초과({self.timeout_s:g}s) — Playwright/Chromium 이 멈췄을 수 있습니다. "
                f"renderer.options.capture_timeout_s 로 늘리거나 fallback 렌더러를 쓰세요."
            ) from exc
        if proc.returncode != 0:
            tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-14:])
            raise RendererError(f"papercraft capture 실패 (exit {proc.returncode}):\n{tail}")

        frames = project / "frames"
        outputs: dict[str, Path] = {"project": project}
        for name in ("scene", "still"):
            for suffix in (".mp4", ".png"):
                candidate = frames / f"{name}{suffix}"
                if candidate.exists():
                    outputs[name] = candidate
        if "scene" not in outputs and "still" not in outputs:
            raise RendererError(
                f"papercraft 가 아무 산출물도 만들지 않았습니다: {frames} (stdout 마지막 줄: "
                f"{(proc.stdout or '').strip().splitlines()[-1:] or ['(없음)']})"
            )
        if not self.keep_project:
            for old in frames.glob("*.png"):
                if old.stem.startswith(("f_", "scene_verify")):
                    old.unlink(missing_ok=True)
        self._cache[key] = outputs
        return outputs

    @staticmethod
    def _extract_still(clip: Path, req: RenderRequest) -> Path | None:
        from ...media import run_ffmpeg

        out = req.out_path(".png")
        try:
            run_ffmpeg(["-ss", "0.3", "-i", str(clip), "-frames:v", "1", str(out)])
        except MediaError:
            return None
        return out if out.exists() else None
