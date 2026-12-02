"""외부 영상 생성 API 계약(``VideoProvider``) 테스트.

실제 유료 API 는 키·결제가 필요하므로 붙이지 않는다. 대신 가짜 공급자로
"장면 프롬프트 -> 클립 -> SceneRender" 경로와 레지스트리 등록 규칙을 검증한다.
ffmpeg 가 없으면 첫 프레임 추출만 건너뛰고 클립 계약은 그대로 돈다.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.media import has_ffmpeg  # noqa: E402
from src.models import LocalizedText, RenderRequest, SceneSpec  # noqa: E402
from src.providers.renderer import (  # noqa: E402
    RENDERERS,
    VIDEO_PROVIDERS,
    RendererError,
    VideoClip,
    VideoPrompt,
    VideoProvider,
    VideoProviderError,
    VideoProviderRenderer,
    VisualRenderer,
    build_video_prompt,
    create_video_provider,
    create_video_renderer,
    register_video_provider,
    video_provider_names,
)


class FakeVideoProvider(VideoProvider):
    """테스트용 공급자: 실제 API 대신 빈 mp4 자리를 만들고 호출 인자를 기록한다."""

    name = "fake"
    requires_api_key = False

    def __init__(self, options=None) -> None:
        super().__init__(options)
        self.calls: list[tuple[VideoPrompt, Path]] = []

    def generate_clip(self, prompt: VideoPrompt, out_path: Path) -> VideoClip:
        self.calls.append((prompt, Path(out_path)))
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if has_ffmpeg():
            # 실제 mp4(1초 검정 화면) — 첫 프레임 추출까지 검증하려면 진짜 클립이어야 한다.
            from src.media import run_ffmpeg

            run_ffmpeg(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c=black:s={prompt.size[0]}x{prompt.size[1]}:r={prompt.fps}",
                    "-t",
                    "1",
                    "-pix_fmt",
                    "yuv420p",
                    str(out_path),
                ]
            )
        else:
            out_path.write_bytes(b"\x00" * 16)
        return VideoClip(
            path=out_path,
            provider=self.name,
            model="fake-model-1",
            duration_s=prompt.duration_s,
            meta={"request_id": "req_test"},
        )


def make_request(tmp_path: Path, *, visual: str | None = "Zeus hurling a thunderbolt") -> RenderRequest:
    scene = SceneSpec(
        id="sc_01",
        narration=LocalizedText({"ko": "제우스가 번개를 던진다.", "en": "Zeus hurls a thunderbolt."}),
        visual=LocalizedText({"ko": visual, "en": visual}) if visual else None,
        mood="storm",
    )
    return RenderRequest(
        scene=scene,
        lang="ko_KR",
        duration_s=3.5,
        out_dir=tmp_path / "out",
        size=(540, 960),
        fps=24,
        script_title="제우스의 예언",
    )


def test_build_video_prompt_uses_visual_mood_and_closes_to_api_limits() -> None:
    req = make_request(tmp_path=Path("/tmp"), visual="Zeus hurling a thunderbolt")
    prompt = build_video_prompt(req, options={"model": "veo-3"})

    assert prompt.scene_id == "sc_01"
    assert prompt.prompt.startswith("Zeus hurling a thunderbolt")  # 장면 visual 이 프롬프트 본문
    assert "Mood: storm" in prompt.prompt
    assert prompt.negative_prompt  # 기본 부정 프롬프트
    assert prompt.duration_s == 3.5
    assert prompt.size == (540, 960)
    assert prompt.aspect_ratio == "9:16"
    assert prompt.fps == 24
    assert prompt.lang == "ko_KR"
    assert dict(prompt.options) == {"model": "veo-3"}

    # visual 이 없으면 narration 으로, 길이가 한도를 넘으면 잘린다.
    bare = make_request(tmp_path=Path("/tmp"), visual=None)
    bare.duration_s = 0.2
    fallback = build_video_prompt(bare)
    assert "제우스가 번개를 던진다" in fallback.prompt
    assert fallback.duration_s >= 1.0

    bare.duration_s = 600
    assert build_video_prompt(bare).duration_s <= 60.0

    landscape = make_request(tmp_path=Path("/tmp"))
    landscape.size = (1920, 1080)
    assert build_video_prompt(landscape).aspect_ratio == "16:9"


def test_video_provider_default_availability_needs_api_key() -> None:
    class PaidProvider(VideoProvider):
        name = "paid"

        def generate_clip(self, prompt: VideoPrompt, out_path: Path) -> VideoClip:  # pragma: no cover - 호출 안 됨
            raise AssertionError("not called")

    assert PaidProvider().available()[0] is False
    assert "API 키" in PaidProvider().available()[1]
    assert PaidProvider({"api_key": "sk-test"}).available() == (True, "")

    class KeylessProvider(PaidProvider):
        name = "keyless"
        requires_api_key = False

    assert KeylessProvider().available() == (True, "")


def test_video_provider_renderer_turns_prompt_into_scene_render(tmp_path: Path) -> None:
    provider = FakeVideoProvider()
    renderer = VideoProviderRenderer({"provider_options": {"style": "cinematic"}}, provider=provider)

    assert isinstance(renderer, VisualRenderer)
    assert renderer.available() == (True, "")

    render = renderer.render(make_request(tmp_path))
    assert render.scene_id == "sc_01"
    assert render.clip_path is not None and Path(render.clip_path).exists()
    assert render.renderer == "video_api:fake"
    assert render.meta["video_provider"] == "fake"
    assert render.meta["video_model"] == "fake-model-1"
    assert "Mood: storm" in render.meta["video_prompt"]
    # 공급자별 옵션은 프롬프트 options 로 전달된다.
    assert provider.calls and dict(provider.calls[0][0].options) == {"style": "cinematic"}

    if has_ffmpeg():
        assert render.still_path is not None and Path(render.still_path).exists()

    with pytest.raises(RendererError):
        renderer.render_still(make_request(tmp_path))


def test_video_provider_renderer_maps_provider_failures_to_contract_error(tmp_path: Path) -> None:
    class BoomProvider(FakeVideoProvider):
        name = "boom"

        def generate_clip(self, prompt: VideoPrompt, out_path: Path) -> VideoClip:
            raise RuntimeError("quota exceeded")

    renderer = VideoProviderRenderer(provider=BoomProvider())
    with pytest.raises(VideoProviderError, match="quota exceeded"):
        renderer.render(make_request(tmp_path))

    class MissingClipProvider(FakeVideoProvider):
        name = "missing"

        def generate_clip(self, prompt: VideoPrompt, out_path: Path) -> VideoClip:
            return VideoClip(path=Path(out_path).with_suffix(".nope"), provider=self.name)

    with pytest.raises(VideoProviderError, match="클립이 없습니다"):
        VideoProviderRenderer(provider=MissingClipProvider()).render(make_request(tmp_path))

    class NoKeyProvider(FakeVideoProvider):
        name = "nokey"
        requires_api_key = True

    with pytest.raises(VideoProviderError, match="API 키"):
        VideoProviderRenderer(provider=NoKeyProvider()).render(make_request(tmp_path))


def test_video_provider_registry_is_a_single_slot_for_paid_apis(monkeypatch: pytest.MonkeyPatch) -> None:
    registry: dict[str, type[VideoProvider]] = {}
    monkeypatch.setattr("src.providers.renderer.VIDEO_PROVIDERS", registry)

    assert video_provider_names() == []
    with pytest.raises(RendererError):
        create_video_provider("runway")

    register_video_provider(FakeVideoProvider)
    assert video_provider_names() == ["fake"]
    provider = create_video_provider("FAKE", {"api_key": "k"})
    assert isinstance(provider, FakeVideoProvider)
    assert provider.options == {"api_key": "k"}

    renderer = create_video_renderer("fake", {"provider_options": {"camera": "locked"}})
    assert isinstance(renderer, VideoProviderRenderer)
    assert renderer.provider_name == "fake"

    class OtherFake(FakeVideoProvider):
        name = "fake"

    with pytest.raises(RendererError):
        register_video_provider(OtherFake)

    class BaseNamed(FakeVideoProvider):
        name = "base"

    with pytest.raises(RendererError):
        register_video_provider(BaseNamed)

    # 영상 공급자 등록이 일반 렌더러 목록을 오염시키지 않는다.
    assert "fake" not in RENDERERS
