"""규칙 기반 기본/폴백 플래너.

외부 API 키 없이 아이디어 한 줄에서 5~6컷 대본, 다국어(ko/en) 나레이션, 컷별 2.5D
종이인형 연출 지시를 만든다. LLM 플래너가 없거나 실패했을 때 파이프라인이 멈추지 않도록
하는 것이 1차 목적이고, 샘플·테스트·오프라인 데모의 기준 구현이기도 하다.

    from src.planner import create_planner
    planner = create_planner("rule", seed=7)
    plan = planner.generate_plan("바다 밑에서 잠든 크툴루의 도시", {"palette": "cthulhu_abyss"})

결정성: 같은 (아이디어, 팔레트, 시드)면 언제나 같은 대본이 나온다. 문장 변형 선택에
``hashlib`` 기반 시드를 쓰므로 Python 버전/실행 환경이 달라도 결과가 같다.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from . import templates
from .contract import (
    DEFAULT_SCENE_COUNT,
    PlannerProvider,
    PlanError,
    scene_count_from,
    target_duration_from,
)
from .plan import finalize_plan, validate_plan
from .text import clean_phrase, cta_is_redundant, josa, localized_subject, normalize_languages, stable_pick
from .palette import Palette, resolve_palette


class RulePlanner(PlannerProvider):
    """비트 템플릿 플래너. 무료·오프라인·결정적."""

    name = "rule"
    description = "외부 API 없이 신화/전래동화 비트 템플릿으로 다국어 대본을 만든다."

    def __init__(
        self,
        *,
        palette: str | None = None,
        seed: Any = 0,
        scene_count: int | None = None,
        duration_s: float | None = None,
        preset_path: str | None = None,
    ) -> None:
        self.palette_name = palette
        self.seed = seed
        self.scene_count = scene_count
        self.duration_s = duration_s
        self.preset_path = preset_path

    # -- 공개 API -----------------------------------------------------------
    def generate_plan(
        self,
        idea: str,
        profile: Mapping[str, Any] | None = None,
        languages: Sequence[str] | str | None = None,
    ) -> dict[str, Any]:
        profile = dict(profile or {})
        cleaned = clean_phrase(idea)
        if not cleaned:
            raise PlanError(
                "아이디어가 비어 있습니다. 한 줄로 주제를 주세요. "
                "예: '제우스의 마지막 예언', '바다 밑에서 잠든 크툴루의 도시', '도깨비와 약속한 나무꾼'"
            )

        warnings: list[str] = []
        langs = normalize_languages(languages)
        unsupported = [lang for lang in langs if lang not in templates.SUPPORTED_LANGUAGES]
        if unsupported:
            warnings.append(
                f"규칙 기반 플래너는 {'/'.join(templates.SUPPORTED_LANGUAGES)} 문장만 갖고 있어 "
                f"{', '.join(unsupported)} 는 영어 문장으로 채웠습니다. "
                "다른 언어가 필요하면 LLM 플래너(create_planner('openai'))를 쓰세요."
            )
        default_lang = str(profile.get("default_lang") or "").strip().lower().split("-")[0]
        if default_lang in langs:
            langs = [default_lang] + [lang for lang in langs if lang != default_lang]

        palette_name = (
            self.palette_name or str(profile.get("palette") or "").strip() or None
        )
        palette, palette_warnings = resolve_palette(
            cleaned, palette_name, path=self.preset_path
        )
        warnings.extend(palette_warnings)
        template = templates.template_for(palette.name, palette.template)

        count = self.scene_count or scene_count_from(profile, DEFAULT_SCENE_COUNT)
        if count not in (5, 6):
            raise PlanError(f"컷 수는 5 또는 6이어야 합니다: {count}")
        duration = self.duration_s or target_duration_from(profile, count)
        seed = profile.get("seed", self.seed)

        # 대본에 끼울 표현들(언어별). 번역 사전에 없는 말은 일반 표현으로 대체 + 경고.
        subjects = {
            lang: localized_subject(cleaned, lang, template["subject_fallback"], warnings)
            for lang in ("ko", "en")
        }
        motif = self._pick_motif(palette, cleaned, seed)
        cta = self._localized(profile.get("cta"), langs, template["cta"])
        series = {lang: palette.localize(palette.series, lang) for lang in ("ko", "en")}

        scenes: list[dict[str, Any]] = []
        for index, role in enumerate(templates.beat_roles(count)):
            beat = self._beat(template, role)
            variant = int(stable_pick(range(len(beat["lines"])), cleaned, palette.name, role, seed) or 0)
            line_pair = beat["lines"][variant % len(beat["lines"])]
            head_pair = beat["heads"][variant % len(beat["heads"])] if beat.get("heads") else None

            texts = {
                lang: self._fill(
                    line_pair.get(lang) or line_pair["en"],
                    subject=subjects.get(lang) or subjects["en"],
                    subject_en=subjects["en"],
                    Subject_en=_capitalize(subjects["en"]),
                    motif=palette.localize(motif, lang if lang in templates.SUPPORTED_LANGUAGES else "en"),
                    motif_ga=josa(
                        palette.localize(motif, lang if lang in templates.SUPPORTED_LANGUAGES else "en"),
                        "이/가",
                    ),
                    motif_en=motif.get("en", ""),
                    motif_en_cap=_capitalize(motif.get("en", "")),
                    series=series.get(lang) or series["en"],
                    cta=cta.get(lang, ""),
                )
                for lang in langs
            }
            if role == "resolve":
                for lang in langs:
                    addition = cta.get(lang) or cta.get("ko") or ""
                    if not cta_is_redundant(texts[lang], addition):
                        texts[lang] = f"{texts[lang].rstrip()} {addition}"

            scenes.append(
                {
                    "id": f"scene_{index + 1:02d}",
                    "role": role,
                    "narration": texts,
                    "heading": (
                        {lang: head_pair.get(lang) or head_pair["en"] for lang in langs}
                        if head_pair
                        else None
                    ),
                    "stage": beat.get("stage") or {},
                    "camera": beat.get("camera") or "slow_push_in",
                    "mood": str(profile.get("mood") or beat.get("mood") or "day"),
                    "parts": beat.get("parts") or (),
                    "transition": beat.get("transition") or "fade",
                    "weight": beat.get("weight") or 1.0,
                }
            )

        title = self._title(profile.get("title"), langs, default_lang)

        plan = finalize_plan(
            idea=cleaned,
            scenes=scenes,
            palette=palette,
            languages=langs,
            template=template,
            title=title,
            slug=profile.get("slug"),
            planner_name=self.name,
            profile=profile,
            warnings=warnings,
            target_duration_s=duration,
            meta={"seed": seed, "motif": dict(motif)},
        )
        plan["warnings"] = _merge(plan.get("warnings"), validate_plan(plan, langs))
        return plan

    # -- 내부 ---------------------------------------------------------------
    @staticmethod
    def _beat(template: Mapping[str, Any], role: str) -> dict[str, Any]:
        for beat in template.get("beats", []):
            if beat.get("role") == role:
                return dict(beat)
        raise PlanError(f"'{template.get('label', {}).get('ko', '?')}' 템플릿에 '{role}' 비트가 없습니다.")

    @staticmethod
    def _fill(text: str, **values: str) -> str:
        try:
            return str(text).format(**values).strip()
        except KeyError as exc:  # 템플릿 편집 실수는 바로 드러나게
            raise PlanError(f"대본 템플릿에 없는 자리표시자: {exc}") from exc

    @staticmethod
    def _pick_motif(palette: Palette, idea: str, seed: Any) -> dict[str, str]:
        motif = stable_pick(palette.motifs, palette.name, idea, seed, "motif")
        return dict(motif or palette.motifs[0])

    @staticmethod
    def _localized(raw: Any, langs: Sequence[str], fallback: Mapping[str, str]) -> dict[str, str]:
        """CTA/profile 값이 문자열이든 {ko,en} 이든 언어별 dict 로."""
        if raw in (None, ""):
            return {lang: str(fallback.get(lang) or fallback.get("ko") or "") for lang in langs}
        if isinstance(raw, str):
            return {lang: raw for lang in langs}
        if isinstance(raw, Mapping):
            base = {str(k): str(v) for k, v in raw.items() if str(v or "").strip()}
            return {lang: base.get(lang) or base.get("ko") or next(iter(base.values()), "") for lang in langs}
        raise PlanError(f"문구는 문자열 또는 {{ko, en}} 이어야 합니다: {raw!r}")

    @staticmethod
    def _title(
        raw: Any,
        langs: Sequence[str],
        default_lang: str,
    ) -> dict[str, str] | None:
        if raw in (None, ""):
            return None
        if isinstance(raw, str):
            return {lang: raw for lang in langs}
        if isinstance(raw, Mapping):
            return {lang: str(raw.get(lang) or raw.get(default_lang) or next(iter(raw.values()), "")) for lang in langs}
        raise PlanError(f"title 은 문자열 또는 {{ko, en}} 이어야 합니다: {raw!r}")


def _merge(*lists: Any) -> list[str]:
    merged: list[str] = []
    for items in lists:
        for item in items or []:
            text = str(item or "").strip()
            if text and text not in merged:
                merged.append(text)
    return merged


def _capitalize(text: str) -> str:
    """문장 첫머리에 끼울 때 첫 글자만 대문자로."""
    body = str(text or "").strip()
    return body[:1].upper() + body[1:] if body else body
