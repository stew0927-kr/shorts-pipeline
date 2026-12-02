"""스모크 테스트: 임포트/모델/프로필/샘플 로드 + 오프라인 파이프라인 한 바퀴.

외부 네트워크는 쓰지 않는다(무음 TTS + Pillow 렌더러). ffmpeg 가 없으면 그 부분만 건너뛴다.

    python -m pytest -q
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.composer.ffmpeg_composer import FFmpegComposer, ass_time, display_width, wrap_cue_text
from src.media import has_ffmpeg, probe_duration
from src.models import (
    ComposeArtifacts,
    LocalizedText,
    NarrationTrack,
    SceneRender,
    ScriptError,
    StoryScript,
    SubtitleCue,
    WordTiming,
)
from src.pipeline import BuildOptions, build_language, split_cues
from src.profile import DEFAULT_PALETTE, Profile, load_profile
from src.providers.renderer import create_renderer, renderer_names
from src.providers.renderer.base import RenderRequest
from src.providers.renderer.papercraft_adapter import PapercraftAdapter
from src.providers.tts import create_tts, provider_names
from src.providers.tts.edge_tts_provider import DEFAULT_VOICES, MULTILINGUAL_VOICES

EXAMPLE = ROOT / "examples" / "myth_zeus_sample.json"


def tiny_profile(profile: Profile) -> Profile:
    """테스트 시간을 줄이기 위해 해상도/프레임레이트만 낮춘 사본."""
    video = replace(profile.video, width=360, height=640, fps=12, crf=30, preset="ultrafast")
    return replace(profile, video=video)


class ImportTests(unittest.TestCase):
    def test_modules_import(self) -> None:
        import src  # noqa: F401
        import src.cli  # noqa: F401
        import src.composer  # noqa: F401
        import src.media  # noqa: F401
        import src.pipeline  # noqa: F401
        import src.profile  # noqa: F401
        import src.providers.renderer  # noqa: F401
        import src.providers.tts  # noqa: F401

    def test_registries(self) -> None:
        self.assertIn("edge_tts", provider_names())
        self.assertIn("silent", provider_names())
        self.assertIn("simple_card", renderer_names())
        self.assertIn("papercraft", renderer_names())

    def test_cli_parser(self) -> None:
        from src.cli import build_parser

        args = build_parser().parse_args(["build", "--script", str(EXAMPLE), "--lang", "ko", "--lang", "en"])
        self.assertEqual(args.command, "build")
        self.assertEqual(args.langs, ["ko", "en"])


class ModelTests(unittest.TestCase):
    def test_localized_text_resolution(self) -> None:
        text = LocalizedText({"ko": "안녕", "en": "Hello"})
        self.assertEqual(text.resolve("ko-KR"), "안녕")
        self.assertEqual(text.resolve("en-US"), "Hello")
        self.assertEqual(text.resolve("ja"), "안녕")  # 기본 언어로 대체
        self.assertEqual(LocalizedText.coerce("문장").resolve("ko"), "문장")
        self.assertEqual(list(text), ["ko", "en"])

    def test_sample_script_loads(self) -> None:
        script = StoryScript.from_json(EXAMPLE)
        self.assertEqual(script.slug, "myth-zeus-birth-of-athena")
        self.assertEqual(script.default_lang, "ko")
        self.assertEqual(len(script.scenes), 3)
        self.assertEqual(script.languages, ["ko", "en"])
        for scene in script.scenes:
            self.assertIn("ko", scene.narration)
            self.assertIn("en", scene.narration)
            self.assertTrue(scene.visual)
            self.assertGreater(scene.duration_hint_s or 0, 0)

    def test_scene_auto_id_and_validation(self) -> None:
        script = StoryScript.from_dict({"title": "제목", "scenes": [{"narration": {"ko": "하나"}}]})
        self.assertEqual(script.scenes[0].id, "scene_01")
        self.assertEqual(script.languages, ["ko"])

    def test_script_errors(self) -> None:
        with self.assertRaises(ScriptError):
            StoryScript.from_dict({"slug": "x", "scenes": []})
        with self.assertRaises(ScriptError):
            StoryScript.from_dict({"slug": "x", "scenes": [{"id": "a", "narration": {}}]})
        with self.assertRaises(ScriptError):
            StoryScript.from_dict(
                {"slug": "x", "scenes": [{"id": "a", "narration": "가"}, {"id": "a", "narration": "나"}]}
            )

    def test_missing_language_falls_back_with_warning(self) -> None:
        script = StoryScript.from_dict(
            {
                "slug": "x",
                "title": {"ko": "제목", "en": "Title"},
                "scenes": [
                    {"id": "a", "narration": {"ko": "가", "en": "A"}},
                    {"id": "b", "narration": {"ko": "나"}},
                ],
            }
        )
        self.assertEqual(script.text_for(script.scenes[1], "en"), "나")
        self.assertTrue(any("en" in warning for warning in script.validate()))


class ProfileTests(unittest.TestCase):
    def test_default_profile(self) -> None:
        profile = load_profile("default")
        self.assertEqual((profile.video.width, profile.video.height), (1080, 1920))
        self.assertEqual(profile.video.fps, 30)
        self.assertTrue(profile.subtitles.enabled)
        self.assertEqual(profile.tts.provider, "edge_tts")
        self.assertTrue(profile.audio.ducking.enabled)
        self.assertIn("page", profile.palette)

    def test_myth_profile_extends_default(self) -> None:
        profile = load_profile("myth_papercraft")
        self.assertEqual(profile.name, "myth_papercraft")
        # 부모에서 물려받은 값
        self.assertEqual(profile.video.width, 1080)
        self.assertEqual(profile.video.height, 1920)
        self.assertEqual(profile.audio.channels, 2)
        # 자식이 덮어쓴 값
        self.assertEqual(profile.renderer.name, "papercraft")
        self.assertEqual(profile.tts.voice_for("ko"), "ko-KR-HyunsuMultilingualNeural")
        self.assertEqual(profile.tts.voice_for("en-US"), "en-US-BrianMultilingualNeural")
        self.assertEqual(profile.tts.voice_for("ja"), "ja-JP-NanamiNeural")
        self.assertLess(profile.audio.bgm_gain_db, 0)
        self.assertEqual(profile.subtitles.max_chars_per_line, 18)
        self.assertEqual(profile.palette["page"], "#f0e2c6")

    def test_palette_defaults_cover_every_role(self) -> None:
        profile = load_profile("myth_papercraft")
        merged = profile.palette_with_defaults()
        for role in DEFAULT_PALETTE:
            self.assertIn(role, merged)
            self.assertRegex(merged[role], r"^#[0-9a-fA-F]{6}$")

    def test_output_filename_requires_lang(self) -> None:
        from src.profile import ProfileError, Profile

        with self.assertRaises(ProfileError):
            Profile.from_dict({"name": "x", "output": {"filename": "fixed.mp4"}})

    def test_unknown_profile(self) -> None:
        with self.assertRaises(Exception):
            load_profile("nope_not_here")


class ProviderTests(unittest.TestCase):
    def test_edge_tts_voice_defaults(self) -> None:
        profile = load_profile("default")
        tts = create_tts("edge_tts", profile.tts)
        self.assertEqual(tts.default_voice("ko-KR"), "ko-KR-SunHiNeural")
        self.assertEqual(tts.default_voice("en"), "en-US-AriaNeural")
        self.assertIn("ja", DEFAULT_VOICES)
        self.assertIn("ko", MULTILINGUAL_VOICES)

    def test_silent_tts_writes_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tts = create_tts("silent")
            track = tts.synthesize("짧은 테스트 문장입니다.", "ko", Path(tmp) / "a.wav")
            self.assertTrue(Path(track.audio_path).exists())
            self.assertGreater(track.duration_s, 0.5)
            self.assertTrue(track.words)
            self.assertAlmostEqual(probe_duration(track.audio_path), track.duration_s, delta=0.15)

    def test_renderer_factory(self) -> None:
        with self.assertRaises(Exception):
            create_renderer("nope")


class CueTests(unittest.TestCase):
    """자막 큐 나누기(순수 함수)."""
    def test_split_cues_without_words(self) -> None:
        text = "첫 번째 문장입니다. 두 번째 문장은 조금 더 길게 이어집니다. 마지막 문장."
        cues = split_cues(text, 9.0, max_chars_per_line=14, max_lines=2)
        self.assertGreaterEqual(len(cues), 3)
        self.assertAlmostEqual(cues[0].start_s, 0.0, delta=0.01)
        self.assertLessEqual(cues[-1].end_s, 9.0 + 0.01)
        for index, cue in enumerate(cues[:-1]):
            self.assertLessEqual(cue.end_s, cues[index + 1].start_s + 0.001)
            self.assertGreater(cue.duration_s, 0.2)
        joined = " ".join(cue.text for cue in cues)
        self.assertIn("첫 번째 문장", joined)
        self.assertIn("마지막 문장", joined)

    def test_split_cues_uses_word_timings(self) -> None:
        text = "Zeus swallowed Metis. Athena was born."
        words = [
            WordTiming("Zeus", 0.2, 0.6),
            WordTiming("swallowed", 0.6, 1.2),
            WordTiming("Metis.", 1.2, 1.7),
            WordTiming("Athena", 2.4, 2.9),
            WordTiming("was", 2.9, 3.1),
            WordTiming("born.", 3.1, 3.6),
        ]
        cues = split_cues(text, 3.8, words=words, max_chars_per_line=24, max_lines=2)
        self.assertEqual(len(cues), 2)
        self.assertAlmostEqual(cues[0].start_s, 0.2, delta=0.15)
        self.assertAlmostEqual(cues[0].end_s, 1.7, delta=0.2)
        self.assertGreaterEqual(cues[1].start_s, 2.2)

    def test_cues_are_offset_per_scene(self) -> None:
        cues = split_cues("하나. 둘.", 3.0, offset_s=10.0)
        self.assertGreaterEqual(cues[0].start_s, 10.0)

    def test_no_orphan_single_word_tail_cue(self) -> None:
        """3줄 문장이 "2줄 + 떠올린다." 로 갈라져 마지막 한 단어만 잠갔다 사라지지 않는다."""
        text = "제우스는 잊으려 해도 잊을 수 없는 예언을 떠올린다."
        cues = split_cues(text, 3.54, max_chars_per_line=12, max_lines=2)
        self.assertGreaterEqual(len(cues), 2)
        for cue in cues:
            self.assertNotEqual(cue.text, "떠올린다.")
            self.assertGreaterEqual(display_width(cue.text), 12 * 0.5)  # 짧은 고아 줄 없음
            self.assertGreaterEqual(cue.duration_s, 0.7)  # MIN_CUE_S
        self.assertEqual(" ".join(cue.text for cue in cues), text)  # 글자는 하나도 잃지 않는다

    def test_tail_cue_lines_are_balanced(self) -> None:
        text = "그러나 제우스는 그 예언을 잊으려 해도 잊을 수 없어 매일 밤 같은 꿈을 꾸었다."
        cues = split_cues(text, 8.0, max_chars_per_line=18, max_lines=2)
        self.assertEqual(len(cues), 2)  # 원래는 2줄 + "꾸었다." 였다
        self.assertNotIn("꾸었다.", [cue.text for cue in cues])
        widths = [display_width(cue.text) for cue in cues]
        self.assertLessEqual(abs(widths[0] - widths[1]), 18 * 0.5)  # 균등 배분
        self.assertAlmostEqual(cues[0].end_s, cues[1].start_s, delta=0.01)
        self.assertEqual(" ".join(cue.text for cue in cues), text)

    def test_wrap_cue_text(self) -> None:
        lines = wrap_cue_text("아주 긴 문장이 자막 두 줄을 넘어가면 마지막 줄을 말줄임으로 자른다", 10, 2)
        self.assertLessEqual(len(lines), 2)
        self.assertTrue(lines[-1].endswith("…"))

    def test_display_width_cjk_vs_latin(self) -> None:
        self.assertGreater(display_width("한글"), display_width("ab"))
        self.assertAlmostEqual(display_width("ab"), 1.1, places=2)


class AssSubtitleTests(unittest.TestCase):
    def test_ass_header_and_events(self) -> None:
        profile = load_profile("myth_papercraft")
        with tempfile.TemporaryDirectory() as tmp:
            composer = FFmpegComposer(profile, tmp)
            cues = [
                SubtitleCue(0.5, 2.25, "밤이 올림포스를 덮었다."),
                SubtitleCue(2.4, 4.0, "A prophecy was quietly being forged."),
            ]
            path = composer.build_ass(cues, Path(tmp) / "subs" / "t.ass", title="제우스")
            body = path.read_text(encoding="utf-8")
            self.assertIn("[Script Info]", body)
            self.assertIn(f"PlayResX: {profile.video.width}", body)
            self.assertIn("Style: Default", body)
            self.assertIn("Noto Serif KR", body)
            self.assertIn("Dialogue: 0,0:00:00.50,0:00:02.25", body)
            self.assertIn("밤이 올림포스를 덮었다.", body)
            self.assertIn(r"\fad(160,160)", body)

    def test_ass_time_format(self) -> None:
        self.assertEqual(ass_time(0), "0:00:00.00")
        self.assertEqual(ass_time(1.5), "0:00:01.50")
        self.assertEqual(ass_time(3661.24), "1:01:01.24")


class RendererTests(unittest.TestCase):
    def test_simple_card_still(self) -> None:
        try:
            from PIL import Image  # noqa: F401
        except ImportError:  # pragma: no cover
            self.skipTest("Pillow 없음")
        profile = tiny_profile(load_profile("myth_papercraft"))
        script = StoryScript.from_json(EXAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            renderer = create_renderer("simple_card", profile.renderer)
            request = RenderRequest.from_profile(
                script.scenes[0],
                "ko",
                6.0,
                Path(tmp),
                profile,
                script_title=script.title_for("ko"),
                index=0,
                total=3,
                make_clip=False,
                subtitle_text=script.text_for(script.scenes[0], "ko"),
            )
            render = renderer.render(request)
            self.assertTrue(render.still_path and Path(render.still_path).exists())
            from PIL import Image

            with Image.open(render.still_path) as image:
                self.assertEqual(image.size, (360, 640))
                self.assertEqual(image.mode, "RGB")

    def test_papercraft_manifest_contract(self) -> None:
        profile = tiny_profile(load_profile("myth_papercraft"))
        script = StoryScript.from_json(EXAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            project.mkdir()
            (project / "index.html").write_text("<html></html>", encoding="utf-8")
            adapter = PapercraftAdapter({"project": str(project), "fallback": "none"})
            request = RenderRequest.from_profile(
                script.scenes[2], "en", 7.5, Path(tmp) / "out", profile, script_title=script.title_for("en"), index=2, total=3
            )
            manifest_path = adapter.write_scene_manifest(project, request)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema"], "shorts-pipeline/scene@1")
            self.assertEqual(manifest["scene_id"], "scene_03")
            self.assertEqual(manifest["lang"], "en")
            self.assertEqual(manifest["width"], 360)
            self.assertIn("Athena", manifest["narration"])
            self.assertIn("paper", manifest["prompt"].lower())
            self.assertTrue(set(manifest["palette"]) >= {"page", "ink", "accent"})

    def test_papercraft_falls_back_when_unavailable(self) -> None:
        profile = tiny_profile(load_profile("myth_papercraft"))
        script = StoryScript.from_json(EXAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            adapter = PapercraftAdapter({"project": None, "papercraft_home": None, "fallback": "simple_card"})
            request = RenderRequest.from_profile(
                script.scenes[0], "ko", 5.0, Path(tmp), profile, index=0, total=1, make_clip=False
            )
            render = adapter.render(request)
            self.assertEqual(render.renderer, "simple_card")
            self.assertIn("fallback", render.meta)
            self.assertTrue(Path(render.still_path).exists())


class PipelineDryRunTests(unittest.TestCase):
    def test_dry_run_both_languages(self) -> None:
        profile = tiny_profile(load_profile("myth_papercraft"))
        script = StoryScript.from_json(EXAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            for lang in ("ko", "en"):
                result = build_language(
                    script,
                    profile,
                    lang,
                    options=BuildOptions(dry_run=True, out_dir=Path(tmp), work_dir=Path(tmp) / "work", log=lambda *_: None),
                )
                self.assertEqual(result.lang, lang)
                self.assertGreater(result.duration_s, 10.0)
                self.assertEqual(result.scenes, [])
                self.assertTrue(result.cues)
                self.assertTrue(all(cue.text for cue in result.cues))
                self.assertEqual(result.output_path.name, f"output_{lang}.mp4")
                self.assertFalse(result.output_path.exists())
                self.assertLessEqual(result.cues[-1].end_s, result.duration_s + 0.01)


@unittest.skipUnless(has_ffmpeg(), "ffmpeg 없음: 합성 테스트 건너뜀")
class EndToEndTests(unittest.TestCase):
    def test_offline_build_ko(self) -> None:
        profile = tiny_profile(load_profile("default"))
        # 기본 렌더러가 매우 작은 프레임에서도 동작하는지 함께 확인한다.
        script = StoryScript.from_json(EXAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            result = build_language(
                script,
                profile,
                "ko",
                tts=create_tts("silent"),
                options=BuildOptions(
                    out_dir=Path(tmp) / "out",
                    work_dir=Path(tmp) / "work",
                    make_clips=True,
                    keep_work=True,
                    log=lambda *_: None,
                ),
            )
            self.assertTrue(result.output_path.exists(), "mp4 가 만들어지지 않음")
            self.assertGreater(result.output_path.stat().st_size, 10_000)
            self.assertTrue(result.subtitle_path and result.subtitle_path.exists())
            actual = probe_duration(result.output_path)
            self.assertAlmostEqual(actual, result.duration_s, delta=max(1.0, result.duration_s * 0.08))
            self.assertEqual(len(result.scenes), len(script.scenes))
            for scene in result.scenes:
                self.assertTrue(scene.still_path and Path(scene.still_path).exists())
                self.assertTrue(scene.clip_path and Path(scene.clip_path).exists())


# ---------------------------------------------------------------------------
# 렌더러 선택이 visual_renderer 를 따르는가 (P1-7) · 없는 BGM 경로 경고 (P1-8)
# ---------------------------------------------------------------------------
def _zeus_script():
    return StoryScript.from_json(EXAMPLE)


def _dry_options(tmp: str) -> BuildOptions:
    return BuildOptions(dry_run=True, out_dir=Path(tmp) / "out", work_dir=Path(tmp) / "work", log=lambda *_: None)


class RendererSelectionTests(unittest.TestCase):
    def test_visual_renderer_decides_which_renderer_is_created(self) -> None:
        """``visual_renderer`` 가 있으면 ``renderer.name`` 이 아니라 그 이름으로 렌더러를 만든다."""
        from src.providers.renderer.base import RendererError

        profile = tiny_profile(replace(load_profile("default"), visual_renderer="video_api"))
        self.assertEqual(profile.renderer.name, "simple_card")
        self.assertEqual(profile.renderer_name, "video_api")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RendererError) as ctx:
                build_language(_zeus_script(), profile, "ko", options=_dry_options(tmp))
        self.assertIn("video_api", str(ctx.exception))

    def test_visual_renderer_name_is_used_and_reported(self) -> None:
        profile = tiny_profile(replace(load_profile("default"), visual_renderer="clip_kenburns"))
        with tempfile.TemporaryDirectory() as tmp:
            result = build_language(_zeus_script(), profile, "ko", options=_dry_options(tmp))
        joined = " ".join(result.warnings)
        self.assertIn("visual_renderer 'clip_kenburns'", joined)
        self.assertIn("renderer.name 'simple_card'", joined)

    def test_matching_renderer_name_adds_no_warning(self) -> None:
        profile = tiny_profile(replace(load_profile("default"), visual_renderer="simple_card"))
        with tempfile.TemporaryDirectory() as tmp:
            result = build_language(_zeus_script(), profile, "ko", options=_dry_options(tmp))
        self.assertNotIn("visual_renderer", " ".join(result.warnings))

    def test_injected_renderer_is_not_overridden_by_profile(self) -> None:
        from src.providers.renderer import create_renderer

        profile = tiny_profile(replace(load_profile("default"), visual_renderer="clip_kenburns"))
        injected = create_renderer("simple_card", profile.renderer)
        with tempfile.TemporaryDirectory() as tmp:
            result = build_language(
                _zeus_script(), profile, "ko", renderer=injected, options=_dry_options(tmp)
            )
        self.assertNotIn("visual_renderer", " ".join(result.warnings))


class BgmResolutionTests(unittest.TestCase):
    def test_missing_script_bgm_warns_instead_of_silence(self) -> None:
        raw = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        raw["bgm"] = {"ko": "no-such-folder/no-such-bgm.mp3"}
        script = StoryScript.from_dict(raw)
        profile = tiny_profile(load_profile("default"))
        with tempfile.TemporaryDirectory() as tmp:
            result = build_language(script, profile, "ko", options=_dry_options(tmp))
        joined = " ".join(result.warnings)
        self.assertIn("BGM 파일을 찾지 못해 넣지 않았습니다: no-such-folder/no-such-bgm.mp3", joined)

    def test_missing_requested_bgm_warns_with_that_path(self) -> None:
        profile = tiny_profile(load_profile("default"))
        with tempfile.TemporaryDirectory() as tmp:
            options = replace(_dry_options(tmp), bgm=Path("/no/such/theme.mp3"))
            result = build_language(_zeus_script(), profile, "ko", options=options)
        self.assertIn("/no/such/theme.mp3", " ".join(result.warnings))

    def test_existing_bgm_is_passed_through(self) -> None:
        profile = tiny_profile(load_profile("default"))
        with tempfile.TemporaryDirectory() as tmp:
            bgm = Path(tmp) / "theme.mp3"
            bgm.write_bytes(b"\x00")
            options = replace(_dry_options(tmp), bgm=bgm)
            result = build_language(_zeus_script(), profile, "ko", options=options)
        self.assertNotIn("BGM 파일을 찾지 못해", " ".join(result.warnings))

    def test_cli_rejects_missing_bgm_before_render(self) -> None:
        from src.cli import _cmd_build, build_parser

        args = build_parser().parse_args(
            ["build", "--script", str(EXAMPLE), "--dry-run", "--bgm", "/no/such/bgm.mp3"]
        )
        self.assertEqual(_cmd_build(args), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class PlanPaletteRenderTests(unittest.TestCase):
    """P2-3: story.json 의 meta.control_room.plan 팔레트가 렌더러 요청까지 간다."""

    class _CaptureRenderer:
        name = "capture"

        def __init__(self, still: Path) -> None:
            self.still = still
            self.requests: list = []

        def prepare(self, requests) -> None:
            self.requests = list(requests)

        def render(self, request):
            return SceneRender(
                scene_id=request.scene.id,
                lang=request.lang,
                duration_s=request.duration_s,
                still_path=self.still,
                renderer=self.name,
            )

    class _NullComposer:
        name = "null"

        def compose(self, renders, tracks, cues, out_path, **kwargs):
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(b"rendered")
            return ComposeArtifacts(output_path=Path(out_path))

    def test_plan_palette_reaches_render_request(self) -> None:
        plan_colors = {"page": "#101820", "ink": "#fefefe"}
        script = StoryScript.from_dict(
            {
                "title": "팔레트 테스트",
                "scenes": [{"narration": "한 장면만 있는 대본."}],
                "meta": {"control_room": {"plan": {"palette": {"name": "deep", "colors": plan_colors}}}},
            }
        )
        profile = tiny_profile(load_profile("myth_papercraft"))
        with tempfile.TemporaryDirectory() as tmp:
            still = Path(tmp) / "still.png"
            still.write_bytes(b"\x89PNG\r\n\x1a\n")
            renderer = self._CaptureRenderer(still)
            result = build_language(
                script,
                profile,
                "ko",
                tts=create_tts("silent"),
                renderer=renderer,
                composer=self._NullComposer(),
                options=BuildOptions(
                    work_dir=Path(tmp) / "build", out_dir=Path(tmp) / "output", log=lambda _m: None
                ),
            )
        self.assertTrue(renderer.requests, "렌더 요청이 만들어지지 않았습니다")
        request = renderer.requests[0]
        self.assertEqual(request.palette["page"], plan_colors["page"])
        self.assertEqual(request.palette["ink"], plan_colors["ink"])
        self.assertIn("계획서 팔레트 'deep' 를 렌더에 적용했습니다", "\n".join(result.warnings))


class FailingBuildTests(unittest.TestCase):
    """실패한 빌드가 반쪽 중간물을 남기지 않는가 (P1-4)."""

    class _ExplodingRenderer:
        name = "exploding"

        def prepare(self, requests):
            raise RuntimeError("렌더 엔진이 멈췄습니다")

        def render(self, request):  # pragma: no cover - prepare 에서 먼저 실패
            raise AssertionError("render 가 불리면 안 됩니다")

    class _StaticRenderer:
        name = "static"

        def __init__(self, still: Path) -> None:
            self.still = still

        def prepare(self, requests) -> None:
            return None

        def render(self, request):
            return SceneRender(
                scene_id=request.scene.id,
                lang=request.lang,
                duration_s=request.duration_s,
                still_path=self.still,
                renderer=self.name,
            )

    class _ExplodingComposer:
        name = "exploding"

        def __init__(self, payload: bytes | None = b"") -> None:
            self.payload = payload

        def compose(self, renders, tracks, cues, out_path, **kwargs):
            if self.payload is not None:
                Path(out_path).parent.mkdir(parents=True, exist_ok=True)
                Path(out_path).write_bytes(self.payload)
            raise RuntimeError("합성 실패")

    def _script(self):
        return StoryScript.from_dict(
            {"title": "실패 정리", "scenes": [{"narration": "한 장면만 있는 대본."}]}
        )

    def test_failed_build_removes_its_work_dir(self) -> None:
        profile = tiny_profile(load_profile("myth_papercraft"))
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "build" / "job_fail"
            out_dir = Path(tmp) / "output"
            with self.assertRaises(RuntimeError):
                build_language(
                    self._script(),
                    profile,
                    "ko",
                    tts=create_tts("silent"),
                    renderer=self._ExplodingRenderer(),
                    options=BuildOptions(work_dir=work_dir, out_dir=out_dir, log=lambda _m: None),
                )
            self.assertFalse(work_dir.exists(), "실패한 빌드의 중간물이 남았습니다")

    def test_failed_compose_removes_half_written_output(self) -> None:
        profile = tiny_profile(load_profile("myth_papercraft"))
        with tempfile.TemporaryDirectory() as tmp:
            still = Path(tmp) / "still.png"
            still.write_bytes(b"\x89PNG\r\n\x1a\n")
            out_dir = Path(tmp) / "output"
            with self.assertRaises(RuntimeError):
                build_language(
                    self._script(),
                    profile,
                    "ko",
                    tts=create_tts("silent"),
                    renderer=self._StaticRenderer(still),
                    composer=self._ExplodingComposer(b""),
                    options=BuildOptions(
                        work_dir=Path(tmp) / "build" / "job_half", out_dir=out_dir, log=lambda _m: None
                    ),
                )
            output = out_dir / "output_ko.mp4"  # 프로필 파일명 규칙
            self.assertFalse(output.exists(), "0바이트 반쪽 산출물이 남았습니다")

    def test_failed_compose_keeps_a_previous_good_output(self) -> None:
        profile = tiny_profile(load_profile("myth_papercraft"))
        with tempfile.TemporaryDirectory() as tmp:
            still = Path(tmp) / "still.png"
            still.write_bytes(b"\x89PNG\r\n\x1a\n")
            out_dir = Path(tmp) / "output"
            out_dir.mkdir(parents=True)
            output = out_dir / "output_ko.mp4"
            output.write_bytes(b"previously-good-video")
            with self.assertRaises(RuntimeError):
                build_language(
                    self._script(),
                    profile,
                    "ko",
                    tts=create_tts("silent"),
                    renderer=self._StaticRenderer(still),
                    composer=self._ExplodingComposer(None),  # 이번엔 쓰지도 않고 실패
                    options=BuildOptions(
                        work_dir=Path(tmp) / "build" / "job_keep", out_dir=out_dir, log=lambda _m: None
                    ),
                )
            self.assertEqual(output.read_bytes(), b"previously-good-video")
