"""플래너 공통 규격 — 공개 창구(facade).

플래너 디렉토리는 책임별로 나뉘어 있다.

    contract.py   계획서 스키마 상수, PlanError/PlannerConfigError, PlannerProvider 인터페이스
    text.py       언어 코드·slug·발화 길이 추정·제목 등 순수 텍스트 유틸
    direction.py  camera/lighting/papercraft_elements 합성(팔레트 기본값 채우기)
    plan.py       finalize_plan / validate_plan (계획서 완성·검증)
    palette.py    presets/myth_palettes.yaml 로더
    templates.py  대본 문장·카메라 어휘·고유명사 표(편집 가능한 콘텐츠)

이 파일은 기존 import 경로(``from .base import PlanError, finalize_plan``)를 유지하기 위한
재수출 창구다. 새 코드는 위 모듈에서 직접 import 해도 같은 객체를 얻는다.

계획서(plan) 모양은 ``StoryScript`` 상위 호환이라, ``StoryScript.from_dict(plan)`` 으로
그대로 파이프라인에 넘길 수 있다(모르는 키는 ``SceneSpec.extras`` 로 보존).
"""

from __future__ import annotations

from .contract import (
    DEFAULT_DURATION_S,
    DEFAULT_SCENE_COUNT,
    MAX_SCENES,
    MIN_SCENES,
    PLAN_SCHEMA,
    ROLE_CAMERA,
    ROLE_WEIGHT,
    PlanError,
    PlannerConfigError,
    PlannerProvider,
    scene_count_from,
    target_duration_from,
)
from .direction import (
    build_papercraft_elements,
    compose_visual,
    normalize_camera,
    normalize_lighting,
)
from .plan import finalize_plan, plan_to_json, validate_plan
from .text import (
    EN_WORDS_PER_SEC,
    KO_CHARS_PER_SEC,
    SPEECH_LEAD_S,
    base_fallback,
    build_title,
    clean_phrase,
    cta_is_redundant,
    detect_language,
    estimate_speech_s,
    glossary_terms,
    localized_subject,
    normalize_languages,
    short_subject,
    slugify,
    stable_pick,
    title_term,
)

__all__ = [
    # contract
    "DEFAULT_DURATION_S",
    "DEFAULT_SCENE_COUNT",
    "MAX_SCENES",
    "MIN_SCENES",
    "PLAN_SCHEMA",
    "ROLE_CAMERA",
    "ROLE_WEIGHT",
    "PlanError",
    "PlannerConfigError",
    "PlannerProvider",
    "scene_count_from",
    "target_duration_from",
    # text
    "EN_WORDS_PER_SEC",
    "KO_CHARS_PER_SEC",
    "SPEECH_LEAD_S",
    "base_fallback",
    "build_title",
    "clean_phrase",
    "cta_is_redundant",
    "detect_language",
    "estimate_speech_s",
    "glossary_terms",
    "localized_subject",
    "normalize_languages",
    "short_subject",
    "slugify",
    "stable_pick",
    "title_term",
    # direction
    "build_papercraft_elements",
    "compose_visual",
    "normalize_camera",
    "normalize_lighting",
    # plan
    "finalize_plan",
    "plan_to_json",
    "validate_plan",
]
