"""후킹 첫 문장 칩 — 규칙 기반 후보 + 사람/에이전트가 직접 준 후보를 같은 모양으로 다룬다.

설계 원칙(왜 LLM 을 직접 부르지 않는가)
    * 첫 문장 후보는 **API 키 없이** 즉시 나와야 한다. 규칙 템플릿은 프로필 톤만 알면 되고,
      네트워크·과금·한도가 없다(서버·CLI·MCP 어디서든 같은 결과).
    * 더 좋은 문장은 사람이나 외부 에이전트(피클·Hermes 등)가 만들어 ``candidates`` 로 넣는다.
      이 모듈은 그 문장을 검증·정규화해 **같은 ``HookChip`` 계약**으로 돌려준다.
      (엔진을 갈아끼우는 것이 아니라 '입력 경로'를 하나 더 두는 방식)

확장
    * 새 톤: ``TONES`` 에 ``"<tone>": {"ko": (...), "en": (...)}`` 를 추가한다.
    * 새 언어: 각 톤에 언어 키를 추가한다(없으면 ``ko`` 로 폴백 + 경고).
    * 프로필은 ``planner_tone`` 으로 톤을 고른다(``profiles/*.yaml``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping, Sequence

from ..models import HookChip, HookChipResult

#: 템플릿이 없는 톤이면 이 톤으로 대신 만든다.
DEFAULT_TONE = "epic_story"

#: 첫 문장 길이 상한(숏폼 자막 2줄 기준). 넘으면 잘라내고 경고를 남긴다.
HOOK_TEXT_MAX_CHARS = 80

#: 후보 최대 개수(UI 칩 3개가 기본, 넉넉히 6개까지).
HOOK_MAX_CHIPS = 6


@dataclass(frozen=True)
class HookTemplate:
    """규칙 후보 하나 — ``{topic}`` 자리에 주제가 들어간다."""

    pattern: str
    text: str
    reason: str = ""


TONES: dict[str, dict[str, tuple[HookTemplate, ...]]] = {
    "epic_story": {
        "ko": (
            HookTemplate("반전 예고", "아무도 말하지 않은 {topic}의 진실.", "첫 3초에 '빠진 이야기'를 약속합니다."),
            HookTemplate("시간 압박", "{topic}, 30초 안에 정리합니다.", "끝까지 볼 이유(짧은 약속)를 먼저 줍니다."),
            HookTemplate("상식 뒤집기", "당신이 아는 {topic}, 절반만 맞습니다.", "이미 아는 사람도 멈추게 만드는 반전 예고입니다."),
            HookTemplate("질문형", "왜 지금 다시 {topic}일까요?", "질문으로 시청자의 대답을 유도합니다."),
        ),
        "en": (
            HookTemplate("reversal", "The part of {topic} nobody tells you.", "Promises the missing piece in the first three seconds."),
            HookTemplate("time promise", "{topic}, explained in thirty seconds.", "Gives a reason to watch to the end."),
            HookTemplate("myth-bust", "Half of what you know about {topic} is wrong.", "Stops even people who think they know it."),
            HookTemplate("question", "Why is {topic} everywhere again?", "Turns the hook into a question the viewer answers."),
        ),
    },
    "hooking_promo": {
        "ko": (
            HookTemplate("후기 예고", "{topic}, 2주 써보고 남은 솔직한 후기입니다.", "광고가 아니라 후기라고 먼저 밝혀 신뢰를 법니다."),
            HookTemplate("손해 경고", "{topic} 사기 전에 이 3가지만 확인하세요.", "구매 직전의 손실 회피를 건드립니다."),
            HookTemplate("변화 제시", "이거 하나 바꿨더니 {topic} 달라졌습니다.", "제품이 아니라 '바뀐 결과'를 팝니다."),
            HookTemplate("숫자 제시", "{topic}, 3초 만에 비교해 드립니다.", "비교 콘텐츠임을 숫자로 약속합니다."),
        ),
        "en": (
            HookTemplate("review promise", "I used {topic} for two weeks — honest review.", "Signals a review, not an ad."),
            HookTemplate("loss warning", "Three things to check before you buy {topic}.", "Triggers loss aversion right before a purchase."),
            HookTemplate("result first", "One change made {topic} work for me.", "Sells the changed result, not the product."),
            HookTemplate("numbers", "{topic}, compared in three seconds.", "Promises a comparison in numbers."),
        ),
    },
    "informative": {
        "ko": (
            HookTemplate("핵심 요약", "{topic}, 3분이면 정리됩니다.", "정보형 콘텐츠의 시간 약속을 먼저 줍니다."),
            HookTemplate("손해 경고", "{topic} 때문에 손해 보는 사람이 많습니다.", "남의 손해로 내 일을 떠올리게 합니다."),
            HookTemplate("체크리스트", "{topic}, 이것만 알면 됩니다.", "볼 이유를 '체크리스트'로 좁혀 줍니다."),
            HookTemplate("질문형", "{topic}, 어디까지 알고 계세요?", "시청자의 현재 지식을 확인하는 질문입니다."),
        ),
        "en": (
            HookTemplate("summary", "{topic}, explained in three minutes.", "Promises a short, complete summary."),
            HookTemplate("loss warning", "Most people lose money on {topic}.", "Makes the viewer think of their own case."),
            HookTemplate("checklist", "Everything you need to know about {topic}.", "Narrows the reason to watch to a checklist."),
            HookTemplate("question", "How much do you really know about {topic}?", "Checks what the viewer already knows."),
        ),
    },
}


# ---------------------------------------------------------------------------
# 순수 유틸
# ---------------------------------------------------------------------------
def known_tones() -> list[str]:
    return sorted(TONES)


def resolve_tone(tone: str | None, *, fallback: str = DEFAULT_TONE) -> tuple[str, bool]:
    """(실제로 쓸 톤, 알려진 톤인가). 모르는 톤은 ``fallback`` 으로 만들고 False 를 돌려준다."""
    text = str(tone or "").strip().lower()
    if text in TONES:
        return text, True
    if not fallback or fallback not in TONES:
        fallback = sorted(TONES)[0]
    return fallback, False


def normalize_topic(value: Any) -> str:
    """주제 문자열 정리 — 끝의 문장부호/공백을 털고 연속 공백을 하나로."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = text.strip(" .,!?…·:;\"'()[]{}")
    return text


def clamp_count(count: Any, default: int = 3) -> int:
    try:
        value = int(count)
    except (TypeError, ValueError):
        value = default
    return max(1, min(HOOK_MAX_CHIPS, value))


def _resolve_lang(lang: str | None, tone: str) -> tuple[str, bool]:
    """톤 안에 있는 언어 중에서 고른다(없으면 ko)."""
    available = TONES.get(tone) or {}
    text = str(lang or "").strip().lower().split("-")[0]
    if text in available:
        return text, True
    if "ko" in available:
        return "ko", text in ("", "ko")
    first = next(iter(available), "ko")
    return first, text in ("", first)


def _clip(text: str, limit: int = HOOK_TEXT_MAX_CHARS) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rstrip()
    return f"{cut}…"


# ---------------------------------------------------------------------------
# 후보 만들기
# ---------------------------------------------------------------------------
def generate_hook_chips(
    topic: str,
    tone: str = DEFAULT_TONE,
    count: int = 3,
    *,
    lang: str = "ko",
) -> list[HookChip]:
    """규칙 템플릿으로 첫 문장 후보를 만든다(네트워크·키 없음, 결정적)."""
    resolved_tone, _ = resolve_tone(tone)
    resolved_lang, _ = _resolve_lang(lang, resolved_tone)
    templates: Sequence[HookTemplate] = TONES[resolved_tone].get(resolved_lang, ())
    topic_text = normalize_topic(topic)
    if not topic_text:
        topic_text = "이 주제" if resolved_lang == "ko" else "this topic"
    chips: list[HookChip] = []
    seen: set[str] = set()
    for template in templates:
        text = _clip(template.text.format(topic=topic_text))
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        chips.append(
            HookChip(
                index=len(chips) + 1,
                text=text,
                tone=resolved_tone,
                pattern=template.pattern,
                reason=template.reason,
                source="rule",
            )
        )
        if len(chips) >= clamp_count(count):
            break
    return chips


def normalize_candidates(
    candidates: Iterable[Any] | None,
    *,
    tone: str = "",
    start_index: int = 0,
) -> list[HookChip]:
    """사람/에이전트가 준 후보를 ``HookChip`` 으로 정규화한다(문자열 또는 객체)."""
    chips: list[HookChip] = []
    for raw in candidates or []:
        if isinstance(raw, HookChip):
            text = raw.text
            pattern = raw.pattern
            reason = raw.reason
        elif isinstance(raw, Mapping):
            text = str(raw.get("text") or raw.get("sentence") or raw.get("hook") or "")
            pattern = str(raw.get("pattern") or "")
            reason = str(raw.get("reason") or "")
        else:
            text = str(raw or "")
            pattern = ""
            reason = ""
        text = _clip(text)
        if not text:
            continue
        chips.append(
            HookChip(
                index=start_index + len(chips) + 1,
                text=text,
                tone=tone,
                pattern=pattern or "직접 입력",
                reason=reason,
                source="injected",
            )
        )
    return chips


def build_hook_chips(
    topic: str,
    *,
    tone: str = DEFAULT_TONE,
    profile: str = "",
    count: int = 3,
    lang: str = "ko",
    candidates: Iterable[Any] | None = None,
) -> HookChipResult:
    """규칙 후보 + 주입 후보를 합쳐 ``count`` 개를 돌려준다.

    * ``candidates`` 가 있으면 앞에 놓는다(사람이 고른 문장이 먼저 보이게).
    * 주입 후보가 모자라면 규칙 템플릿으로 채우고 그 사실을 ``warnings`` 에 남긴다.
    """
    resolved_tone, known = resolve_tone(tone)
    resolved_lang, lang_known = _resolve_lang(lang, resolved_tone)
    wanted = clamp_count(count)
    warnings: list[str] = []
    if not known:
        warnings.append(f"모르는 톤({tone!r})이라 기본 톤({resolved_tone}) 템플릿으로 만들었습니다.")
    if not lang_known:
        warnings.append(f"{lang!r} 템플릿이 없어 {resolved_lang} 문장으로 만들었습니다.")

    injected = normalize_candidates(candidates, tone=resolved_tone)
    chips: list[HookChip] = []
    seen: set[str] = set()
    for chip in injected:
        key = chip.text.lower()
        if key in seen:
            continue
        seen.add(key)
        chips.append(replace(chip, index=len(chips) + 1))
        if len(chips) >= wanted:
            break

    source = "injected" if chips else "rule"
    if len(chips) < wanted:
        rule_chips = generate_hook_chips(topic, resolved_tone, HOOK_MAX_CHIPS, lang=resolved_lang)
        if chips:
            warnings.append(
                f"직접 준 후보가 {len(chips)}개라 나머지 {wanted - len(chips)}개는 규칙 템플릿으로 채웠습니다."
            )
        for chip in rule_chips:
            key = chip.text.lower()
            if key in seen:
                continue
            seen.add(key)
            chips.append(replace(chip, index=len(chips) + 1))
            if len(chips) >= wanted:
                break

    return HookChipResult(
        topic=normalize_topic(topic),
        tone=resolved_tone,
        chips=chips,
        profile=profile,
        known_tone=known,
        source=source,
        warnings=warnings,
    )
