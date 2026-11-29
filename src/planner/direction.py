"""방향 합성: 팔레트에서 카메라·조명·종이 레이어 지시를 만든다.

플래너가 만든 "이야기"를 렌더러가 먹을 수 있는 연출 값으로 바꾸는 단계다. LLM 이 빠뜨리거나
형식이 틀린 값을 팔레트 기본값으로 메꾸는 역할도 한다.

    normalize_camera("crane_up", role="rise")                 -> {"move": "crane_up", ...}
    normalize_lighting({"preset": "night"}, palette, "night") -> {"key": "#...", ...}
    build_papercraft_elements(palette, ["sky", "mid"])        -> [{...}, ...]
    compose_visual(stage=..., elements=..., ...)              -> {"ko": "...", "en": "..."}
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence

from . import templates
from .contract import ROLE_CAMERA
from .palette import REQUIRED_LIGHT_KEYS, Palette
from .text import stable_pick

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def is_hex_color(value: Any) -> bool:
    """``#rrggbb`` 인지. 팔레트/조명 값 검사에 쓴다(계획서 검증기도 같은 규칙을 쓴다)."""
    return bool(_HEX_RE.match(str(value or "")))


# ---------------------------------------------------------------------------
# 방향(카메라·조명·종이 요소) 합성
# ---------------------------------------------------------------------------
def normalize_camera(raw: Any, role: str = "setup") -> dict[str, Any]:
    """카메라 지시를 ``{move, speed, easing, label, describe}`` 로 정리한다.

    문자열(``"crane_up"``)만 와도 되고, LLM 이 준 dict 도 받는다. 모르는 이동 이름은
    비트 기본값으로 바꾼다.
    """
    default_move = ROLE_CAMERA.get(role, "slow_push_in")
    data: dict[str, Any] = {}
    if isinstance(raw, Mapping):
        data = dict(raw)
    elif isinstance(raw, str) and raw.strip():
        data = {"move": raw.strip()}
    move = str(data.get("move") or data.get("camera") or default_move).strip()
    if move not in templates.CAMERA_MOVES:
        move = default_move
    preset = templates.CAMERA_MOVES[move]
    describe = data.get("describe")
    if isinstance(describe, str):
        describe = {"ko": describe, "en": describe}
    elif not isinstance(describe, Mapping) or not describe:
        describe = preset["describe"]
    label = data.get("label")
    if not isinstance(label, Mapping) or not label:
        label = preset["label"]
    return {
        "move": move,
        "speed": str(data.get("speed") or preset["speed"]),
        "easing": str(data.get("easing") or preset["easing"]),
        "label": {str(k): str(v) for k, v in label.items()},
        "describe": {str(k): str(v) for k, v in describe.items()},
    }


def normalize_lighting(raw: Any, palette: Palette, mood: str) -> dict[str, Any]:
    """조명을 ``{preset, key, fill, leak, haze}`` 로 정리한다. 팔레트 무드 조명이 기본값."""
    base = palette.light(mood)
    preset_name = palette.light_name(mood)
    data = dict(raw) if isinstance(raw, Mapping) else {}
    lighting = {"preset": str(data.get("preset") or preset_name)}
    for key in REQUIRED_LIGHT_KEYS:
        value = str(data.get(key) or base.get(key) or "").strip()
        if not is_hex_color(value):
            value = base.get(key, palette.colors["key_light"])
        lighting[key] = value.lower()
    note = data.get("note") or data.get("describe")
    if note:
        lighting["note"] = {"ko": str(note), "en": str(note)} if isinstance(note, str) else dict(note)
    return lighting


def _element(name: Mapping[str, str], group: str, material: str, motion: str) -> dict[str, Any]:
    depth = templates.DEPTH_BY_PART.get(group, "mid")
    return {
        "name": {str(k): str(v) for k, v in name.items()},
        "layer": templates.DEPTH_LAYER[depth],
        "depth": depth,
        "group": group,
        "material": material,
        "motion": motion,
    }


def build_papercraft_elements(
    palette: Palette,
    groups: Iterable[str],
    *,
    figure: Mapping[str, Any] | None = None,
    seed_parts: Sequence[Any] = (),
    per_group: int = 1,
) -> list[dict[str, Any]]:
    """팔레트의 장면 부품에서 레이어를 골라 ``papercraft_elements`` 를 만든다.

    ``groups`` 는 ``sky/far/mid/near/props`` 중 일부. ``figure`` 가 있으면 중간 레이어에
    주인공 종이 인형을 하나 더 놓는다(항상 화면 중심).
    """
    elements: list[dict[str, Any]] = []
    for group in groups:
        parts = palette.parts(group)
        if not parts:
            continue
        for slot in range(max(1, per_group if group in ("props", "mid") else 1)):
            picked = stable_pick(parts, palette.name, group, slot, *seed_parts)
            if picked is None:
                continue
            elements.append(_element(picked["name"], group, picked["material"], picked["motion"]))
    if figure:
        name = figure.get("name") if isinstance(figure.get("name"), Mapping) else figure
        if isinstance(name, Mapping):
            elements.append(
                _element(
                    name,
                    "mid",
                    str(figure.get("material") or "card"),
                    str(figure.get("motion") or "sway"),
                )
            )
    # 먼 레이어부터 정렬해 두면 렌더러가 뒤에서 앞으로 쌓기 좋다.
    elements.sort(key=lambda item: -int(item["layer"]))
    return elements


def compose_visual(
    *,
    stage: Mapping[str, str] | str,
    elements: Sequence[Mapping[str, Any]],
    palette: Palette,
    camera: Mapping[str, Any],
    lighting: Mapping[str, Any],
    languages: Sequence[str],
) -> dict[str, str]:
    """무대 설명 + 레이어 + 팔레트 + 카메라/조명을 언어별 비주얼 프롬프트 한 덩어리로."""
    if isinstance(stage, Mapping):
        stage_map = {str(k): str(v) for k, v in stage.items()}
    else:
        stage_map = {lang: str(stage) for lang in languages}

    visual: dict[str, str] = {}
    for lang in languages:
        stage_text = stage_map.get(lang) or next(iter(stage_map.values()), "")
        names = [str(item["name"].get(lang) or item["name"].get("ko") or "") for item in elements]
        names = [name for name in names if name]
        camera_text = str(camera.get("describe", {}).get(lang) or camera.get("describe", {}).get("ko") or "")
        light_name = str(lighting.get("preset") or "")
        light_label = templates.LIGHT_LABELS.get(light_name, {}).get(lang) or light_name
        caption_taken = "1/3" in stage_text or "lower third" in stage_text.lower()
        if lang.startswith("ko"):
            caption = "하단 1/3은 플랫폼 자막을 위해 비워 둔다."
            parts = [
                stage_text,
                f"레이어(앞->뒤): {', '.join(reversed(names))}." if names else "",
                f"팔레트: {palette.localize(palette.visual_words, lang)}.",
                f"조명 {light_label}({light_name}), {camera_text}",
                "" if caption_taken else caption,
            ]
        else:
            caption = "Keep the lower third clear for platform captions."
            parts = [
                stage_text,
                f"Layers (front to back): {', '.join(reversed(names))}." if names else "",
                f"Palette: {palette.localize(palette.visual_words, lang)}.",
                f"Lighting {light_label} ({light_name}). {camera_text}",
                "" if caption_taken else caption,
            ]
        visual[lang] = " ".join(part.strip() for part in parts if part and part.strip())
    return visual
