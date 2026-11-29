"""1단계 대본 플래너: 아이디어 한 줄 -> 다국어 대본 + 2.5D 종이인형 연출 계획서.

두 가지 구현을 같은 인터페이스로 제공한다.

* :class:`RulePlanner` — 무료·오프라인·결정적. 비트 템플릿과 팔레트 프리셋만 쓴다.
* :class:`OpenAICompatiblePlanner` — OpenAI/Gemini/Ollama 등 OpenAI 호환 API 어댑터.

    from src.planner import create_planner, palette_names

    planner = create_planner("rule", palette="cthulhu_abyss", seed=7)
    plan = planner.generate_plan("바다 밑에서 잠든 크툴루의 도시", {"scenes": 6})

    # 결과는 기존 StoryScript 스크립트 JSON 과 호환된다.
    # from src.models import StoryScript
    # script = StoryScript.from_dict(plan)

계획서의 camera/lighting/papercraft_elements 는 렌더러가 그대로 쓰고, palette 는
presets/myth_palettes.yaml 의 값을 복사해 담는다(계획서 하나로 재현 가능).

모듈 지도
    contract.py   계획서 스키마·기본값·PlannerProvider 인터페이스
    text.py       언어/slug/발화 길이/제목 등 순수 유틸
    direction.py  카메라·조명·종이 레이어 합성
    plan.py       finalize_plan / validate_plan
    base.py       위 모듈들을 모아 둔 하위 음영 창구(기존 import 경로 유지)
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .contract import (
    DEFAULT_SCENE_COUNT,
    MAX_SCENES,
    MIN_SCENES,
    PLAN_SCHEMA,
    PlanError,
    PlannerConfigError,
    PlannerProvider,
)
from .openai_compatible_planner import OpenAICompatiblePlanner
from .palette import (
    Palette,
    PaletteError,
    default_palette_name,
    get_palette,
    load_palettes,
    palette_names,
    resolve_palette,
)
from .plan import finalize_plan, validate_plan
from .rule_planner import RulePlanner
from .text import estimate_speech_s, normalize_languages

#: 이름 -> 플래너 클래스. 새 공급자는 여기에 한 줄 추가하면 CLI/스케줄러가 바로 쓴다.
PLANNERS: dict[str, type[PlannerProvider]] = {
    RulePlanner.name: RulePlanner,
    OpenAICompatiblePlanner.name: OpenAICompatiblePlanner,
}

__all__ = [
    "DEFAULT_SCENE_COUNT",
    "MAX_SCENES",
    "MIN_SCENES",
    "PLANNERS",
    "PLAN_SCHEMA",
    "OpenAICompatiblePlanner",
    "Palette",
    "PaletteError",
    "PlanError",
    "PlannerConfigError",
    "PlannerProvider",
    "RulePlanner",
    "create_planner",
    "default_palette_name",
    "estimate_speech_s",
    "finalize_plan",
    "generate_plan",
    "get_palette",
    "load_palettes",
    "normalize_languages",
    "palette_names",
    "planner_names",
    "resolve_palette",
    "validate_plan",
]


def planner_names() -> list[str]:
    """등록된 플래너 이름 목록(``rule``, ``openai``)."""
    return list(PLANNERS)


def create_planner(name: str = "rule", **options: Any) -> PlannerProvider:
    """이름으로 플래너를 만든다. 옵션은 해당 클래스 생성자로 그대로 전달된다.

    ``create_planner("openai")`` 는 환경변수 설정을 읽는다. 설정이 없으면
    ``generate_plan`` 호출 시점에 ``PlannerConfigError`` 로 안내한다.
    """
    key = str(name or "rule").strip().lower()
    if key not in PLANNERS:
        raise PlanError(f"'{name}' 플래너가 없습니다. 사용 가능: {', '.join(PLANNERS)}")
    return PLANNERS[key](**options)


def generate_plan(
    idea: str,
    profile: Mapping[str, Any] | None = None,
    languages: Sequence[str] | str | None = None,
    **options: Any,
) -> dict[str, Any]:
    """기본(규칙 기반) 플래너로 바로 계획서를 만든다. 가장 짧은 진입점."""
    return create_planner("rule", **options).generate_plan(idea, profile, languages)
