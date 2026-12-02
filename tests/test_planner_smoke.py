"""1단계 대본 플래너 스모크 테스트.

검사 범위
--------
* `presets/myth_palettes.yaml` — 세 프리셋의 색 역할·조명·BGM 톤·장면 부품이 브리프대로 있는지
* `RulePlanner` — 5~6컷 구조, ko/en 대본, 컷별 camera/lighting/papercraft_elements, 결정성
* `validate_plan` — 깨진 계획서를 잡아내는지
* `examples/cthulhu_sample.json` — 샘플이 규격에 맞고 같은 시드로 재현되는지
* `OpenAICompatiblePlanner` — 키가 없을 때 친절한 예외, 주입한 transport 로 응답 파싱
* CLI — 팔레트/플래너 목록, JSON 저장

실행::

    python -m pytest -q
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.planner import (  # noqa: E402
    PLANNERS,
    PLAN_SCHEMA,
    OpenAICompatiblePlanner,
    PaletteError,
    PlanError,
    PlannerConfigError,
    RulePlanner,
    create_planner,
    get_palette,
    load_palettes,
    palette_names,
    planner_names,
    resolve_palette,
)
from src.planner import base as planner_base  # noqa: E402
from src.planner import prompts, templates  # noqa: E402
from src.planner.__main__ import main as cli_main  # noqa: E402
from src.planner.palette import REQUIRED_COLORS, REQUIRED_LIGHT_KEYS  # noqa: E402

EXAMPLE = ROOT / "examples" / "cthulhu_sample.json"
PRESETS = ROOT / "presets" / "myth_palettes.yaml"
HEX_KEYS = ("key", "fill", "leak", "haze")
DEPTH_NAMES = {"foreground", "near", "mid", "far", "sky"}


def _all_narration(plan: dict) -> str:
    return " ".join(
        text for scene in plan["scenes"] for text in scene["narration"].values()
    )


# ---------------------------------------------------------------------------
class PalettePresetTests(unittest.TestCase):
    def test_three_presets_load_with_all_color_roles(self) -> None:
        palettes = load_palettes()
        for name in ("greek_olympus", "cthulhu_abyss", "korean_folktale"):
            self.assertIn(name, palettes)
        self.assertEqual(len(palettes), 3, "프리셋은 3종이어야 합니다")
        for name, palette in palettes.items():
            for role in REQUIRED_COLORS:
                self.assertIn(role, palette.colors, f"{name}: {role} 색이 없습니다")
                self.assertRegex(palette.colors[role], r"^#[0-9a-f]{6}$", f"{name}.{role}")
            self.assertNotIn("#ffffff", palette.colors.values())
            self.assertNotIn("#000000", palette.colors.values())
            self.assertTrue(palette.label.get("ko") and palette.label.get("en"), name)
            self.assertTrue(palette.series.get("ko"), name)

    def test_brief_traits(self) -> None:
        """브리프가 지정한 색·질감·BGM 톤이 실제로 들어 있는지."""
        greek = get_palette("greek_olympus")
        greek_swatches = " ".join(greek.localize(swatch["name"], "ko") for swatch in greek.swatches)
        self.assertIn("대리석", greek_swatches)
        self.assertIn("골드", greek_swatches)
        self.assertIn("네이비", greek_swatches)
        self.assertIn("한지", greek.localized("paper.texture", "ko"))
        self.assertIn("하프", greek.bgm_for("ko"))
        self.assertIn("벨", greek.bgm_for("ko"))
        self.assertIn("harp", greek.bgm["instruments"])
        self.assertIn("tubular_bell", greek.bgm["instruments"])

        cthulhu = get_palette("cthulhu_abyss")
        cthulhu_swatches = " ".join(cthulhu.localize(swatch["name"], "ko") for swatch in cthulhu.swatches)
        self.assertIn("청록", cthulhu_swatches)
        self.assertIn("보라", cthulhu_swatches)
        self.assertIn("양피지", cthulhu_swatches)
        self.assertIn("고서", cthulhu.localized("paper.texture", "ko"))
        self.assertIn("드론", cthulhu.bgm_for("ko"))
        self.assertIn("sub_drone", cthulhu.bgm["instruments"])
        self.assertIn("paper_crackle", cthulhu.bgm["instruments"])

        folktale = get_palette("korean_folktale")
        folktale_swatches = " ".join(folktale.localize(swatch["name"], "ko") for swatch in folktale.swatches)
        self.assertIn("한지", folktale_swatches)
        self.assertIn("먹", folktale_swatches)
        self.assertIn("단청", folktale_swatches)
        self.assertIn("한지", folktale.localized("paper.texture", "ko"))
        self.assertIn("장구", folktale.bgm_for("ko"))
        self.assertIn("피리", folktale.bgm_for("ko"))
        self.assertIn("janggu", folktale.bgm["instruments"])
        self.assertIn("piri", folktale.bgm["instruments"])

    def test_lights_scene_parts_motifs(self) -> None:
        for name, palette in load_palettes().items():
            self.assertTrue(palette.lights, f"{name}: lights 없음")
            for mood, light in palette.lights.items():
                for key in REQUIRED_LIGHT_KEYS:
                    self.assertRegex(light[key], r"^#[0-9a-f]{6}$", f"{name}.{mood}.{key}")
            for group in ("sky", "far", "mid", "near", "props"):
                self.assertTrue(palette.parts(group), f"{name}: scene_parts.{group} 없음")
            self.assertTrue(palette.motifs, f"{name}: motifs 없음")
            self.assertTrue(palette.keywords, f"{name}: keywords 없음")
            self.assertGreater(palette.bgm.get("tempo_bpm") or 0, 0, name)
            self.assertTrue(palette.sfx, f"{name}: sfx 없음")

    def test_mood_falls_back_to_available_light(self) -> None:
        palette = get_palette("korean_folktale")
        light = palette.light("aquatic")  # 이 팔레트에 없는 무드
        self.assertEqual(set(light), set(REQUIRED_LIGHT_KEYS))
        self.assertIn(palette.light_name("aquatic"), palette.lights)

    def test_keyword_resolution(self) -> None:
        cases = {
            "크툴루가 잠든 심해 도시": "cthulhu_abyss",
            "제우스와 아테나의 예언": "greek_olympus",
            "도깨비와 약속한 나무꾼": "korean_folktale",
            "A sunken city of Cthulhu": "cthulhu_abyss",
        }
        for idea, expected in cases.items():
            palette, warnings = resolve_palette(idea)
            self.assertEqual(palette.name, expected, idea)
            self.assertEqual(warnings, [])

    def test_unknown_genre_uses_default_with_warning(self) -> None:
        palette, warnings = resolve_palette("아무 키워드도 없는 이야기")
        self.assertEqual(palette.name, "greek_olympus")
        self.assertTrue(any("기본 팔레트" in warning for warning in warnings))

    def test_unknown_palette_name_lists_available(self) -> None:
        with self.assertRaises(PaletteError) as caught:
            get_palette("nope")
        self.assertIn("greek_olympus", str(caught.exception))

    def test_preset_file_exists_and_is_valid_yaml(self) -> None:
        self.assertTrue(PRESETS.exists())
        self.assertEqual(palette_names(), ["greek_olympus", "cthulhu_abyss", "korean_folktale"])


# ---------------------------------------------------------------------------
class RulePlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.plan = RulePlanner(seed=7).generate_plan("제우스의 마지막 예언")

    def test_plan_envelope(self) -> None:
        plan = self.plan
        self.assertEqual(plan["schema"], PLAN_SCHEMA)
        self.assertEqual(plan["meta"]["planner"], "rule")
        self.assertEqual(plan["meta"]["palette"], "greek_olympus")
        self.assertEqual(plan["languages"], ["ko", "en"])
        self.assertEqual(plan["default_lang"], "ko")
        for lang in ("ko", "en"):
            self.assertTrue(plan["title"][lang].strip())
        self.assertIn("ko", plan["audio"]["bgm"])
        self.assertEqual(plan["audio"]["preset"], "greek_olympus")
        self.assertIn("하프", plan["audio"]["bgm"]["ko"])
        self.assertEqual(plan["palette"]["name"], "greek_olympus")
        self.assertEqual(plan["palette"]["colors"], get_palette("greek_olympus").colors)
        json.dumps(plan, ensure_ascii=False)  # 직렬화 가능

    def test_six_scene_structure_and_timing(self) -> None:
        scenes = self.plan["scenes"]
        self.assertEqual(len(scenes), 6)
        self.assertEqual(
            [scene["role"] for scene in scenes],
            ["hook", "setup", "rise", "turn", "climax", "resolve"],
        )
        self.assertEqual(len({scene["id"] for scene in scenes}), len(scenes))
        self.assertEqual(scenes[0]["id"], "scene_01")

        cursor = 0.0
        for scene in scenes:
            start, end = scene["time_range_s"]
            self.assertAlmostEqual(start, cursor, places=1)
            self.assertGreater(end, start)
            self.assertAlmostEqual(end - start, scene["duration_hint_s"], places=1)
            cursor = end
        self.assertAlmostEqual(cursor, self.plan["meta"]["duration_s"], places=1)
        self.assertEqual(self.plan["meta"]["beats"], [scene["role"] for scene in scenes])

    def test_multilingual_narration_and_heading(self) -> None:
        for scene in self.plan["scenes"]:
            for lang in ("ko", "en"):
                self.assertTrue(scene["narration"][lang].strip(), scene["id"])
                self.assertTrue(scene["heading"][lang].strip(), scene["id"])
            self.assertTrue(scene["visual"]["ko"].strip())
            self.assertTrue(scene["visual"]["en"].strip())
        joined = _all_narration(self.plan)
        self.assertNotIn("{subject}", joined)
        self.assertNotIn("{motif}", joined)
        self.assertNotIn("  ", joined.replace("\n", " "))

    def test_direction_fields(self) -> None:
        for scene in self.plan["scenes"]:
            camera = scene["camera"]
            self.assertIn(camera["move"], templates.CAMERA_MOVES, scene["id"])
            self.assertTrue(camera["describe"]["ko"] and camera["describe"]["en"])
            lighting = scene["lighting"]
            self.assertIn(lighting["preset"], get_palette("greek_olympus").lights)
            for key in HEX_KEYS:
                self.assertRegex(lighting[key], r"^#[0-9a-f]{6}$")
            elements = scene["papercraft_elements"]
            self.assertGreaterEqual(len(elements), 3, scene["id"])
            self.assertLessEqual(len(elements), 8, scene["id"])
            for element in elements:
                self.assertTrue(element["name"]["ko"] and element["name"]["en"])
                self.assertIn(element["depth"], DEPTH_NAMES)
                self.assertIn(element["layer"], {1, 2, 3, 4, 5})
                self.assertTrue(element["material"] and element["motion"])
            self.assertIn(scene["transition"], templates.TRANSITIONS)
            self.assertTrue(scene["mood"])

    def test_hook_is_short_and_scenes_fit_speech(self) -> None:
        hook = self.plan["scenes"][0]
        self.assertLessEqual(hook["duration_hint_s"], 4.2)
        for scene in self.plan["scenes"]:
            for lang in ("ko", "en"):
                estimate = planner_base.estimate_speech_s(scene["narration"][lang], lang)
                self.assertLessEqual(
                    estimate,
                    scene["duration_hint_s"] + 0.5,
                    f"{scene['id']}/{lang}: 나레이션 {estimate:.1f}s > 장면 {scene['duration_hint_s']}s",
                )
        self.assertFalse([w for w in self.plan["warnings"] if "깁니다" in w], self.plan["warnings"])

    def test_english_sentences_start_capitalized(self) -> None:
        """주제어·모티프를 문장 첫머리에 끼울 때 소문자로 시작하지 않는지."""
        import re as _re

        plans = [
            self.plan,
            RulePlanner(seed=3).generate_plan("흥부와 놀부"),
            RulePlanner(seed=5).generate_plan("The last prophecy of Zeus"),
        ]
        for plan in plans:
            for scene in plan["scenes"]:
                english = scene["narration"]["en"]
                self.assertEqual(english[:1], english[:1].upper(), f"{scene['id']}: {english!r}")
                for sentence in _re.split(r"(?<=[.!?])\s+", english):
                    if sentence:
                        self.assertEqual(
                            sentence[:1], sentence[:1].upper(),
                            f"{scene['id']}: 문장 첫머리 소문자 {sentence!r}",
                        )

    def test_deterministic_seed(self) -> None:
        again = RulePlanner(seed=7).generate_plan("제우스의 마지막 예언")
        self.assertEqual(json.dumps(self.plan, ensure_ascii=False), json.dumps(again, ensure_ascii=False))
        variants = {
            json.dumps(
                RulePlanner(seed=seed).generate_plan("제우스의 마지막 예언")["scenes"][1]["narration"],
                ensure_ascii=False,
            )
            for seed in range(0, 8)
        }
        self.assertGreater(len(variants), 1, "시드가 달라도 문장이 같습니다")

    def test_profile_options(self) -> None:
        plan = RulePlanner(seed=3).generate_plan(
            "도깨비와 약속한 나무꾼",
            {"scenes": 5, "duration_s": 30, "palette": "korean_folktale", "cta": "구독과 좋아요."},
        )
        self.assertEqual(len(plan["scenes"]), 5)
        self.assertEqual([s["role"] for s in plan["scenes"]], ["hook", "setup", "rise", "climax", "resolve"])
        self.assertAlmostEqual(plan["meta"]["duration_s"], 30, delta=8)
        self.assertEqual(plan["palette"]["name"], "korean_folktale")
        self.assertIn("구독과 좋아요", plan["scenes"][-1]["narration"]["ko"])

    def test_default_language_can_be_english(self) -> None:
        plan = RulePlanner(seed=1).generate_plan(
            "The last prophecy of Zeus", {"default_lang": "en"}
        )
        self.assertEqual(plan["default_lang"], "en")
        self.assertEqual(plan["languages"][0], "en")
        self.assertIn("ko", plan["title"])

    def test_unsupported_language_falls_back_with_warning(self) -> None:
        plan = RulePlanner(seed=1).generate_plan("제우스의 예언", languages=["ko", "en", "ja"])
        self.assertIn("ja", plan["languages"])
        self.assertTrue(plan["scenes"][0]["narration"]["ja"].strip())
        self.assertTrue(any("ja" in warning for warning in plan["warnings"]))

    def test_empty_idea_raises(self) -> None:
        with self.assertRaises(PlanError):
            RulePlanner().generate_plan("   ")

    def test_bad_scene_count_raises(self) -> None:
        with self.assertRaises(PlanError):
            RulePlanner().generate_plan("제우스", {"scenes": 7})

    def test_generated_plan_is_validated_cleanly(self) -> None:
        warnings = planner_base.validate_plan(self.plan, ["ko", "en"])
        self.assertFalse([w for w in warnings if "없습니다" in w or "#rrggbb" in w], warnings)

    def test_registry(self) -> None:
        self.assertEqual(planner_names(), ["rule", "openai"])
        self.assertIsInstance(create_planner("rule"), RulePlanner)
        self.assertIsInstance(create_planner(), RulePlanner)
        self.assertIsInstance(create_planner("openai"), OpenAICompatiblePlanner)
        with self.assertRaises(PlanError):
            create_planner("nope")


# ---------------------------------------------------------------------------
class ValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = RulePlanner(seed=7).generate_plan("제우스의 마지막 예언")

    def _broken(self, mutate) -> dict:
        plan = json.loads(json.dumps(self.plan))
        mutate(plan)
        return plan

    def test_missing_narration_language(self) -> None:
        plan = self._broken(lambda data: data["scenes"][0]["narration"].pop("en"))
        with self.assertRaises(PlanError) as caught:
            planner_base.validate_plan(plan, ["ko", "en"])
        self.assertIn("en", str(caught.exception))

    def test_unknown_camera_move(self) -> None:
        plan = self._broken(lambda data: data["scenes"][2]["camera"].update({"move": "warp_zoom"}))
        with self.assertRaises(PlanError):
            planner_base.validate_plan(plan, ["ko", "en"])

    def test_missing_elements(self) -> None:
        plan = self._broken(lambda data: data["scenes"][1].update({"papercraft_elements": []}))
        with self.assertRaises(PlanError):
            planner_base.validate_plan(plan, ["ko", "en"])

    def test_duplicate_scene_id(self) -> None:
        plan = self._broken(lambda data: data["scenes"][1].update({"id": data["scenes"][0]["id"]}))
        with self.assertRaises(PlanError):
            planner_base.validate_plan(plan, ["ko", "en"])

    def test_non_strict_collects_instead_of_raising(self) -> None:
        plan = self._broken(lambda data: data["scenes"][0]["narration"].pop("en"))
        problems = planner_base.validate_plan(plan, ["ko", "en"], strict=False)
        self.assertTrue(any("en" in problem for problem in problems))


# ---------------------------------------------------------------------------
class ExampleTests(unittest.TestCase):
    def test_example_exists_and_loads(self) -> None:
        self.assertTrue(EXAMPLE.exists(), "examples/cthulhu_sample.json 이 없습니다")
        plan = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.assertEqual(plan["schema"], PLAN_SCHEMA)
        self.assertEqual(plan["palette"]["name"], "cthulhu_abyss")
        self.assertEqual(len(plan["scenes"]), 6)
        self.assertEqual(plan["meta"]["planner"], "rule")
        for scene in plan["scenes"]:
            self.assertIn("ko", scene["narration"])
            self.assertIn("en", scene["narration"])
            self.assertIn(scene["camera"]["move"], templates.CAMERA_MOVES)
            self.assertTrue(scene["papercraft_elements"])
            self.assertRegex(scene["lighting"]["key"], r"^#[0-9a-f]{6}$")

    def test_example_mentions_cthulhu_in_korean_and_title(self) -> None:
        plan = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.assertIn("크툴루", plan["title"]["ko"])
        self.assertIn("Cthulhu", plan["title"]["en"])
        self.assertIn("Cthulhu", _all_narration(plan))

    def test_example_is_reproducible_from_meta(self) -> None:
        plan = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        meta = plan["meta"]
        replay = RulePlanner(
            seed=meta["seed"],
            palette=meta["palette"],
            scene_count=meta["scene_count"],
            duration_s=meta["target_duration_s"],
        ).generate_plan(meta["idea"])
        self.assertEqual(
            [scene["narration"] for scene in replay["scenes"]],
            [scene["narration"] for scene in plan["scenes"]],
        )
        self.assertEqual(
            [scene["camera"]["move"] for scene in replay["scenes"]],
            [scene["camera"]["move"] for scene in plan["scenes"]],
        )
        self.assertEqual(replay["title"], plan["title"])

    def test_example_is_storyscript_compatible(self) -> None:
        try:
            from src.models import StoryScript  # 1차 뼈대 PR 과 합쳐진 뒤에만 존재
        except ImportError:
            self.skipTest("src.models 가 아직 없습니다(뼈대 PR 미병합)")
        plan = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        script = StoryScript.from_dict(plan)
        self.assertEqual(len(script.scenes), 6)
        self.assertEqual(script.languages, ["ko", "en"])
        for scene in script.scenes:
            self.assertTrue(scene.narration["ko"])
            self.assertIn("camera", scene.extras)
            self.assertIn("papercraft_elements", scene.extras)


# ---------------------------------------------------------------------------
FAKE_PLAN = {
    "slug": "fake-llm-plan",
    "title": {"ko": "가짜 신화", "en": "A Fake Myth"},
    "palette": "greek_olympus",
    "scenes": [
        {
            "id": f"scene_{index + 1:02d}",
            "role": role,
            "heading": {"ko": f"장면 {index + 1}", "en": f"Scene {index + 1}"},
            "narration": {"ko": f"{index + 1}번째 장면입니다.", "en": f"Scene number {index + 1}."},
            "camera": {"move": "slow_push_in"},
            "papercraft_elements": [
                {"name": {"ko": "달", "en": "moon"}, "depth": "sky", "layer": 5, "material": "hanji", "motion": "drift"},
                {"name": {"ko": "기둥", "en": "column"}, "depth": "mid", "layer": 3, "material": "card", "motion": "none"},
                {"name": {"ko": "인물", "en": "figure"}, "depth": "near", "layer": 2, "material": "card", "motion": "sway"},
            ],
        }
        for index, role in enumerate(templates.BEAT_ROLES_6)
    ],
}


class OpenAICompatiblePlannerTests(unittest.TestCase):
    def test_missing_config_raises_helpful_error(self) -> None:
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}, clear=False):
            planner = OpenAICompatiblePlanner()
            self.assertFalse(planner.available)
            with self.assertRaises(PlannerConfigError) as caught:
                planner.generate_plan("제우스의 마지막 예언")
        message = str(caught.exception)
        self.assertIn("OPENAI_API_KEY", message)
        self.assertIn("rule", message)

    def test_local_base_url_needs_no_key(self) -> None:
        planner = OpenAICompatiblePlanner(
            api_key="",
            base_url="http://localhost:11434/v1",
            model="llama3.1",
        )
        self.assertTrue(planner.available)
        self.assertTrue(planner.is_local)
        self.assertEqual(planner.model, "llama3.1")

    def test_payload_and_response_parsing(self) -> None:
        seen: dict = {}

        def transport(url: str, headers: dict, body: bytes, timeout: float) -> str:
            seen["url"] = url
            seen["payload"] = json.loads(body.decode("utf-8"))
            content = json.dumps(FAKE_PLAN, ensure_ascii=False)
            return json.dumps({"choices": [{"message": {"content": content}}]})

        planner = OpenAICompatiblePlanner(api_key="sk-test", transport=transport, retries=0)
        plan = planner.generate_plan("제우스의 마지막 예언")
        self.assertTrue(seen["url"].endswith("/chat/completions"))
        self.assertEqual(seen["payload"]["model"], "gpt-4o-mini")
        self.assertEqual(seen["payload"]["messages"][0]["role"], "system")
        self.assertIn("papercraft_elements", seen["payload"]["messages"][0]["content"])
        self.assertEqual(plan["meta"]["planner"], "openai")
        self.assertEqual(len(plan["scenes"]), 6)
        self.assertEqual(plan["scenes"][0]["narration"]["ko"], "1번째 장면입니다.")
        # LLM 이 빠뜨린 lighting 은 팔레트의 해당 무드 값으로 채워진다.
        mood = plan["scenes"][0]["mood"]
        self.assertEqual(plan["scenes"][0]["lighting"]["key"], get_palette("greek_olympus").light(mood)["key"])
        self.assertTrue(plan["scenes"][0]["visual"]["ko"])

    def test_fenced_json_is_accepted(self) -> None:
        fenced = "```json\n" + json.dumps(FAKE_PLAN, ensure_ascii=False) + "\n```"
        parsed = OpenAICompatiblePlanner._parse_json(
            json.dumps({"choices": [{"message": {"content": fenced}}]})
        )
        self.assertEqual(parsed["slug"], "fake-llm-plan")

    def test_broken_json_raises_plan_error(self) -> None:
        planner = OpenAICompatiblePlanner(
            api_key="sk-test",
            transport=lambda url, headers, body, timeout: "설명만 있고 JSON 은 없습니다",
            retries=0,
        )
        with self.assertRaises(PlanError):
            planner.generate_plan("제우스의 마지막 예언")

    def test_cta_is_appended_to_last_scene(self) -> None:
        data = json.loads(json.dumps(FAKE_PLAN))
        data["cta"] = {"ko": "팔로우!", "en": "Follow!"}
        planner = OpenAICompatiblePlanner(
            api_key="sk-test",
            transport=lambda url, headers, body, timeout: json.dumps(
                {"choices": [{"message": {"content": json.dumps(data, ensure_ascii=False)}}]}
            ),
            retries=0,
        )
        plan = planner.generate_plan("제우스의 마지막 예언")
        self.assertIn("팔로우!", plan["scenes"][-1]["narration"]["ko"])
        self.assertIn("Follow!", plan["scenes"][-1]["narration"]["en"])

    def test_prompts_include_required_contract(self) -> None:
        palette = get_palette("cthulhu_abyss")
        messages = prompts.build_messages("크툴루가 잠든 심해 도시", palette=palette, languages=["ko", "en"])
        system = messages[0]["content"]
        user = messages[1]["content"]
        for token in ("papercraft_elements", "camera.move", "lighting", "9:16", "JSON"):
            self.assertIn(token, system)
        self.assertIn(palette.colors["subject"], system)
        self.assertIn("크툴루가 잠든 심해 도시", user)
        for role in templates.BEAT_ROLES_6:
            self.assertIn(role, user)
        self.assertIn("slow_push_in", system)


# ---------------------------------------------------------------------------
class CliTests(unittest.TestCase):
    def test_list_palettes(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = cli_main(["--list-palettes"])
        self.assertEqual(code, 0)
        output = buffer.getvalue()
        for name in palette_names():
            self.assertIn(name, output)

    def test_list_planners(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = cli_main(["--list-planners"])
        self.assertEqual(code, 0)
        self.assertIn("rule", buffer.getvalue())
        self.assertIn("openai", buffer.getvalue())

    def test_generate_to_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "plan.json"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = cli_main(
                    [
                        "도깨비와 약속한 나무꾼",
                        "--palette",
                        "korean_folktale",
                        "--scenes",
                        "5",
                        "--seed",
                        "2",
                        "--out",
                        str(out),
                    ]
                )
            self.assertEqual(code, 0)
            self.assertTrue(out.exists())
            plan = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(len(plan["scenes"]), 5)
            self.assertIn("저장", buffer.getvalue())

    def test_missing_idea_shows_help(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = cli_main([])
        self.assertEqual(code, 2)
        self.assertIn("usage:", buffer.getvalue().lower())

    def test_bad_profile_returns_error(self) -> None:
        buffer, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(buffer), mock.patch("sys.stderr", errors):
            code = cli_main(["제우스", "--profile", "{not json"])
        self.assertEqual(code, 1)
        self.assertIn("오류", errors.getvalue())


# ---------------------------------------------------------------------------
class HelperTests(unittest.TestCase):
    def test_estimate_speech_s(self) -> None:
        short = planner_base.estimate_speech_s("바다는 기록을 젖은 채로 둔다.", "ko")
        self.assertGreater(short, 2.0)
        self.assertLess(short, 4.0)
        english = planner_base.estimate_speech_s("The sea keeps its records wet.", "en")
        self.assertGreater(english, 2.0)
        self.assertLess(english, 3.5)
        self.assertEqual(planner_base.estimate_speech_s("", "ko"), 0.0)

    def test_short_subject_keeps_the_tail(self) -> None:
        shortened = planner_base.short_subject("바다 밑에서 잠든 크툴루의 도시", "ko", limit=12)
        self.assertLessEqual(len(shortened), 12)
        self.assertIn("도시", shortened)

    def test_localized_subject_translates_known_names(self) -> None:
        subject = planner_base.localized_subject(
            "제우스의 마지막 예언", "en", {"en": "a name"}, []
        )
        self.assertEqual(subject, "Zeus")

    def test_localized_subject_falls_back_with_warning(self) -> None:
        warnings: list[str] = []
        subject = planner_base.localized_subject("완전히 새로운 것", "en", {"en": "a name the gods refuse"}, warnings)
        self.assertEqual(subject, "a name the gods refuse")
        self.assertTrue(warnings)

    def test_slugify(self) -> None:
        self.assertEqual(planner_base.slugify("A Record: Wet!"), "a-record-wet")
        self.assertEqual(planner_base.slugify(""), "shorts-plan")

    def test_build_title_capitalizes_and_strips_article(self) -> None:
        template = templates.TEMPLATES["folktale"]
        title = planner_base.build_title("도깨비와 약속한 나무꾼", template, ["ko", "en"], "ko")
        self.assertTrue(title["en"].startswith("Dokkaebi"))
        self.assertNotIn("  ", title["en"])


# ---------------------------------------------------------------------------
class PlanProseQualityTests(unittest.TestCase):
    """P2-4: 템플릿 접합 문장이 납품 가능한지(조사·CTA·빈 자리표시자)."""

    def test_josa_follows_batchim(self) -> None:
        from src.planner.text import josa

        self.assertEqual(josa("보름달"), "이")
        self.assertEqual(josa("종이 촉수"), "가")
        self.assertEqual(josa("편지"), "가")
        self.assertEqual(josa("나무꾼"), "이")
        self.assertEqual(josa("보름달", "은/는"), "은")
        self.assertEqual(josa("종이 촉수", "을/를"), "를")
        self.assertEqual(josa("사과", "과/와"), "와")
        self.assertEqual(josa(""), "가")
        self.assertEqual(josa("Cthulhu"), "가")  # 한글이 아니면 받침 없는 쪽

    def test_generated_prose_has_no_template_artifacts(self) -> None:
        import re as _re

        for palette in ("greek_olympus", "cthulhu_abyss", "korean_folktale"):
            for seed in (0, 3):
                plan = create_planner("rule", palette=palette, seed=seed).generate_plan(
                    "도깨비와 약속한 나무꾼" if palette == "korean_folktale" else "크툴루의 귀환",
                    {"scenes": 6},
                )
                for scene in plan["scenes"]:
                    for lang in ("ko", "en"):
                        text = scene["narration"][lang]
                        self.assertNotIn("{", text, f"{palette}/{seed}/{lang}: {text}")
                        self.assertNotIn("  ", text)
                        self.assertNotIn("..", text)
                        self.assertFalse(_re.search(r"\s[.,!?]", text), text)
                # 받침 있는 고유어 뒤에 '가' 가 붙는 오접합("보름달가") 금지
                joined = " ".join(scene["narration"]["ko"] for scene in plan["scenes"])
                self.assertNotRegex(joined, r"(달|꾼|신|수|물|불|밤|날|집|숲|왕|님)가\s")

    def test_motif_particle_matches_the_word(self) -> None:
        from src.planner.text import josa

        plan = create_planner("rule", palette="korean_folktale", seed=2).generate_plan(
            "도깨비와 약속한 나무꾼", {"scenes": 6}
        )
        climax = plan["scenes"][-2]["narration"]["ko"]
        motif = plan["meta"]["motif"]["ko"]
        self.assertIn(f"{motif}{josa(motif)}", climax)

    def test_resolve_cta_reads_as_a_sentence(self) -> None:
        plan = create_planner("rule", palette="greek_olympus", seed=0).generate_plan("제우스의 마지막 예언", {"scenes": 6})
        resolve = plan["scenes"][-1]["narration"]["ko"]
        self.assertIn("새 신화는 매주 한 편, 팔로우에서 이어진다.", resolve)
        self.assertNotIn("매주 한 편. 팔로우.", resolve)
        self.assertTrue(resolve.endswith("."), resolve)


# ---------------------------------------------------------------------------
class PlanPaletteRenderTests(unittest.TestCase):
    """P2-3: 계획서 palette 는 렌더 팔레트로, audio 는 경고로."""

    def _plan(self) -> dict:
        return create_planner("rule", palette="cthulhu_abyss", seed=3).generate_plan(
            "크툴루의 귀환", {"scenes": 5}
        )

    def test_plan_palette_is_promoted_over_profile_colors(self) -> None:
        from src.models import PALETTE_ROLES, plan_palette_colors, resolve_render_palette

        plan = self._plan()
        colors = plan_palette_colors(plan)
        self.assertEqual(set(colors), set(PALETTE_ROLES))

        merged, warnings = resolve_render_palette({"page": "#ffffff", "ink": "#000000"}, plan)
        self.assertEqual(merged["page"], colors["page"])
        self.assertEqual(merged["ink"], colors["ink"])
        self.assertEqual(len(warnings), 1)
        self.assertIn("cthulhu_abyss", warnings[0])

        # 같은 색이면 경고를 만들지 않는다(불필요한 노이즈 금지).
        quiet_merged, quiet = resolve_render_palette(colors, plan)
        self.assertEqual(quiet, [])
        self.assertEqual(quiet_merged, colors)
        # 팔레트가 없는 대본은 프로필 색 그대로.
        self.assertEqual(resolve_render_palette({"page": "#ffffff"}, None), ({"page": "#ffffff"}, []))

    def test_plan_json_loaded_as_script_keeps_palette_and_audio(self) -> None:
        from src.models import StoryScript, plan_from_meta

        plan = self._plan()
        script = StoryScript.from_dict(plan)
        block = plan_from_meta(script.meta)
        self.assertIsNotNone(block)
        self.assertEqual(block["palette"]["name"], "cthulhu_abyss")
        self.assertIn("audio", block)

        # 이미 plan 블록이 있으면 그쪽이 우선이다(서버가 저장한 요약을 덮지 않는다).
        script2 = StoryScript.from_dict({**plan, "meta": {"control_room": {"plan": {"palette": {"name": "kept"}}}}})
        self.assertEqual(plan_from_meta(script2.meta)["palette"]["name"], "kept")

        # 문자열 palette(프리셋 이름만)는 팔레트 블록으로 승격하지 않는다.
        script3 = StoryScript.from_dict({"title": "x", "palette": "greek_olympus", "scenes": [{"narration": "한 장면."}]})
        self.assertIsNone(plan_from_meta(script3.meta))

    def test_build_warns_that_plan_palette_is_applied_and_audio_is_descriptive(self) -> None:
        from src.models import StoryScript, plan_audio_note
        from src.pipeline import BuildOptions, build_language
        from src.profile import load_profile
        from src.providers.tts import create_tts

        plan = self._plan()
        audio_note = plan_audio_note(plan)
        self.assertIn("렌더에 넣지 않았습니다", audio_note)
        self.assertIn("BGM", audio_note)
        self.assertEqual(plan_audio_note(None), "")

        script = StoryScript.from_dict({**plan, "meta": {"control_room": {"plan": plan}}})
        with tempfile.TemporaryDirectory() as tmp:
            result = build_language(
                script,
                load_profile("myth_papercraft"),
                "ko",
                tts=create_tts("silent"),
                options=BuildOptions(
                    work_dir=Path(tmp) / "build",
                    out_dir=Path(tmp) / "output",
                    dry_run=True,
                    log=lambda _m: None,
                ),
            )
        text = "\n".join(result.warnings)
        self.assertIn("계획서 팔레트 'cthulhu_abyss' 를 렌더에 적용했습니다", text)
        self.assertIn("계획서 audio 'cthulhu_abyss'", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
