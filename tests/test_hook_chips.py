"""후킹 첫 문장 칩(순수 규칙) 테스트 — 프로필 톤과 직접 주입 경로.

    python -m pytest tests/test_hook_chips.py -q

API 키·네트워크 없이 같은 입력이면 같은 후보가 나오는지를 지킨다.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models import HookChip  # noqa: E402
from src.planner.hooks import (  # noqa: E402
    DEFAULT_TONE,
    HOOK_MAX_CHIPS,
    HOOK_TEXT_MAX_CHARS,
    TONES,
    build_hook_chips,
    generate_hook_chips,
    known_tones,
    normalize_candidates,
    normalize_topic,
    resolve_tone,
)
from src.profile import load_profile  # noqa: E402


def test_every_tone_has_ko_and_en_templates() -> None:
    assert known_tones() == ["epic_story", "hooking_promo", "informative"]
    assert DEFAULT_TONE in TONES
    for tone, languages in TONES.items():
        assert {"ko", "en"} <= set(languages), tone
        for lang, templates in languages.items():
            assert len(templates) >= 3, f"{tone}/{lang} 템플릿이 3개 미만"
            for template in templates:
                assert "{topic}" in template.text and template.pattern


def test_generate_is_deterministic_and_indexed() -> None:
    first = generate_hook_chips("제우스의 예언", "epic_story", 3)
    second = generate_hook_chips("제우스의 예언", "epic_story", 3)
    assert [chip.text for chip in first] == [chip.text for chip in second]
    assert [chip.index for chip in first] == [1, 2, 3]
    assert all("제우스의 예언" in chip.text for chip in first)
    assert all(chip.source == "rule" and chip.tone == "epic_story" for chip in first)
    assert [chip.pattern for chip in first] == ["반전 예고", "시간 압박", "상식 뒤집기"]


def test_count_is_clamped() -> None:
    assert len(generate_hook_chips("주제", "epic_story", 1)) == 1
    # 톤에 준비된 템플릿보다 많이 달라고 해도 있는 만큼만 돌려준다
    assert len(generate_hook_chips("주제", "epic_story", 99)) == len(TONES["epic_story"]["ko"])
    assert HOOK_MAX_CHIPS >= len(TONES["epic_story"]["ko"])
    assert len(generate_hook_chips("주제", "epic_story", "many")) == 3


def test_english_templates() -> None:
    chips = generate_hook_chips("wireless earbuds", "hooking_promo", 2, lang="en")
    assert chips[0].text.startswith("I used wireless earbuds")
    assert chips[0].tone == "hooking_promo"


def test_unknown_tone_and_lang_fall_back_with_warning() -> None:
    tone, known = resolve_tone("dramatic")
    assert (tone, known) == (DEFAULT_TONE, False)
    result = build_hook_chips("주제", tone="dramatic", lang="fr")
    assert result.tone == DEFAULT_TONE and result.known_tone is False
    assert any("모르는 톤" in warning for warning in result.warnings)
    assert any("템플릿이 없어" in warning for warning in result.warnings)
    assert len(result.chips) == 3


def test_topic_normalization_and_placeholder() -> None:
    assert normalize_topic("  보라매   공원 야경.  ") == "보라매 공원 야경"
    chips = generate_hook_chips("", "epic_story", 1)
    assert "이 주제" in chips[0].text


def test_injected_candidates_are_normalized_and_put_first() -> None:
    chips = normalize_candidates(
        [
            "  사람이 쓴 첫 문장.  ",
            {"text": "에이전트 문장", "pattern": "질문형", "reason": "클릭 유도"},
            HookChip(index=9, text="이미 계약인 후보", pattern="반전 예고"),
            "   ",
        ],
        tone="epic_story",
    )
    assert [chip.text for chip in chips] == ["사람이 쓴 첫 문장.", "에이전트 문장", "이미 계약인 후보"]
    assert [chip.index for chip in chips] == [1, 2, 3]
    assert all(chip.source == "injected" for chip in chips)
    assert chips[1].pattern == "질문형" and chips[1].reason == "클릭 유도"
    assert chips[0].pattern == "직접 입력"


def test_long_candidate_is_clipped() -> None:
    long_text = "가" * (HOOK_TEXT_MAX_CHARS + 20)
    chip = normalize_candidates([long_text])[0]
    assert len(chip.text) == HOOK_TEXT_MAX_CHARS
    assert chip.text.endswith("…")


def test_injected_candidates_fill_with_rules_without_duplicates() -> None:
    result = build_hook_chips(
        "무선 이어폰",
        tone="hooking_promo",
        count=3,
        candidates=["무선 이어폰, 2주 써보고 남은 솔직한 후기입니다."],  # 규칙 후보와 같은 문장
    )
    texts = [chip.text for chip in result.chips]
    assert len(texts) == len(set(texts)) == 3  # 같은 문장이 두 번 들어가지 않는다
    assert result.chips[0].source == "injected"  # 주입한 문장은 그대로 첫 칩
    assert result.source == "injected"

    injected = build_hook_chips("무선 이어폰", tone="hooking_promo", candidates=["다른 첫 문장"])
    assert injected.source == "injected" and injected.chips[0].source == "injected"
    assert len(injected.chips) == 3
    assert any("규칙 템플릿으로 채웠습니다" in warning for warning in injected.warnings)


def test_injected_more_than_count_is_trimmed() -> None:
    result = build_hook_chips("주제", count=2, candidates=["하나", "둘", "셋"])
    assert [chip.text for chip in result.chips] == ["하나", "둘"]
    assert result.source == "injected"


def test_profiles_map_to_tones() -> None:
    assert load_profile("myth_papercraft").planner_tone == "epic_story"
    promo = load_profile("product_promo")
    assert promo.planner_tone == "hooking_promo"
    assert promo.planner_tone in TONES
    result = build_hook_chips("보조배터리", tone=promo.planner_tone, profile=promo.profile_id)
    assert result.profile == "product_promo"
    assert all("보조배터리" in chip.text for chip in result.chips)


def test_result_serializes_contract_shape() -> None:
    payload = build_hook_chips("주제", candidates=["직접 문장"]).to_dict()
    assert set(payload) == {"topic", "tone", "profile", "known_tone", "source", "chips", "warnings"}
    assert set(payload["chips"][0]) == {"index", "text", "tone", "pattern", "reason", "source"}
    assert payload["chips"][0]["source"] == "injected"


@pytest.mark.parametrize("count", [0, -3])
def test_zero_or_negative_count_still_returns_one(count: int) -> None:
    assert len(generate_hook_chips("주제", count=count)) == 1
