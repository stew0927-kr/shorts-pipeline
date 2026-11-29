"""플래너 계약: 계획서 스키마 상수, 오류 타입, PlannerProvider 인터페이스.

플래너 구현(``rule_planner.py``, ``openai_compatible_planner.py``)은 이 모듈의
``PlannerProvider`` 를 상속해 ``generate_plan`` 하나만 구현하면 된다. 두 구현이 돌려주는
**계획서 모양은 하나**여야 하므로 스키마 이름과 기본값(컷 수·길이·비트별 카메라/가중치)도
여기서만 정의한다. 렌더러·합성기는 이 계획서를 ``StoryScript`` 로 읽는다.

    plan = planner.generate_plan("아이디어", {"scenes": 6}, ["ko", "en"])
    plan["schema"] == PLAN_SCHEMA

계획서 필드 표는 ``src/planner/README.md``, 전체 구조는 ``docs/ARCHITECTURE.md``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar, Mapping, Sequence


PLAN_SCHEMA = "shorts-pipeline/plan@1"

#: 컷 수 기본값과 허용 범위(브리프: 5~6컷).
DEFAULT_SCENE_COUNT = 6
MIN_SCENES = 5
MAX_SCENES = 6

#: 컷 수별 기본 목표 길이(초).
DEFAULT_DURATION_S = {5: 32.0, 6: 38.0}

#: 무드별 기본 카메라(비트에 카메라가 없을 때).
ROLE_CAMERA = {
    "hook": "slow_push_in",
    "setup": "lateral_pan_right",
    "rise": "crane_up",
    "turn": "orbit_parallax",
    "climax": "pop_up_reveal",
    "resolve": "slow_pull_out",
}

#: 비트별 길이 가중치(훅은 3초 안에 끝나도록 묶고, 나머지에 길이를 나눈다).
ROLE_WEIGHT = {
    "hook": 0.62,
    "setup": 1.15,
    "rise": 1.1,
    "turn": 1.0,
    "climax": 1.25,
    "resolve": 1.1,
}


class PlanError(ValueError):
    """계획서가 규격에 맞지 않을 때. 메시지에 문제 장면을 함께 적는다."""


class PlannerConfigError(RuntimeError):
    """플래너를 실행할 설정(API 키 등)이 없을 때. 사용자가 바로 고칠 수 있게 안내한다."""


# ---------------------------------------------------------------------------
# 플래너 인터페이스
# ---------------------------------------------------------------------------
class PlannerProvider(ABC):
    """대본 플래너 인터페이스.

    구현체는 ``generate_plan(idea, profile, languages)`` 하나만 만들면 된다.
    돌려주는 값은 이 모듈의 계획서 규격(dict)이며, 나머지 파이프라인 단계는
    플래너가 규칙 기반인지 LLM 인지 알 필요가 없다.
    """

    name: ClassVar[str] = "base"
    description: ClassVar[str] = ""

    @property
    def available(self) -> bool:
        """지금 실행 가능한가. 설정이 없으면 False(예외는 generate_plan 에서)."""
        return True

    def resolve_languages(self, languages: Sequence[str] | str | None) -> list[str]:
        return normalize_languages(languages)

    @abstractmethod
    def generate_plan(
        self,
        idea: str,
        profile: Mapping[str, Any] | None = None,
        languages: Sequence[str] | str | None = None,
    ) -> dict[str, Any]:
        """아이디어 한 줄 -> 계획서 dict."""

    def __repr__(self) -> str:  # pragma: no cover - 디버그용
        return f"{type(self).__name__}(name={self.name!r})"


def scene_count_from(profile: Mapping[str, Any] | None, default: int = DEFAULT_SCENE_COUNT) -> int:
    """프로필에서 컷 수를 읽는다(``scenes`` 또는 ``scene_count``). 5~6 밖이면 PlanError."""
    raw = None
    if profile:
        raw = profile.get("scenes", profile.get("scene_count", profile.get("cuts")))
    if raw in (None, ""):
        return default
    try:
        count = int(raw)
    except (TypeError, ValueError) as exc:
        raise PlanError(f"컷 수는 숫자여야 합니다: {raw!r}") from exc
    if not (MIN_SCENES <= count <= MAX_SCENES):
        raise PlanError(f"컷 수는 {MIN_SCENES}~{MAX_SCENES} 사이여야 합니다: {count}")
    return count


def target_duration_from(profile: Mapping[str, Any] | None, scene_count: int) -> float:
    """프로필의 목표 길이(초). 없으면 컷 수별 기본값."""
    raw = None
    if profile:
        raw = profile.get("duration_s", profile.get("duration", profile.get("seconds")))
    if raw in (None, ""):
        return DEFAULT_DURATION_S.get(scene_count, 38.0)
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise PlanError(f"목표 길이는 숫자(초)여야 합니다: {raw!r}") from exc
    if value <= 0:
        raise PlanError(f"목표 길이는 0보다 커야 합니다: {value}")
    return value
