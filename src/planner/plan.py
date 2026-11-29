"""계획서 완성·검증: 장면 초안 -> 렌더러가 바로 먹는 계획서(dict).

플래너 구현은 자기 방식으로 장면 문장만 만들고 ``finalize_plan`` 에 넘긴다. 빠진 방향
(camera/lighting/papercraft_elements)·길이·시간표·제목은 여기서 한 번에 채워지고,
``validate_plan`` 이 렌더러 계약을 검사한다. 두 플래너(rule/openai)가 같은 함수를 쓰므로
출력 규격이 어긋나지 않는다.

    plan = finalize_plan(idea=..., scenes=[...], palette=palette, languages=["ko", "en"])
    warnings = validate_plan(plan, ["ko", "en"])
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping, Sequence

from . import templates
from .contract import (
    DEFAULT_DURATION_S,
    MAX_SCENES,
    MIN_SCENES,
    PLAN_SCHEMA,
    ROLE_WEIGHT,
    PlanError,
)
from .direction import (
    build_papercraft_elements,
    compose_visual,
    is_hex_color,
    normalize_camera,
    normalize_lighting,
)
from .palette import REQUIRED_LIGHT_KEYS, Palette
from .text import (
    base_fallback,
    build_title,
    clean_phrase,
    estimate_speech_s,
    normalize_languages,
    slugify,
)


# ---------------------------------------------------------------------------
# 계획서 완성 · 검증
# ---------------------------------------------------------------------------
def finalize_plan(
    *,
    idea: str,
    scenes: Sequence[Mapping[str, Any]],
    palette: Palette,
    languages: Sequence[str] | str | None,
    template: Mapping[str, Any] | None = None,
    title: Mapping[str, str] | None = None,
    slug: str | None = None,
    planner_name: str = "rule",
    profile: Mapping[str, Any] | None = None,
    warnings: Sequence[str] | None = None,
    target_duration_s: float | None = None,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """장면 초안을 계획서 규격으로 완성한다(빠진 방향·길이·시간표를 채운다).

    플래너는 자기 방식으로 장면 문장만 만들고 이 함수에 넘기면 된다. 렌더러가 필요로
    하는 camera/lighting/papercraft_elements/시간표는 여기서 한 번에 채워진다.
    """
    if not scenes:
        raise PlanError("장면이 하나도 없습니다.")
    if len(scenes) < MIN_SCENES or len(scenes) > MAX_SCENES:
        raise PlanError(
            f"장면은 {MIN_SCENES}~{MAX_SCENES}컷이어야 합니다(받은 값: {len(scenes)})."
        )

    langs = normalize_languages(languages)
    default_lang = langs[0]
    tpl = template or templates.template_for(palette.name, palette.template)
    collected: list[str] = list(warnings or [])

    title_map = {str(k): str(v) for k, v in (title or {}).items() if str(v or "").strip()}
    if not title_map:
        title_map = build_title(idea, tpl, langs, default_lang, collected)
    for lang in langs:
        if not title_map.get(lang):
            title_map[lang] = title_map.get(default_lang) or base_fallback(lang)

    beat_roles = templates.beat_roles(len(scenes))
    prepared: list[dict[str, Any]] = []
    for index, raw in enumerate(scenes):
        if not isinstance(raw, Mapping):
            raise PlanError(f"scene[{index}] 는 객체여야 합니다.")
        role = str(raw.get("role") or raw.get("beat") or beat_roles[index]).strip()
        if role not in templates.BEAT_ROLES_6:
            role = beat_roles[index]
        scene_id = str(raw.get("id") or f"scene_{index + 1:02d}").strip()

        narration = _localized_text(raw.get("narration"), langs, default_lang, scene_id, "narration", collected)
        heading = _localized_text(raw.get("heading"), langs, default_lang, scene_id, "heading", collected, required=False)
        mood = str(raw.get("mood") or "day").strip() or "day"
        camera = normalize_camera(raw.get("camera"), role)
        lighting = normalize_lighting(raw.get("lighting"), palette, mood)

        elements = _localized_elements(raw.get("papercraft_elements"))
        if not elements:
            figure = tpl.get("figure")
            figure_arg = None
            if isinstance(figure, Mapping):
                figure_arg = {"name": {"ko": figure.get("ko", ""), "en": figure.get("en", "")}, **figure}
            groups = raw.get("parts") or _default_parts(role)
            elements = build_papercraft_elements(
                palette,
                [str(group) for group in groups],
                figure=figure_arg,
                seed_parts=(scene_id, role),
            )
        if not elements:
            raise PlanError(f"scene '{scene_id}' 에 papercraft_elements 를 만들 재료가 없습니다.")

        visual = _localized_text(raw.get("visual"), langs, default_lang, scene_id, "visual", collected, required=False)
        if not visual:
            stage = raw.get("stage") or _stage_for(tpl, role)
            visual = compose_visual(
                stage=stage,
                elements=elements,
                palette=palette,
                camera=camera,
                lighting=lighting,
                languages=langs,
            )

        prepared.append(
            {
                "id": scene_id,
                "role": role,
                "heading": heading,
                "narration": narration,
                "visual": visual,
                "camera": camera,
                "lighting": lighting,
                "papercraft_elements": elements,
                "mood": mood,
                "transition": _transition(raw.get("transition")),
                "notes": str(raw.get("notes") or ""),
                "weight": float(raw.get("weight") or ROLE_WEIGHT.get(role, 1.0)),
                "duration_hint_s": raw.get("duration_hint_s"),
            }
        )

    _assign_timings(prepared, langs, default_lang, target_duration_s, collected)
    effective_target = float(target_duration_s or DEFAULT_DURATION_S.get(len(scenes), 38.0))

    plan: dict[str, Any] = {
        "schema": PLAN_SCHEMA,
        "slug": slugify(slug or title_map.get(default_lang) or idea),
        "title": title_map,
        "default_lang": default_lang,
        "languages": langs,
        "palette": _palette_block(palette),
        "audio": {
            "preset": palette.name,
            "bgm": _localized_bgm(palette, langs),
            "tempo_bpm": palette.bgm.get("tempo_bpm"),
            "key": palette.bgm.get("key"),
            "sfx": [dict(item) for item in palette.sfx],
        },
        "scenes": [_scene_public(scene) for scene in prepared],
        "meta": {
            "planner": planner_name,
            "idea": clean_phrase(idea),
            "template": str(tpl.get("label", {}).get(default_lang, palette.template)),
            "palette": palette.name,
            "scene_count": len(prepared),
            "target_duration_s": round(effective_target, 2),
            "duration_s": round(sum(scene["duration_hint_s"] for scene in prepared), 2),
            "languages": langs,
            "beats": [scene["role"] for scene in prepared],
            "profile": dict(profile) if profile else {},
            **{str(k): v for k, v in (meta or {}).items()},
        },
        "warnings": _dedupe(collected),
    }
    plan["meta"]["duration_s"] = round(sum(scene["duration_hint_s"] for scene in prepared), 2)
    plan["warnings"] = _dedupe(collected + validate_plan(plan, langs))
    return plan


def _stage_for(template: Mapping[str, Any], role: str) -> Mapping[str, str]:
    """템플릿에서 비트의 무대 설명을 꺼낸다(LLM 이 visual 을 비웠을 때)."""
    for beat in template.get("beats", []):
        if beat.get("role") == role:
            stage = beat.get("stage")
            if isinstance(stage, Mapping):
                return {str(k): str(v) for k, v in stage.items()}
            if isinstance(stage, str):
                return {"ko": stage, "en": stage}
    return {}


def _default_parts(role: str) -> tuple[str, ...]:
    return {
        "hook": ("sky", "far", "mid"),
        "setup": ("mid", "near", "props"),
        "rise": ("far", "mid", "near"),
        "turn": ("mid", "near", "props"),
        "climax": ("sky", "mid", "props"),
        "resolve": ("sky", "far", "mid"),
    }.get(role, ("mid", "near"))


def _transition(value: Any) -> str:
    text = str(value or "fade").strip().lower()
    return text if text in templates.TRANSITIONS else "fade"


def _localized_text(
    raw: Any,
    languages: Sequence[str],
    default_lang: str,
    scene_id: str,
    field: str,
    warnings: list[str],
    *,
    required: bool = True,
) -> dict[str, str]:
    """문자열/언어별 dict 를 모든 언어가 채워진 dict 로. 없으면 기본 언어로 대체(경고)."""
    if raw is None:
        if required:
            raise PlanError(f"scene '{scene_id}' 에 {field} 가 없습니다.")
        return {}
    if isinstance(raw, str):
        data = {default_lang: raw}
    elif isinstance(raw, Mapping):
        data = {str(k): str(v) for k, v in raw.items() if str(v or "").strip()}
    else:
        raise PlanError(f"scene '{scene_id}' 의 {field} 는 문자열 또는 {{언어: 문자열}} 이어야 합니다: {raw!r}")
    if not data:
        if required:
            raise PlanError(f"scene '{scene_id}' 의 {field} 가 비어 있습니다.")
        return {}
    for lang in languages:
        if not data.get(lang):
            data[lang] = next(iter(data.values()))
            if required:
                warnings.append(f"scene '{scene_id}' 의 {field} '{lang}' 문장이 없어 기본 문장으로 채웠습니다.")
    return {lang: data[lang].strip() for lang in languages}


def _localized_elements(raw: Any) -> list[dict[str, Any]]:
    """LLM 이 준 papercraft_elements 를 검사해 정규화한다(잘못된 항목은 버린다)."""
    if not isinstance(raw, (list, tuple)):
        return []
    elements: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        name = item.get("name")
        if isinstance(name, str):
            name = {"ko": name, "en": name}
        if not isinstance(name, Mapping) or not name:
            continue
        depth = str(item.get("depth") or "").strip().lower()
        if depth not in templates.DEPTH_LAYER:
            try:
                layer_num = int(item.get("layer") or 3)
            except (TypeError, ValueError):
                layer_num = 3
            depth = next((key for key, value in templates.DEPTH_LAYER.items() if value == layer_num), "mid")
        elements.append(
            {
                "name": {str(k): str(v) for k, v in name.items()},
                "layer": templates.DEPTH_LAYER[depth],
                "depth": depth,
                "group": str(item.get("group") or depth),
                "material": str(item.get("material") or "card"),
                "motion": str(item.get("motion") or "none"),
            }
        )
    return elements


def _assign_timings(
    scenes: list[dict[str, Any]],
    languages: Sequence[str],
    default_lang: str,
    target_duration_s: float | None,
    warnings: list[str],
) -> None:
    """비트 가중치로 길이를 나누고, 발화 추정치가 더 길면 그만큼 늘린다."""
    target = float(target_duration_s or DEFAULT_DURATION_S.get(len(scenes), 38.0))
    weights = [max(0.1, float(scene["weight"])) for scene in scenes]
    total_weight = sum(weights)

    durations: list[float] = []
    for scene, weight in zip(scenes, weights):
        share = target * weight / total_weight
        # 나레이션을 실제로 읽는 시간을 넘지 않게(짧으면 자막이 비어 보인다).
        speech = max(
            estimate_speech_s(scene["narration"].get(lang, ""), lang) for lang in languages
        )
        wanted = max(share, speech + 0.2)
        hint = scene.get("duration_hint_s")
        if hint not in (None, ""):
            try:
                hint_value = float(hint)
                if hint_value > 0:
                    wanted = max(wanted, hint_value)
            except (TypeError, ValueError):
                warnings.append(f"scene '{scene['id']}' 의 duration_hint_s 를 무시했습니다: {hint!r}")
        durations.append(round(max(2.2, wanted), 1))

    total = sum(durations)
    if abs(total - target) / target > 0.25:
        warnings.append(
            f"장면 길이 합계가 목표({target:.1f}s)에서 {total:.1f}s 로 벌어졌습니다. "
            "나레이션이 길거나 목표가 짧습니다(프로필 duration_s 로 조정)."
        )

    cursor = 0.0
    for scene, duration in zip(scenes, durations):
        scene["duration_hint_s"] = duration
        scene["time_range_s"] = [round(cursor, 2), round(cursor + duration, 2)]
        cursor += duration


def _palette_block(palette: Palette) -> dict[str, Any]:
    return {
        "name": palette.name,
        "label": dict(palette.label),
        "series": dict(palette.series),
        "colors": dict(palette.colors),
        "swatches": [dict(item) for item in palette.swatches],
        "paper": {
            key: dict(value) if isinstance(value, Mapping) else value
            for key, value in palette.paper.items()
        },
        "visual_words": dict(palette.visual_words),
    }


def _localized_bgm(palette: Palette, languages: Sequence[str]) -> dict[str, str]:
    """StoryScript.bgm 에 넣을 수 있는 짧은 BGM 설명(언어별)."""
    tempo = palette.bgm.get("tempo_bpm")
    key_name = palette.bgm.get("key")
    suffix = ", ".join(str(item) for item in (f"{tempo} BPM" if tempo else "", str(key_name or "")) if item)
    return {
        lang: (f"{palette.bgm_for(lang)} ({suffix})" if suffix else palette.bgm_for(lang))
        for lang in languages
    }


def _scene_public(scene: Mapping[str, Any]) -> dict[str, Any]:
    """scene dict 에서 빈 optional 필드만 덜어 낸다."""
    data: dict[str, Any] = {
        "id": scene["id"],
        "role": scene["role"],
        "time_range_s": list(scene["time_range_s"]),
        "narration": dict(scene["narration"]),
        "camera": dict(scene["camera"]),
        "lighting": dict(scene["lighting"]),
        "papercraft_elements": [dict(item) for item in scene["papercraft_elements"]],
        "mood": scene["mood"],
        "transition": scene["transition"],
        "duration_hint_s": scene["duration_hint_s"],
    }
    for key in ("heading", "visual"):
        if scene.get(key):
            data[key] = dict(scene[key])
    if scene.get("notes"):
        data["notes"] = scene["notes"]
    return data


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def validate_plan(
    plan: Mapping[str, Any],
    languages: Sequence[str] | str | None = None,
    *,
    strict: bool = True,
) -> list[str]:
    """계획서를 검사한다. 치명적 문제는 PlanError, 권장 사항은 경고 목록으로 돌려준다.

    ``strict=False`` 면 구조 문제도 예외 대신 경고로 모은다(LLM 출력 검사용).
    """
    warnings: list[str] = []
    errors: list[str] = []

    def fail(message: str) -> None:
        (errors if strict else warnings).append(message)

    if not isinstance(plan, Mapping):
        raise PlanError("계획서는 dict 여야 합니다.")
    if plan.get("schema") != PLAN_SCHEMA:
        warnings.append(f"schema 가 '{PLAN_SCHEMA}' 가 아닙니다: {plan.get('schema')!r}")

    langs = normalize_languages(languages) if languages else normalize_languages(plan.get("languages"))
    default_lang = str(plan.get("default_lang") or langs[0])
    if default_lang not in langs:
        fail(f"default_lang '{default_lang}' 이 languages({langs})에 없습니다.")

    title = plan.get("title")
    if not isinstance(title, Mapping) or not str(title.get(default_lang) or "").strip():
        fail(f"title 에 기본 언어({default_lang}) 제목이 없습니다.")

    palette = plan.get("palette")
    if not isinstance(palette, Mapping) or not palette.get("colors"):
        fail("palette.colors 가 없습니다(렌더러가 색을 고를 수 없습니다).")
    else:
        for role in ("page", "ink", "accent", "subject"):
            value = str(palette["colors"].get(role) or "")
            if not is_hex_color(value):
                fail(f"palette.colors.{role} 가 #rrggbb 가 아닙니다: {value!r}")

    audio = plan.get("audio")
    if not isinstance(audio, Mapping) or not audio.get("bgm"):
        fail("audio.bgm 이 없습니다.")

    scenes = plan.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        fail("scenes 가 비어 있습니다.")
        scenes = []
    elif not (MIN_SCENES <= len(scenes) <= MAX_SCENES):
        fail(f"장면 수가 {MIN_SCENES}~{MAX_SCENES} 밖입니다: {len(scenes)}")

    seen_ids: set[str] = set()
    previous_end = 0.0
    for index, scene in enumerate(scenes):
        label = f"scene[{index}]"
        if not isinstance(scene, Mapping):
            fail(f"{label} 는 객체여야 합니다.")
            continue
        scene_id = str(scene.get("id") or "")
        label = f"scene '{scene_id or index}'"
        if scene_id in seen_ids:
            fail(f"{label}: id 가 중복됩니다.")
        seen_ids.add(scene_id)

        narration = scene.get("narration")
        if not isinstance(narration, Mapping) or not narration:
            fail(f"{label}: narration 이 없습니다.")
        else:
            for lang in langs:
                text = str(narration.get(lang) or "").strip()
                if not text:
                    fail(f"{label}: narration 에 '{lang}' 문장이 없습니다.")
                elif len(text) > 600:
                    warnings.append(f"{label}: '{lang}' 나레이션이 {len(text)}자로 깁니다(200자 이하 권장).")

        camera = scene.get("camera")
        if not isinstance(camera, Mapping) or camera.get("move") not in templates.CAMERA_MOVES:
            fail(f"{label}: camera.move 가 올바르지 않습니다: {camera!r}")

        lighting = scene.get("lighting")
        if not isinstance(lighting, Mapping):
            fail(f"{label}: lighting 이 없습니다.")
        else:
            for key in REQUIRED_LIGHT_KEYS:
                if not is_hex_color(lighting.get(key)):
                    fail(f"{label}: lighting.{key} 가 #rrggbb 가 아닙니다.")

        elements = scene.get("papercraft_elements")
        if not isinstance(elements, list) or not elements:
            fail(f"{label}: papercraft_elements 가 비어 있습니다.")
        else:
            for element in elements:
                if not isinstance(element, Mapping) or not element.get("name"):
                    fail(f"{label}: papercraft_elements 항목에 name 이 없습니다.")
                    continue
                if isinstance(element.get("layer"), (int, float)) and int(element["layer"]) in templates.DEPTH_LAYER.values():
                    pass
                else:
                    warnings.append(f"{label}: layer 값이 1~5 밖입니다: {element.get('layer')!r}")
                if str(element.get("depth") or "") not in templates.DEPTH_LAYER:
                    warnings.append(f"{label}: depth 값이 이상합니다: {element.get('depth')!r}")

        duration = scene.get("duration_hint_s")
        try:
            duration_value = float(duration)
        except (TypeError, ValueError):
            duration_value = 0.0
        if duration_value <= 0:
            fail(f"{label}: duration_hint_s 가 0 이하입니다: {duration!r}")
        else:
            if index == 0 and duration_value > 4.2:
                warnings.append(f"{label}: 훅이 {duration_value:.1f}s 로 깁니다(0~3초 권장).")
            for lang in langs:
                estimate = estimate_speech_s(str((narration or {}).get(lang, "")), lang)
                if estimate > duration_value + 0.4:
                    warnings.append(
                        f"{label}: '{lang}' 나레이션 추정 {estimate:.1f}s 가 장면 길이 {duration_value:.1f}s 보다 깁니다."
                    )

        span = scene.get("time_range_s")
        if isinstance(span, (list, tuple)) and len(span) == 2:
            start, end = float(span[0]), float(span[1])
            if start < previous_end - 0.01:
                warnings.append(f"{label}: time_range_s 가 앞 장면과 겹칩니다({start} < {previous_end}).")
            if end <= start:
                fail(f"{label}: time_range_s 끝이 시작보다 빠릅니다: {span!r}")
            previous_end = end

    if errors and strict:
        raise PlanError("계획서 검증 실패:\n - " + "\n - ".join(errors))
    return warnings + errors


def plan_to_json(plan: Mapping[str, Any], indent: int = 2) -> str:
    """계획서를 저장용 JSON 문자열로(한글 그대로)."""
    return json.dumps(plan, ensure_ascii=False, indent=indent) + "\n"
