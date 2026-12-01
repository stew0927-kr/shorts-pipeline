"""Phase 3 오프라인 검증: 자막 위치/원어 자막 블러 실렌더 · clip_kenburns 모션 · MCP 도구.

키 없이 도는 경로만 검사한다(외부 영상 API 없음). ffmpeg/Pillow 가 없으면 실제 영상
부분은 skip 하고, 순수 함수(좌표 변환·필터 문자열·계약 우선순위)는 항상 검사한다.

    python -m pytest tests/test_phase3_offline_render.py -q
"""

from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.composer.ffmpeg_composer import FFmpegComposer, band_region_filter, boxblur_region_graph
from src.media import has_ffmpeg, image_to_motion_clip, probe_media
from src.models import (
    BlurBox,
    RenderRequest,
    StoryScript,
    SubtitleCue,
    SubtitleLayout,
    render_layout_from_meta,
)
from src.pipeline import BuildOptions, build_language
from src.profile import load_profile
from src.providers.renderer import create_renderer, renderer_names
from src.providers.renderer.papercraft_adapter import PapercraftAdapter
from src.providers.tts import create_tts
from src.subtitles import ass_position_tags, subtitle_center_y, subtitle_margin_v

try:  # 실제 영상 테스트용
    from PIL import Image, ImageDraw, ImageStat, ImageChops  # noqa: F401
    HAVE_PIL = True
except ImportError:  # pragma: no cover
    HAVE_PIL = False


def tiny(profile):
    """테스트 시간을 줄이기 위해 해상도/프레임레이트만 낮춘 사본."""
    video = replace(profile.video, width=360, height=640, fps=12, crf=30, preset="ultrafast")
    return replace(profile, video=video)


def striped_image(path: Path, *, size=(360, 640), band=(474, 588)) -> Path:
    """아래 띠에 고주파 줄무늬가 있는 테스트 이미지(블러 효과 측정용)."""
    width, height = size
    image = Image.new("RGB", (width, height), (24, 30, 44))
    draw = ImageDraw.Draw(image)
    for x in range(0, width, 6):
        draw.line([(x, band[0]), (x, band[1])], fill=(250, 250, 250), width=3)
    draw.rectangle([40, 120, width - 40, 220], fill=(220, 150, 80))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return path


# ---------------------------------------------------------------------------
# 좌표 변환(순수 함수)
# ---------------------------------------------------------------------------
def test_subtitle_center_matches_preview_semantics() -> None:
    assert subtitle_center_y(0.0, 1920) == 0
    assert subtitle_center_y(1.0, 1920) == 1920
    assert subtitle_center_y(0.46, 1920) == 883
    # 값이 범위를 벗어나도 프레임 안으로 자른다.
    assert subtitle_center_y(-0.5, 1920) == 0
    assert subtitle_center_y(2.0, 1920) == 1920


def test_subtitle_margin_v_is_close_to_profile_legacy_value() -> None:
    """기본 프로필(subtitle_y 0.82, font 58, 2줄)의 기존 margin_v 260 과 크게 다르지 않아야 한다."""
    margin = subtitle_margin_v(0.82, 1920, font_size=58, max_lines=2)
    assert 240 <= margin <= 290
    # 화면 위쪽으로 올릴수록 아래에서 재는 거리가 커진다.
    assert subtitle_margin_v(0.40, 1920) > margin
    # 위 기준 정렬은 위에서 잰다.
    assert subtitle_margin_v(0.10, 1920, alignment=8) < 200


def test_ass_position_tags_center() -> None:
    assert ass_position_tags(1080, 1920, 0.82) == r"{\an5\pos(540,1574)}"
    assert ass_position_tags(360, 640, 0.46) == r"{\an5\pos(180,294)}"


# ---------------------------------------------------------------------------
# 배치 계약(우선순위 · 검증)
# ---------------------------------------------------------------------------
def test_blur_box_pixel_box_is_even_and_inside_frame() -> None:
    box = BlurBox(y=0.74, height=0.18)
    x, y, w, h = box.pixel_box(360, 640)
    assert (x, y) == (0, 474)
    assert w % 2 == 0 and h % 2 == 0
    assert x + w <= 360 and y + h <= 640
    edge = BlurBox(x=0.95, y=0.95, width=0.5, height=0.5)
    x, y, w, h = edge.pixel_box(360, 640)
    assert x + w <= 360 and y + h <= 640 and w >= 2 and h >= 2


def test_blur_box_rejects_bad_values() -> None:
    with pytest.raises(ValueError):
        BlurBox(y=1.4)
    with pytest.raises(ValueError):
        BlurBox(width=0)
    with pytest.raises(ValueError):
        BlurBox(mode="pixelate")  # 지원하지 않는 방식은 조용히 넘기지 않는다


def test_layout_priority_profile_then_saved_then_override() -> None:
    profile = {"subtitle_y": 0.82, "blur_original_subtitles": False, "top_title_lines": 2}
    saved = {"subtitle_y": 0.46, "blur_original_subtitles": True}
    layout = SubtitleLayout.resolve(profile=profile, saved=saved)
    assert layout.subtitle_y == pytest.approx(0.46)
    assert layout.blur_original_subtitles is True

    override = {"subtitle_y": 0.62}
    layout = SubtitleLayout.resolve(profile=profile, saved=saved, override=override)
    assert layout.subtitle_y == pytest.approx(0.62)
    # 요청이 위치만 보내도 블러 설정은 저장값이 유지된다(필드 단위 겹치기).
    assert layout.blur_original_subtitles is True

    # 저장값이 깨져 있어도 렌더를 막지 않고 그 겹만 건너뛴다.
    layout = SubtitleLayout.resolve(profile=profile, saved={"subtitle_y": 9}, override=None)
    assert layout.subtitle_y == pytest.approx(0.82)

    with pytest.raises(ValueError):
        SubtitleLayout.resolve(profile=profile, override={"subtitle_y": 9})


def test_layout_keeps_lower_blur_box_when_saved_has_none() -> None:
    profile = {"blur_original_subtitles": True, "blur_box": {"y": 0.6, "height": 0.2, "strength": 30}}
    saved = {"subtitle_y": 0.5, "blur_box": None}
    layout = SubtitleLayout.resolve(profile=profile, saved=saved)
    box = layout.effective_blur_box()
    assert box is not None and box.y == pytest.approx(0.6) and box.strength == pytest.approx(30)


def test_effective_blur_box_default_and_off() -> None:
    assert SubtitleLayout().effective_blur_box() is None
    box = SubtitleLayout(blur_original_subtitles=True).effective_blur_box()
    assert box is not None and box.y == pytest.approx(0.74)


def test_render_layout_from_meta_reads_control_room() -> None:
    meta = {"control_room": {"render": {"subtitle_y": 0.5, "blur_original_subtitles": True}}}
    assert render_layout_from_meta(meta) == {"subtitle_y": 0.5, "blur_original_subtitles": True}
    assert render_layout_from_meta({"control_room": {}}) is None
    assert render_layout_from_meta(None) is None


def test_render_request_carries_layout() -> None:
    profile = load_profile("product_promo")
    scene = StoryScript.from_dict({"title": "t", "scenes": [{"narration": "테스트"}]}).scenes[0]
    request = RenderRequest.from_profile(scene, "ko", 2.0, Path("."), profile)
    assert request.subtitle_y == pytest.approx(0.46)
    assert request.blur_original_subtitles is True
    assert request.blur_box is not None and request.blur_box.mode == "blur"

    override = SubtitleLayout(subtitle_y=0.3, blur_original_subtitles=False)
    request = RenderRequest.from_profile(scene, "ko", 2.0, Path("."), profile, layout=override)
    assert request.subtitle_y == pytest.approx(0.3)
    assert request.effective_blur_box() is None


# ---------------------------------------------------------------------------
# .ass 자막 위치 · FFmpeg 필터 문자열
# ---------------------------------------------------------------------------
def test_build_ass_writes_position_and_margin() -> None:
    profile = load_profile("product_promo")
    with tempfile.TemporaryDirectory() as tmp:
        composer = FFmpegComposer(profile, tmp)
        layout = SubtitleLayout(subtitle_y=0.46, blur_original_subtitles=True)
        path = composer.build_ass(
            [SubtitleCue(0.5, 2.0, "지금 보세요")],
            Path(tmp) / "subs" / "t.ass",
            title="상품",
            layout=layout,
        )
        body = path.read_text(encoding="utf-8")
        assert r"\an5\pos(540,883)" in body
        style_line = next(line for line in body.splitlines() if line.startswith("Style: Default"))
        margin_v = int(style_line.split(",")[-2])
        assert margin_v == subtitle_margin_v(0.46, 1920, font_size=profile.subtitles.font_size, max_lines=2)


def test_build_ass_without_layout_keeps_profile_margin() -> None:
    profile = load_profile("myth_papercraft")
    with tempfile.TemporaryDirectory() as tmp:
        composer = FFmpegComposer(profile, tmp)
        path = composer.build_ass([SubtitleCue(0, 1, "문장")], Path(tmp) / "t.ass")
        body = path.read_text(encoding="utf-8")
        assert "\\pos(" not in body
        style_line = next(line for line in body.splitlines() if line.startswith("Style: Default"))
        assert int(style_line.split(",")[-2]) == profile.subtitles.margin_v


def test_blur_filter_strings() -> None:
    box = BlurBox(y=0.74, height=0.18, strength=20)
    graph = boxblur_region_graph(["scale=360:640", "format=yuv420p"], box, 360, 640)
    assert graph.startswith("[0:v]scale=360:640,format=yuv420p,split=2[base][region];")
    assert "crop=360:114:0:474" in graph
    assert "boxblur=20:2:10:2" in graph
    assert graph.endswith("[base][blurred]overlay=0:474:format=auto,format=yuv420p[v]")

    band = band_region_filter(BlurBox(mode="band", strength=70), 360, 640)
    assert band == "drawbox=x=0:y=474:w=360:h=114:color=black@0.70:t=fill"


# ---------------------------------------------------------------------------
# clip_kenburns 렌더러
# ---------------------------------------------------------------------------
def test_clip_kenburns_registered() -> None:
    assert "clip_kenburns" in renderer_names()
    renderer = create_renderer("clip_kenburns", None)
    assert renderer.name == "clip_kenburns"
    assert create_renderer("kenburns", None).name == "clip_kenburns"
    from src.profile import load_profile as _load

    assert _load("product_promo").renderer_name == "clip_kenburns"


def test_clip_kenburns_available_without_keys() -> None:
    renderer = create_renderer("clip_kenburns", None)
    ok, reason = renderer.available()
    if has_ffmpeg():
        assert ok and reason == ""
    else:  # pragma: no cover
        assert not ok and "ffmpeg" in reason


@pytest.mark.skipif(not (HAVE_PIL and has_ffmpeg()), reason="Pillow/ffmpeg 없음")
class TestClipKenburnsMotion:
    def test_image_becomes_moving_9x16_clip(self, tmp_path: Path) -> None:
        image = striped_image(tmp_path / "src.png")
        script = StoryScript.from_dict(
            {"title": "움직임", "scenes": [{"narration": "움직이는 컷", "asset": str(image)}]}
        )
        profile = tiny(load_profile("product_promo"))
        with tempfile.TemporaryDirectory() as out:
            renderer = create_renderer("clip_kenburns", None)
            request = RenderRequest.from_profile(script.scenes[0], "ko", 2.0, Path(out), profile, make_clip=True)
            render = renderer.render(request)
            assert render.clip_path and Path(render.clip_path).exists()
            info = probe_media(render.clip_path)
            assert info["video"]["width"] == 360 and info["video"]["height"] == 640
            assert info["duration_s"] == pytest.approx(2.0, abs=0.15)
            assert render.meta["source_kind"] == "image"
            assert render.meta["motion"] in {"zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "zoom_pan"}
            # 첫 프레임과 마지막 프레임이 달라야 "정지 화면"이 아니다.
            assert _frame_diff(render.clip_path, tmp_path) > 1.0

    def test_video_source_is_trimmed_to_request(self, tmp_path: Path) -> None:
        image = striped_image(tmp_path / "src.png")
        clip = image_to_motion_clip(
            image,
            tmp_path / "asset.mp4",
            duration_s=1.2,
            size=(360, 640),
            fps=12,
            motion="zoom_in",
            preset="ultrafast",
            crf=30,
        )
        script = StoryScript.from_dict(
            {"title": "클립", "scenes": [{"narration": "찍힌 클립", "asset": str(clip)}]}
        )
        profile = tiny(load_profile("product_promo"))
        with tempfile.TemporaryDirectory() as out:
            renderer = create_renderer("clip_kenburns", None)
            request = RenderRequest.from_profile(script.scenes[0], "ko", 3.0, Path(out), profile, make_clip=True)
            render = renderer.render(request)
            assert render.meta["source_kind"] == "video"
            info = probe_media(render.clip_path)
            assert info["duration_s"] == pytest.approx(3.0, abs=0.2)

    def test_missing_asset_falls_back_to_moving_card(self, tmp_path: Path) -> None:
        script = StoryScript.from_dict({"title": "카드", "scenes": [{"narration": "소재 없음"}]})
        profile = tiny(load_profile("product_promo"))
        with tempfile.TemporaryDirectory() as out:
            renderer = create_renderer("clip_kenburns", None)
            request = RenderRequest.from_profile(script.scenes[0], "ko", 1.5, Path(out), profile, make_clip=True)
            render = renderer.render(request)
            assert render.meta["source_kind"] == "card"
            assert Path(render.still_path).exists()
            assert Path(render.clip_path).exists()


def _frame_diff(clip: Path, tmp_path: Path) -> float:
    """첫/마지막 프레임의 평균 밝기 차이(움직임이면 0보다 크다)."""
    from src.media import run_ffmpeg

    first = tmp_path / "f0.png"
    last = tmp_path / "f1.png"
    duration = float(probe_media(clip)["duration_s"] or 1.0)
    run_ffmpeg(["-ss", "0", "-i", str(clip), "-frames:v", "1", str(first)])
    run_ffmpeg(["-ss", f"{max(0.0, duration - 0.2):.2f}", "-i", str(clip), "-frames:v", "1", str(last)])
    a = Image.open(first).convert("L")
    b = Image.open(last).convert("L")
    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])


# ---------------------------------------------------------------------------
# 실제 파이프라인: 자막 위치 + 원어 자막 블러가 결과 영상에 반영되는가
# ---------------------------------------------------------------------------
@pytest.mark.skipif(not (HAVE_PIL and has_ffmpeg()), reason="Pillow/ffmpeg 없음")
class TestRealRender:
    def _build(self, tmp: Path, layout: SubtitleLayout, *, asset: Path | None):
        image = striped_image(tmp / "src.png")
        scene = {"narration": "지금 확인하세요. 진짜 움직입니다."}
        if asset is not None:
            scene["asset"] = str(asset)
        script = StoryScript.from_dict({"title": "상품 테스트", "scenes": [scene]})
        profile = tiny(load_profile("product_promo"))
        return build_language(
            script,
            profile,
            "ko",
            tts=create_tts("silent"),
            options=BuildOptions(
                out_dir=tmp / "out",
                work_dir=tmp / "work",
                make_clips=True,
                keep_work=True,
                layout=layout,
                log=lambda *_: None,
            ),
        )

    def test_subtitle_position_lands_in_ass_and_output(self, tmp_path: Path) -> None:
        image = striped_image(tmp_path / "src.png")
        clip = image_to_motion_clip(
            image, tmp_path / "asset.mp4", duration_s=1.5, size=(360, 640), fps=12, preset="ultrafast", crf=30
        )
        layout = SubtitleLayout(subtitle_y=0.40, blur_original_subtitles=False)
        result = self._build(tmp_path, layout, asset=clip)
        assert result.output_path.exists()
        body = Path(result.subtitle_path).read_text(encoding="utf-8")
        assert r"\an5\pos(180,256)" in body  # 0.40 * 640
        assert probe_media(result.output_path)["video"]["width"] == 360

    def test_blur_box_changes_the_original_subtitle_band(self, tmp_path: Path) -> None:
        image = striped_image(tmp_path / "src.png")
        clip = image_to_motion_clip(
            image, tmp_path / "asset.mp4", duration_s=1.5, size=(360, 640), fps=12, preset="ultrafast", crf=30
        )
        on = self._build(tmp_path / "on", SubtitleLayout(subtitle_y=0.46, blur_original_subtitles=True), asset=clip)
        off = self._build(tmp_path / "off", SubtitleLayout(subtitle_y=0.46, blur_original_subtitles=False), asset=clip)
        assert on.output_path.exists() and off.output_path.exists()
        sharp = _band_contrast(off.output_path, tmp_path / "off.png")
        blurred = _band_contrast(on.output_path, tmp_path / "on.png")
        # 블러가 걸리면 원어 자막 띠의 고주파(줄무늬) 대비가 확실히 줄어든다.
        assert blurred < sharp * 0.85, (sharp, blurred)

    def test_blur_skipped_with_warning_when_no_video_source(self, tmp_path: Path) -> None:
        layout = SubtitleLayout(subtitle_y=0.46, blur_original_subtitles=True)
        result = self._build(tmp_path, layout, asset=None)
        assert result.output_path.exists()
        assert any("블러" in warning for warning in result.warnings)


def _band_contrast(clip: Path, frame_path: Path) -> float:
    """원어 자막 띠(y 474~588) 안의 밝기 표준편차(블러가 걸리면 작아진다)."""
    from src.media import run_ffmpeg

    run_ffmpeg(["-ss", "0.4", "-i", str(clip), "-frames:v", "1", str(frame_path)])
    with Image.open(frame_path).convert("L") as image:
        band = image.crop((0, 480, 360, 584))
        return float(ImageStat.Stat(band).stddev[0])


# ---------------------------------------------------------------------------
# 종이(papercraft) 어댑터 보완
# ---------------------------------------------------------------------------
def test_papercraft_motion_payload_cycles_pan() -> None:
    adapter = PapercraftAdapter({"motion": {"camera": {"pan": "auto"}, "layers": {"wobble": 0.5}}})
    contract = adapter.contract()
    assert contract["renderer"] == "papercraft"
    assert contract["motion"]["layers"]["wobble"] == pytest.approx(0.5)

    script = StoryScript.from_dict({"title": "t", "scenes": [{"narration": "가"}, {"narration": "나"}]})
    profile = load_profile("myth_papercraft")
    first_request = RenderRequest.from_profile(script.scenes[0], "ko", 3.0, Path("."), profile, index=0)
    second_request = RenderRequest.from_profile(script.scenes[1], "ko", 3.0, Path("."), profile, index=1)
    first = adapter.motion_payload(first_request)["camera"]["pan"]
    second = adapter.motion_payload(second_request)["camera"]["pan"]
    assert first != second  # 장면마다 패닝 방향이 돌아간다


def test_papercraft_manifest_has_motion_and_layout() -> None:
    profile = tiny(load_profile("myth_papercraft"))
    script = StoryScript.from_dict({"title": "t", "scenes": [{"narration": "장면"}]})
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp) / "proj"
        project.mkdir()
        (project / "index.html").write_text("<html></html>", encoding="utf-8")
        adapter = PapercraftAdapter({"project": str(project), "fallback": "none"})
        request = RenderRequest.from_profile(
            script.scenes[0], "ko", 3.0, Path(tmp) / "out", profile, layout=SubtitleLayout(subtitle_y=0.7)
        )
        manifest = json.loads(adapter.write_scene_manifest(project, request).read_text(encoding="utf-8"))
        assert manifest["motion"]["camera"]["pan"] in {"right", "left", "up", "down"}
        assert manifest["motion"]["layers"]["wobble"] == pytest.approx(0.35)
        assert manifest["layout"]["subtitle_y"] == pytest.approx(0.7)


def test_papercraft_without_home_reports_reason_and_falls_back() -> None:
    adapter = PapercraftAdapter({"papercraft_home": None, "project": None, "fallback": "simple_card"})
    ok, reason = adapter.available()
    assert ok is False and "PAPERCRAFT_HOME" in reason
    assert adapter.contract()["fallback"] == "simple_card"


def test_papercraft_capture_times_out_and_falls_back(tmp_path: Path) -> None:
    """capture 가 멈추면 잡 스레드가 영원히 기다리지 않고 timeout 후 폴백한다(P0-4)."""
    home = tmp_path / "pc"
    (home / "scripts").mkdir(parents=True)
    (home / "scripts" / "capture.py").write_text(
        "import time\ntime.sleep(30)\n", encoding="utf-8"
    )
    project = tmp_path / "proj"
    project.mkdir()
    (project / "index.html").write_text("<html></html>", encoding="utf-8")
    adapter = PapercraftAdapter(
        {
            "papercraft_home": str(home),
            "project": str(project),
            "capture_timeout_s": 0.3,
            "fallback": "simple_card",
        }
    )
    assert adapter.contract()["timeout_s"] == pytest.approx(0.3)
    ok, _ = adapter.available()
    assert ok is True

    profile = tiny(load_profile("myth_papercraft"))
    script = StoryScript.from_dict({"title": "t", "scenes": [{"narration": "장면"}]})
    request = RenderRequest.from_profile(script.scenes[0], "ko", 1.0, tmp_path / "out", profile)
    started = __import__("time").monotonic()
    render = adapter.render(request)
    elapsed = __import__("time").monotonic() - started
    assert elapsed < 10, "timeout 이 걸리지 않고 기다렸습니다"
    assert render.renderer == "simple_card"
    assert render.requested_renderer == "papercraft"
    assert "시간 초과" in (render.fallback_reason or "")



# ---------------------------------------------------------------------------
# API: 렌더 요청의 자막 위치·블러가 저장되고 다음 렌더의 기본값이 되는가
# ---------------------------------------------------------------------------
@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from src.server.app import create_app
    from src.server.store import ProjectStore

    monkeypatch.setenv("SHORTS_RENDER_MODE", "mock")
    store = ProjectStore(tmp_path / "projects")
    with TestClient(create_app(store=store)) as test_client:
        yield test_client, store


def _create_project(client) -> str:
    response = client.post(
        "/api/projects",
        json={"title": "렌더 배치 테스트", "scenes": [{"narration": "한 장면"}, {"narration": "두 장면"}]},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_render_saves_subtitle_layout(client) -> None:
    test_client, store = client
    project_id = _create_project(test_client)
    assert test_client.get(f"/api/projects/{project_id}").json()["render_layout"] is None

    response = test_client.post(
        f"/api/projects/{project_id}/render",
        json={
            "profile": "product_promo",
            "langs": ["ko"],
            "subtitle_y": 0.6,
            "blur_original_subtitles": True,
            "blur_box": {"y": 0.72, "height": 0.2, "mode": "band", "strength": 60},
        },
    )
    assert response.status_code == 202, response.text

    detail = test_client.get(f"/api/projects/{project_id}").json()
    layout = detail["render_layout"]
    assert layout["subtitle_y"] == pytest.approx(0.6)
    assert layout["blur_original_subtitles"] is True
    assert layout["blur_box"]["mode"] == "band"
    assert layout["blur_box"]["strength"] == pytest.approx(60)
    # 대본·편 상태는 그대로다.
    assert detail["scene_count"] == 2
    assert detail["status"] == "in_progress"

    story = json.loads(store.story_path(project_id).read_text(encoding="utf-8"))
    assert story["meta"]["control_room"]["render"]["subtitle_y"] == pytest.approx(0.6)

    # 다음 요청이 위치만 보내도 블러 설정은 저장값이 유지된다.
    assert test_client.post(f"/api/projects/{project_id}/render", json={"subtitle_y": 0.5}).status_code == 202
    layout = test_client.get(f"/api/projects/{project_id}").json()["render_layout"]
    assert layout["subtitle_y"] == pytest.approx(0.5)
    assert layout["blur_original_subtitles"] is True


def test_render_rejects_bad_layout(client) -> None:
    test_client, _ = client
    project_id = _create_project(test_client)
    response = test_client.post(f"/api/projects/{project_id}/render", json={"subtitle_y": 1.4})
    assert response.status_code == 400
    assert "subtitle_y" in response.json()["detail"]
    response = test_client.post(f"/api/projects/{project_id}/render", json={"blur_box": {"mode": "pixelate"}})
    assert response.status_code == 400


def test_layout_endpoint_keeps_episode_meta(client) -> None:
    test_client, _ = client
    project_id = _create_project(test_client)
    test_client.put(f"/api/projects/{project_id}/episode", json={"step": 4, "status": "blocked"})
    test_client.post(f"/api/projects/{project_id}/render", json={"subtitle_y": 0.3})
    detail = test_client.get(f"/api/projects/{project_id}").json()
    assert detail["step"] == 4 and detail["status"] == "blocked"
    assert detail["render_layout"]["subtitle_y"] == pytest.approx(0.3)


# ---------------------------------------------------------------------------
# MCP: 후킹 칩 · 문장 TTS 타임코드
# ---------------------------------------------------------------------------
def test_mcp_hook_chips_tool(tmp_path) -> None:
    from src.mcp_bridge import tools as bridge_tools

    backend = bridge_tools.LocalBackend(projects_dir=tmp_path / "projects", mode="mock")
    created = bridge_tools.invoke(
        "shorts_create_project",
        {"title": "제우스의 예언", "scenes": [{"narration": "첫 장면"}]},
        backend=backend,
    )
    project_id = created["project"]["id"]
    result = bridge_tools.invoke("shorts_hook_chips", {"project_id": project_id}, backend=backend)
    assert result["ok"] is True
    assert len(result["chips"]) == 3
    assert result["topic"] == "제우스의 예언"
    assert all(chip["text"] for chip in result["chips"])

    injected = bridge_tools.invoke(
        "shorts_hook_chips",
        {"project_id": project_id, "candidates": ["내가 직접 쓴 첫 문장"]},
        backend=backend,
    )
    assert injected["chips"][0]["text"] == "내가 직접 쓴 첫 문장"
    assert injected["chips"][0]["source"] == "injected"


def test_mcp_tts_sync_tool_offline(tmp_path) -> None:
    from src.mcp_bridge import tools as bridge_tools

    backend = bridge_tools.LocalBackend(projects_dir=tmp_path / "projects", mode="mock")
    created = bridge_tools.invoke(
        "shorts_create_project",
        {"title": "타임코드", "scenes": [{"narration": "첫 문장입니다. 둘째 문장입니다."}]},
        backend=backend,
    )
    project_id = created["project"]["id"]
    result = bridge_tools.invoke(
        "shorts_tts_sync", {"project_id": project_id, "inner": "silent", "lang": "ko"}, backend=backend
    )
    assert result["ok"] is True
    assert result["sentence_count"] >= 2
    # 장면 시작 + 프로필 head 패딩(기본 프로필 사용)에서 첫 발화가 시작한다
    assert result["sentences"][0]["start_s"] == pytest.approx(result["head_padding_s"], abs=0.01)
    assert result["sentences"][-1]["end_s"] > 0

    missing = bridge_tools.call_tool("shorts_tts_sync", {"project_id": "nope"}, backend=backend)
    assert missing["isError"] is True
