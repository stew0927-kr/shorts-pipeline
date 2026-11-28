"""LLM 플래너용 구조화 시스템 프롬프트.

``openai_compatible_planner`` 가 이 프롬프트를 그대로 API 에 보낸다. 사람이 프롬프트를
읽고 고칠 수 있도록 문장은 전부 이 파일에 모아 두었다. 규칙 기반 플래너와 **같은 계획서
모양**을 요구하므로, LLM 을 바꿔도 렌더러 쪽은 손대지 않는다.

    from src.planner.prompts import build_messages
    messages = build_messages("제우스의 마지막 예언", palette=palette, languages=["ko", "en"])
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from . import templates
from .base import (
    DEFAULT_DURATION_S,
    clean_phrase,
    estimate_speech_s,
    normalize_languages,
    scene_count_from,
    target_duration_from,
)
from .palette import Palette

#: LLM 이 지켜야 하는 상위 규칙. 계획서 필드 이름은 절대 바꾸지 않는다.
SYSTEM_RULES = """\
역할: 신화·전래동화를 2.5D 종이인형(페이퍼 크래프트) 쇼츠로 만드는 대본 플래너.
입력: 아이디어 한 줄, 채널 프로필(선택), 언어 목록, 목표 길이, 팔레트 프리셋.
출력: 아래 [출력 JSON] 모양의 JSON 객체 **하나만**. 설명·머리말·코드펜스 금지.

[대본 규칙]
- 5~6컷. 첫 컷은 훅(0~3초)이고 마지막 컷은 여운 + CTA 다.
- 각 컷 나레이션은 {languages} 전부에 대해 자연스러운 서사체(반말·평서)로 쓴다.
  설명조, 존댓말, 이모지, 해시태그, 영어 대본에 한국어 단어를 섞는 것을 금지한다.
- 나레이션 길이는 컷 길이에 맞춘다(한국어 약 5자/초, 영어 약 2.6단어/초). 훅은 한국어
  24자(영어 14단어) 이내로 짧게. 자막 한 줄이 화면에 2줄까지 들어간다고 생각한다.
- 실제 신화·전래동화의 줄거리를 왜곡하지 않는다. 모르는 내용은 단정하지 말고 분위기와
  이미지로 쓴다. 실존 인물·브랜드를 넣지 않는다.
- 마지막 컷은 시청자에게 부담 없는 CTA(팔로우/저장) 한 문장으로 끝낸다.

[연출 규칙 — 2.5D 종이인형]
- camera.move 는 다음 중 하나만: {cameras}.
- camera.describe 는 그 컷에서 카메라가 실제로 어떻게 움직이는지 한국어/영어 한 문장.
- lighting.preset 은 팔레트의 조명 이름 중 하나({lights})이고, key/fill/leak/haze 는
  팔레트 색을 그대로 쓴다(임의 색 금지).
- papercraft_elements 는 4~7개. 각 항목: name(ko/en), depth(foreground|near|mid|far|sky),
  layer(1=가장 앞, 5=하늘), material(hanji|card|tissue|parchment|foil_brass), motion
  (none|sway|drift|swell|glow|flicker|pop|open|reveal|rotate|curl|hit|flutter|tilt|twinkle).
- 모든 재단면과 그림자는 종이 두께를 보여 준다. 순백(#ffffff)·순검정(#000000) 금지.
- 9:16 세로. 화면 하단 1/3 은 플랫폼 자막 자리이므로 비워 두고, 주 피사체는 중앙보다 위에.
- 한 컷에 움직이는 요소는 1~2개만. 나머지는 정지시켜 종이 느낌을 지킨다.

[글쓰기 톤]
- 신화: 웅장하지만 과장 없이. 전래동화: 장구 장단처럼 리듬 있게, 웃음과 한을 함께.
- 크툴루/심연: 설명하지 않고 감각으로. 공포를 직접 묘사하지 말고 '기록이 젖어 있다'처럼
  종이와 물성으로 암시한다.
- 같은 표현을 컷마다 반복하지 않는다."""

OUTPUT_SHAPE = """\
[출력 JSON]
{{
  "slug": "kebab-case-english-slug",
  "title": {{"ko": "...", "en": "..."}},
  "default_lang": "{default_lang}",
  "palette": "{palette_name}",
  "cta": {{"ko": "...", "en": "..."}},
  "scenes": [
    {{
      "id": "scene_01",
      "role": "hook",
      "heading": {{"ko": "2~6자", "en": "2~4 words"}},
      "narration": {{"ko": "...", "en": "..."}},
      "visual": {{"ko": "종이 디오라마 장면 설명 1~3문장", "en": "..."}},
      "camera": {{"move": "slow_push_in", "speed": "slow", "describe": {{"ko": "...", "en": "..."}}}},
      "lighting": {{"preset": "night", "key": "#c8d6ff", "fill": "#7890d0", "leak": "#26368a", "haze": "#1b2a5c"}},
      "papercraft_elements": [
        {{"name": {{"ko": "크림색 달", "en": "cream moon"}}, "depth": "sky", "layer": 5, "material": "hanji", "motion": "drift"}}
      ],
      "mood": "night",
      "transition": "cut",
      "duration_hint_s": 3.4
    }}
  ],
  "warnings": []
}}
역할 순서: {roles}. 컷 수: {scene_count}. 목표 길이: 약 {duration:.0f}초.
duration_hint_s 합계가 목표 길이에 가깝도록 나눈다(훅은 3~3.6초)."""


def _camera_list() -> str:
    return ", ".join(f"{name}" for name in templates.CAMERA_MOVES)


def palette_brief(palette: Palette, lang: str = "ko") -> str:
    """팔레트를 프롬프트에 넣을 짧은 블록으로. 색은 역할=hex 로 모두 적는다."""
    colors = ", ".join(f"{role}={hex_value}" for role, hex_value in palette.colors.items())
    lights = "; ".join(
        f"{name}({values['key']}/{values['fill']}/{values['leak']}/{values['haze']})"
        for name, values in palette.lights.items()
    )
    swatches = ", ".join(
        f"{palette.localize(swatch['name'], lang)} {swatch['hex']}" for swatch in palette.swatches
    )
    bgm = palette.bgm
    return (
        f"팔레트 '{palette.name}' — {palette.localize(palette.label, lang)}\n"
        f"  종이: {palette.localize(palette.paper.get('texture', {}), lang) if isinstance(palette.paper.get('texture'), Mapping) else palette.paper.get('texture', '')}\n"
        f"  색 역할: {colors}\n"
        f"  대표 색: {swatches}\n"
        f"  조명(key/fill/leak/haze): {lights}\n"
        f"  시각 언어: {palette.localize(palette.visual_words, lang)}\n"
        f"  소리: {palette.bgm_for(lang)} / 악기: {', '.join(bgm.get('instruments', []))} "
        f"/ {bgm.get('tempo_bpm', '?')} BPM {bgm.get('key', '')}"
    )


def build_system_prompt(
    palette: Palette,
    languages: Sequence[str] | str | None = None,
    scene_count: int = 6,
    *,
    lang: str = "ko",
) -> str:
    """시스템 프롬프트 한 덩어리(규칙 + 팔레트 + 출력 모양)."""
    langs = normalize_languages(languages)
    roles = templates.beat_roles(scene_count)
    duration = DEFAULT_DURATION_S.get(scene_count, 38.0)
    rules = SYSTEM_RULES.format(
        languages="/".join(langs),
        cameras=_camera_list(),
        lights=", ".join(palette.lights),
    )
    shape = OUTPUT_SHAPE.format(
        default_lang=langs[0],
        palette_name=palette.name,
        roles=" → ".join(roles),
        scene_count=scene_count,
        duration=duration,
    )
    return f"{rules}\n\n[팔레트 프리셋]\n{palette_brief(palette, lang)}\n\n{shape}"


def build_user_prompt(
    idea: str,
    *,
    palette: Palette,
    languages: Sequence[str] | str | None = None,
    profile: Mapping[str, Any] | None = None,
    scene_count: int | None = None,
    target_duration_s: float | None = None,
) -> str:
    """사용자 프롬프트: 아이디어 + 프로필 + 길이 예산."""
    langs = normalize_languages(languages)
    count = scene_count or scene_count_from(profile, 6)
    duration = target_duration_s or target_duration_from(profile, count)
    roles = templates.beat_roles(count)
    per_scene = duration / len(roles)
    budget = []
    for role in roles:
        role_duration = per_scene * 1.0
        budget.append(
            f"  {role}: 약 {role_duration:.1f}s "
            f"(한국어 ≤ {int(role_duration * 5.2)}자 / 영어 ≤ {int(role_duration * 2.6)}단어)"
        )
    profile_lines = ""
    if profile:
        keep = {
            key: value
            for key, value in profile.items()
            if key
            in {
                "tone",
                "audience",
                "series",
                "cta",
                "brand",
                "notes",
                "mood",
                "title",
                "default_lang",
                "scenes",
                "duration_s",
            }
            and value not in (None, "")
        }
        if keep:
            profile_lines = "\n[채널 프로필]\n" + json.dumps(keep, ensure_ascii=False, indent=2)
    return (
        f"[아이디어]\n{clean_phrase(idea)}\n"
        f"[팔레트] {palette.name}\n"
        f"[언어] {', '.join(langs)}\n"
        f"[컷 수] {count} ({' → '.join(roles)})\n"
        f"[목표 길이] 약 {duration:.1f}초\n"
        "[컷별 나레이션 예산]\n" + "\n".join(budget) + profile_lines + "\n\n"
        "위 아이디어로 [출력 JSON] 을 채워 JSON 객체 하나만 출력하라. "
        "팔레트 색·조명 값은 프리셋 값을 그대로 복사하고, papercraft_elements 의 layer 는 "
        "depth 에 맞춰 1(앞)~5(하늘)로 적는다."
    )


def build_messages(
    idea: str,
    *,
    palette: Palette,
    languages: Sequence[str] | str | None = None,
    profile: Mapping[str, Any] | None = None,
    scene_count: int | None = None,
    target_duration_s: float | None = None,
    lang: str = "ko",
) -> list[dict[str, str]]:
    """OpenAI 호환 chat completions 용 messages 배열."""
    count = scene_count or scene_count_from(profile, 6)
    return [
        {"role": "system", "content": build_system_prompt(palette, languages, count, lang=lang)},
        {
            "role": "user",
            "content": build_user_prompt(
                idea,
                palette=palette,
                languages=languages,
                profile=profile,
                scene_count=count,
                target_duration_s=target_duration_s,
            ),
        },
    ]


def example_plan(official_sample_path: str = "examples/cthulhu_sample.json") -> str:
    """프롬프트에 넣을 참고 예시 파일 경로 안내(문서·CLI 용)."""
    return official_sample_path


def speech_budget(text: str, lang: str) -> str:
    """프롬프트 튜닝용: 문장이 몇 초짜리인지 사람이 보기 좋게."""
    return f"{estimate_speech_s(text, lang):.1f}s"
