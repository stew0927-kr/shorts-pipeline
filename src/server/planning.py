"""대본 기획(planner) API 어댑터 — ``POST /api/projects/{id}/plan`` 의 본체.

CLI(``python -m src.planner``)에만 있던 대본 기획을 서버·스튜디오 ①·MCP 에서도 쓸 수 있게 한다.

    topic(편 제목/메타의 주제) ── planner.generate_plan ──> plan@1
                                                          │ apply=true(기본)
                                                          ▼
                                        story.json(scenes·title·plan 메타)

이 모듈은 HTTP 를 모르고, 플래너 패키지(``src.planner``)도 **함수 안에서만** import 한다
(서버만 있는 배포에서도 API 가 뜨고, 호출 때만 "왜 안 되는지"를 돌려준다).

계획서의 ``palette``/``audio``/``warnings`` 는 ``meta.control_room.plan`` 에 남긴다
(``story.json`` 의 최상위 계획서 필드는 ``StoryScript`` 규격 밖이라 버려지므로).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from .schema import StoryValidationError, normalize_lang
from .store import ProjectStore
from .tts_sync import PipelineFeatureUnavailable

#: 결과에 남기는 계획서 요약 키(메타에 통째로 넣지 않는다).
PLAN_META_KEYS = ("palette", "audio", "warnings", "schema")


class PlannerUnavailable(RuntimeError):
    """플래너를 실행할 설정(API 키 등)이 없을 때(503). 규칙 플래너는 키 없이 동작한다."""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _prepare_paths() -> None:
    root = str(_repo_root())
    if root not in sys.path:
        sys.path.insert(0, root)


def _default_languages(default_lang: str, raw: Sequence[str] | str | None) -> list[str]:
    if raw:
        if isinstance(raw, str):
            items = [item.strip() for item in raw.replace(",", " ").split() if item.strip()]
        else:
            items = [str(item).strip() for item in raw if str(item).strip()]
        if not items:
            raise StoryValidationError("languages 는 비어 있지 않은 언어 코드여야 합니다.")
        return items
    return [default_lang] + (["en"] if default_lang != "en" else [])


def _topic(detail: Mapping[str, Any], raw: Any) -> str:
    text = str(raw or "").strip()
    if text:
        return text
    meta = detail.get("meta") if isinstance(detail.get("meta"), Mapping) else {}
    studio = meta.get("studio") if isinstance(meta.get("studio"), Mapping) else {}
    for candidate in (detail.get("title_text"), studio.get("topic"), detail.get("slug"), detail.get("id")):
        text = str(candidate or "").strip()
        if text:
            return text
    return str(detail.get("id") or "")


def _plan_meta(plan: Mapping[str, Any], *, topic: str, planner: str, languages: Sequence[str]) -> dict[str, Any]:
    """``story.json`` 에 남길 계획서 요약(팔레트·오디오·경고·출처)."""
    summary: dict[str, Any] = {
        "planner": planner,
        "topic": topic,
        "languages": list(languages),
        "scene_count": len(plan.get("scenes") or []),
        "duration_s": (plan.get("meta") or {}).get("duration_s"),
    }
    for key in PLAN_META_KEYS:
        if plan.get(key) not in (None, {}, []):
            summary[key] = plan[key]
    meta = plan.get("meta") or {}
    for key in ("template", "seed", "motif"):
        if key in meta:
            summary[key] = meta[key]
    return summary


def plan_project(
    store: ProjectStore,
    project_id: str,
    *,
    topic: str | None = None,
    planner: str | None = None,
    palette: str | None = None,
    scenes: int | None = None,
    duration_s: float | None = None,
    languages: Sequence[str] | str | None = None,
    lang: str | None = None,
    seed: Any = None,
    apply: bool = True,
) -> dict[str, Any]:
    """편 주제로 계획서를 만들고, 기본으로 ``story.json`` 을 그 대본으로 바꾼다.

    * 대본을 바꾸지 않고 미리 보기만 하려면 ``apply=False``.
    * 편 제목(``title``)이 있으면 계획서 제목도 그 값을 쓴다(사람이 정한 제목 유지).
    * 편 상태·단계·프로필·사용 소재 기록은 건드리지 않는다.
    """
    _prepare_paths()
    try:
        from src.planner import PLANNERS, create_planner  # type: ignore[import-not-found]
        from src.planner.contract import PlanError, PlannerConfigError
        from src.planner.text import normalize_languages
    except Exception as exc:  # noqa: BLE001 - 파이프라인 없는 배포
        raise PipelineFeatureUnavailable(f"대본 플래너(src.planner)를 불러올 수 없습니다: {exc}") from exc

    detail = store.get_project(project_id)
    story = store.get_story(project_id)
    project_lang = normalize_lang(story.get("default_lang")) or "ko"
    resolved_topic = _topic(detail, topic)
    if not resolved_topic:
        raise StoryValidationError("주제가 비어 있습니다. topic 또는 편 제목을 먼저 정해 주세요.")

    planner_name = str(planner or "rule").strip().lower()
    if planner_name not in PLANNERS:
        raise StoryValidationError(f"'{planner}' 플래너가 없습니다. 사용 가능: {', '.join(sorted(PLANNERS))}")

    if scenes is not None:
        try:
            scenes = int(scenes)
        except (TypeError, ValueError) as exc:
            raise StoryValidationError(f"scenes 는 5 또는 6 이어야 합니다: {scenes!r}") from exc
        if scenes not in (5, 6):
            raise StoryValidationError(f"컷 수는 5 또는 6 이어야 합니다: {scenes}")
    duration: float | None = None
    if duration_s is not None:
        try:
            duration = float(duration_s)
        except (TypeError, ValueError) as exc:
            raise StoryValidationError(f"duration_s 는 숫자여야 합니다: {duration_s!r}") from exc
        if not 8.0 <= duration <= 180.0:
            raise StoryValidationError(f"duration_s 는 8~180초 사이여야 합니다: {duration_s!r}")

    langs = _default_languages(project_lang, languages if languages is not None else lang)

    # 편 제목은 "주제를 새로 주지 않았을 때"만 계획서 제목으로 고정한다.
    # 새 topic 을 주면 그 주제로 계획서가 제목을 새로 짓는다(사람이 제목을 따로 정했으면 그대로 남는다).
    profile: dict[str, Any] = {"default_lang": project_lang}
    title = story.get("title") or detail.get("title")
    if title and not str(topic or "").strip():
        profile["title"] = title
    if palette:
        profile["palette"] = palette
    if seed is not None:
        profile["seed"] = seed

    options: dict[str, Any] = {}
    if palette:
        options["palette"] = palette
    if seed is not None:
        options["seed"] = seed
    if scenes is not None:
        options["scene_count"] = scenes
    if duration is not None:
        options["duration_s"] = duration

    try:
        engine = create_planner(planner_name, **options)
        if not engine.available:
            hint = ""
            if hasattr(engine, "config_hint"):
                hint = f" {engine.config_hint()}"
            raise PlannerUnavailable(
                f"플래너 '{planner_name}' 을(를) 지금 실행할 수 없습니다(설정 필요)."
                f"{hint} 키 없이 만들려면 planner='rule' 을 쓰세요."
            )
        plan = engine.generate_plan(resolved_topic, profile, langs)
    except StoryValidationError:
        raise
    except PlannerUnavailable:
        raise
    except PlannerConfigError as exc:
        raise PlannerUnavailable(f"플래너 설정이 없습니다: {exc}") from exc
    except PlanError as exc:
        raise StoryValidationError(f"계획서를 만들지 못했습니다: {exc}") from exc
    except (ValueError, RuntimeError) as exc:
        raise StoryValidationError(f"계획서를 만들지 못했습니다: {exc}") from exc

    if not isinstance(plan, Mapping) or not plan.get("scenes"):
        raise StoryValidationError("플래너가 씬이 없는 계획서를 돌려줬습니다.")

    planned_langs = normalize_languages(plan.get("languages") or langs)
    summary = _plan_meta(plan, topic=resolved_topic, planner=planner_name, languages=planned_langs)
    result: dict[str, Any] = {
        "project_id": project_id,
        "planner": planner_name,
        "applied": bool(apply),
        "topic": resolved_topic,
        "languages": planned_langs,
        "scene_count": len(plan["scenes"]),
        "duration_s": (plan.get("meta") or {}).get("duration_s"),
        "palette": (plan.get("palette") or {}).get("name") if isinstance(plan.get("palette"), Mapping) else None,
        "warnings": list(plan.get("warnings") or []),
        "plan": dict(plan),
    }

    if apply:
        # meta.control_room 은 shallow merge 라, patch 에 넣을 때 기존 키(편 메타·렌더 배치)를
        # 통째로 덮지 않도록 현재 값을 펼쳐서 넘긴다.
        current_meta = story.get("meta") if isinstance(story.get("meta"), Mapping) else {}
        current_room = current_meta.get("control_room") if isinstance(current_meta.get("control_room"), Mapping) else {}
        patch: dict[str, Any] = {
            "scenes": list(plan["scenes"]),
            "title": plan.get("title") or story.get("title"),
            "default_lang": planned_langs[0] if planned_langs else project_lang,
            "meta": {"control_room": {**dict(current_room), "plan": summary}},
        }
        updated = store.update_project(project_id, patch)
        result["project"] = updated
    else:
        result["project"] = detail
    return result
