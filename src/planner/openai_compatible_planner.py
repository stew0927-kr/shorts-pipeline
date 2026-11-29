"""OpenAI 호환 LLM 플래너 어댑터.

API 키만 넣으면 규칙 기반 플래너를 그대로 대체한다. OpenAI 뿐 아니라 OpenAI 호환
``/chat/completions`` 를 제공하는 서버(Gemini 호환 엔드포인트, 로컬 Ollama, LM Studio,
vLLM, OpenRouter 등)에 붙일 수 있다.

환경변수
--------
``OPENAI_API_KEY``
    API 키. 로컬 서버(localhost)면 없어도 된다.
``OPENAI_BASE_URL``
    기본 ``https://api.openai.com/v1``.
``SHORTS_PLANNER_MODEL`` (또는 ``OPENAI_MODEL``)
    기본 ``gpt-4o-mini``.

예::

    # OpenAI
    export OPENAI_API_KEY=sk-...
    export SHORTS_PLANNER_MODEL=gpt-4o-mini

    # 로컬 Ollama (키 없이)
    export OPENAI_BASE_URL=http://localhost:11434/v1
    export SHORTS_PLANNER_MODEL=llama3.1

    # Gemini OpenAI 호환 엔드포인트
    export OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
    export OPENAI_API_KEY=...
    export SHORTS_PLANNER_MODEL=gemini-2.0-flash

    from src.planner import create_planner
    planner = create_planner("openai")           # 환경변수에서 설정을 읽는다
    plan = planner.generate_plan("제우스의 마지막 예언", {"palette": "greek_olympus"})

키가 없으면 조용히 실패하지 않고, 무엇을 설정해야 하는지 적은
``PlannerConfigError`` 를 던진다. 규칙 기반 플래너는 그대로 쓸 수 있다.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Mapping, Sequence
from urllib import error as urllib_error
from urllib import request as urllib_request

from . import prompts, templates
from .contract import (
    DEFAULT_SCENE_COUNT,
    PlannerConfigError,
    PlannerProvider,
    PlanError,
    scene_count_from,
    target_duration_from,
)
from .plan import finalize_plan, validate_plan
from .text import build_title, clean_phrase, normalize_languages
from .palette import Palette, resolve_palette

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
ENV_API_KEY = "OPENAI_API_KEY"
ENV_BASE_URL = "OPENAI_BASE_URL"
ENV_MODEL = "SHORTS_PLANNER_MODEL"
DEFAULT_TIMEOUT_S = 90.0

#: 테스트와 오프라인 환경에서 HTTP 를 갈아끼우는 자리.
#: ``transport(url, headers, payload_bytes, timeout) -> str``
Transport = Callable[[str, Mapping[str, str], bytes, float], str]


class OpenAICompatiblePlanner(PlannerProvider):
    """OpenAI 호환 chat completions 로 계획서를 만든다."""

    name = "openai"
    description = "OpenAI/Gemini/Ollama 등 OpenAI 호환 LLM API 로 대본을 만든다(키 필요)."

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        temperature: float = 0.7,
        retries: int = 1,
        transport: Transport | None = None,
        preset_path: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
        response_format_json: bool = True,
        profile: Mapping[str, Any] | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._model = model
        self.timeout_s = float(timeout_s)
        self.temperature = float(temperature)
        self.retries = max(0, int(retries))
        self._transport = transport
        self.preset_path = preset_path
        self.extra_headers = dict(extra_headers or {})
        self.response_format_json = bool(response_format_json)
        #: 생성자에서 프로필을 고정해 두면 CLI/스케줄러에서 편하다.
        self.default_profile = dict(profile or {})

    # -- 설정 ---------------------------------------------------------------
    @property
    def api_key(self) -> str:
        return (self._api_key if self._api_key is not None else os.environ.get(ENV_API_KEY, "")).strip()

    @property
    def base_url(self) -> str:
        raw = (
            self._base_url
            if self._base_url is not None
            else os.environ.get(ENV_BASE_URL, DEFAULT_BASE_URL)
        )
        return (raw or DEFAULT_BASE_URL).strip().rstrip("/")

    @property
    def model(self) -> str:
        raw = (
            self._model
            if self._model is not None
            else os.environ.get(ENV_MODEL) or os.environ.get("OPENAI_MODEL") or DEFAULT_MODEL
        )
        return (raw or DEFAULT_MODEL).strip()

    @property
    def is_local(self) -> bool:
        return any(host in self.base_url for host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"))

    @property
    def available(self) -> bool:
        return bool(self.api_key) or self.is_local

    def config_hint(self) -> str:
        """설정이 없을 때 보여 줄 안내문. 복사해서 바로 쓸 수 있게."""
        return (
            "LLM 플래너를 쓰려면 환경변수가 필요합니다.\n"
            f"  export {ENV_API_KEY}=sk-...              # API 키\n"
            f"  export {ENV_BASE_URL}=https://api.openai.com/v1   # (선택) 호환 서버 주소\n"
            f"  export {ENV_MODEL}=gpt-4o-mini          # (선택) 모델 이름\n"
            "\n예시)\n"
            "  # OpenAI\n"
            f"  {ENV_API_KEY}=sk-... {ENV_MODEL}=gpt-4o-mini\n"
            "  # 로컬 Ollama (키 없이)\n"
            f"  {ENV_BASE_URL}=http://localhost:11434/v1 {ENV_MODEL}=llama3.1\n"
            "  # Gemini OpenAI 호환\n"
            f"  {ENV_BASE_URL}=https://generativelanguage.googleapis.com/v1beta/openai "
            f"{ENV_API_KEY}=... {ENV_MODEL}=gemini-2.0-flash\n"
            "\nAPI 키 없이 쓰려면 기본 플래너를 그대로 쓰세요: create_planner(\"rule\")\n"
            f"또는 코드에서: OpenAICompatiblePlanner(api_key=\"...\", model=\"{DEFAULT_MODEL}\")"
        )

    def _ensure_configured(self) -> None:
        if self.api_key:
            return
        if self.is_local:
            return
        raise PlannerConfigError(self.config_hint())

    # -- 공개 API -----------------------------------------------------------
    def generate_plan(
        self,
        idea: str,
        profile: Mapping[str, Any] | None = None,
        languages: Sequence[str] | str | None = None,
    ) -> dict[str, Any]:
        self._ensure_configured()
        cleaned = clean_phrase(idea)
        if not cleaned:
            raise PlanError("아이디어가 비어 있습니다. 한 줄로 주제를 주세요.")

        merged_profile = {**self.default_profile, **dict(profile or {})}
        warnings: list[str] = []
        langs = normalize_languages(languages)
        default_lang = str(merged_profile.get("default_lang") or "").strip().lower().split("-")[0]
        if default_lang in langs:
            langs = [default_lang] + [lang for lang in langs if lang != default_lang]

        palette_name = str(merged_profile.get("palette") or "").strip() or None
        palette, palette_warnings = resolve_palette(cleaned, palette_name, path=self.preset_path)
        warnings.extend(palette_warnings)
        template = templates.template_for(palette.name, palette.template)

        count = scene_count_from(merged_profile, DEFAULT_SCENE_COUNT)
        duration = target_duration_from(merged_profile, count)

        messages = prompts.build_messages(
            cleaned,
            palette=palette,
            languages=langs,
            profile=merged_profile,
            scene_count=count,
            target_duration_s=duration,
        )
        payload = self._build_payload(messages)
        raw_text = self._post(payload, messages)

        data = self._parse_json(raw_text)
        plan = self._assemble(data, cleaned, palette, langs, merged_profile, count, duration, warnings)
        plan["warnings"] = _merge(plan.get("warnings"), warnings, validate_plan(plan, langs))
        return plan

    # -- HTTP ---------------------------------------------------------------
    def _build_payload(self, messages: Sequence[Mapping[str, str]]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [dict(message) for message in messages],
            "temperature": self.temperature,
        }
        if self.response_format_json:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _post(self, payload: Mapping[str, Any], messages: Sequence[Mapping[str, str]]) -> str:
        """요청을 보내고 본문 문자열을 돌려준다. JSON 파싱 실패는 한 번만 재시도."""
        url = f"{self.base_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        headers.update(self.extra_headers)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        transport = self._transport or _http_post
        last_error: Exception | None = None
        attempts = self.retries + 1
        for attempt in range(attempts):
            try:
                raw_text = transport(url, headers, body, self.timeout_s)
            except PlannerConfigError:
                raise
            except Exception as exc:  # 네트워크/HTTP 오류는 한 번 더 시도
                last_error = exc
                if attempt + 1 >= attempts:
                    break
                continue
            try:
                self._parse_json(raw_text)
                return raw_text
            except PlanError as exc:
                last_error = exc
                if attempt + 1 >= attempts:
                    break
                # 모델이 JSON 앞뒤에 말을 붙였을 때를 대비해 한 번 더 요청한다.
                payload = dict(payload)
                payload["temperature"] = 0.0
                payload["messages"] = list(messages) + [
                    {
                        "role": "user",
                        "content": "설명 없이 [출력 JSON] 모양의 JSON 객체 하나만 다시 출력하라.",
                    }
                ]
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        raise PlanError(
            f"LLM 플래너 응답을 JSON 으로 읽지 못했습니다({self.model} @ {self.base_url}): {last_error}"
        )

    # -- 응답 해석 ----------------------------------------------------------
    @staticmethod
    def _parse_json(raw_text: str) -> dict[str, Any]:
        """응답 본문 -> dict. 코드펜스/앞뒤 설명이 있어도 JSON 본문만 뽑는다."""
        text = (raw_text or "").strip()
        if not text:
            raise PlanError("LLM 응답이 비어 있습니다.")
        try:
            outer = json.loads(text)
        except json.JSONDecodeError:
            outer = None
        if isinstance(outer, dict) and isinstance(outer.get("choices"), list):
            content = ""
            try:
                content = outer["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, TypeError):
                content = ""
            return _loads_json_block(content)
        if isinstance(outer, dict):
            return outer
        return _loads_json_block(text)

    def _assemble(
        self,
        data: Mapping[str, Any],
        idea: str,
        palette: Palette,
        langs: Sequence[str],
        profile: Mapping[str, Any],
        count: int,
        duration: float,
        warnings: list[str],
    ) -> dict[str, Any]:
        """LLM JSON 을 계획서로. 빠진 방향/시간표는 finalize 가 채운다."""
        if not isinstance(data, Mapping):
            raise PlanError(f"LLM 응답이 객체가 아닙니다: {type(data).__name__}")
        if isinstance(data.get("plan"), Mapping):
            data = data["plan"]
        scenes_raw = data.get("scenes")
        if not isinstance(scenes_raw, (list, tuple)) or not scenes_raw:
            raise PlanError("LLM 응답에 scenes 배열이 없습니다.")

        scenes: list[dict[str, Any]] = []
        for index, scene in enumerate(scenes_raw):
            if not isinstance(scene, Mapping):
                raise PlanError(f"LLM 응답 scene[{index}] 가 객체가 아닙니다.")
            narration = scene.get("narration")
            if not isinstance(narration, Mapping) and isinstance(narration, str):
                narration = {langs[0]: narration}
            if not isinstance(narration, Mapping) or not narration:
                raise PlanError(f"LLM 응답 scene[{index}] 에 narration 이 없습니다.")
            stages = scene.get("visual")
            scenes.append(
                {
                    "id": scene.get("id") or f"scene_{index + 1:02d}",
                    "role": scene.get("role") or scene.get("beat"),
                    "narration": dict(narration),
                    "heading": scene.get("heading"),
                    "visual": stages if isinstance(stages, Mapping) else None,
                    "stage": stages if isinstance(stages, str) else {},
                    "camera": scene.get("camera"),
                    "lighting": scene.get("lighting"),
                    "papercraft_elements": scene.get("papercraft_elements"),
                    "mood": scene.get("mood"),
                    "transition": scene.get("transition"),
                    "duration_hint_s": scene.get("duration_hint_s"),
                    "parts": scene.get("parts"),
                }
            )

        title = data.get("title")
        if not isinstance(title, Mapping):
            title = None
        cta = data.get("cta")
        if isinstance(cta, Mapping) and scenes:
            cta_text = {str(k): str(v) for k, v in cta.items() if str(v or "").strip()}
            last = scenes[-1]
            narration = dict(last.get("narration") or {})
            for lang, text in cta_text.items():
                body = str(narration.get(lang) or "")
                if text and text not in body:
                    narration[lang] = f"{body.rstrip()} {text}".strip()
            last["narration"] = narration

        plan = finalize_plan(
            idea=idea,
            scenes=scenes,
            palette=palette,
            languages=langs,
            title=title or build_title(idea, templates.template_for(palette.name, palette.template), langs, langs[0], warnings),
            slug=data.get("slug") or profile.get("slug"),
            planner_name=self.name,
            profile=profile,
            warnings=warnings,
            target_duration_s=duration,
            meta={
                "model": self.model,
                "base_url": self.base_url,
                "scene_count_requested": count,
            },
        )
        return plan


# ---------------------------------------------------------------------------
# 기본 HTTP 전송
# ---------------------------------------------------------------------------
def _http_post(url: str, headers: Mapping[str, str], payload: bytes, timeout: float) -> str:
    """표준 라이브러리만으로 POST. HTTP 오류는 읽을 수 있는 메시지로 바꾼다."""
    request = urllib_request.Request(url=url, data=payload, headers=dict(headers), method="POST")
    try:
        with urllib_request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace")
    except urllib_error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:600]
        except Exception:  # pragma: no cover - 본문을 못 읽는 경우
            detail = ""
        raise RuntimeError(f"HTTP {exc.code} {exc.reason}: {detail}") from exc
    except urllib_error.URLError as exc:
        raise RuntimeError(f"연결 실패({url}): {exc.reason}") from exc


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def _loads_json_block(text: str) -> dict[str, Any]:
    """문자열에서 첫 JSON 객체를 찾아 파싱한다(코드펜스·설명 허용)."""
    body = (text or "").strip()
    if not body:
        raise PlanError("LLM 응답 내용이 비어 있습니다.")
    fenced = _FENCE_RE.search(body)
    if fenced:
        body = fenced.group(1).strip()
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        start = body.find("{")
        end = body.rfind("}")
        if start < 0 or end <= start:
            raise PlanError(f"응답에서 JSON 객체를 찾지 못했습니다: {body[:200]!r}")
        try:
            data = json.loads(body[start : end + 1])
        except json.JSONDecodeError as exc:
            raise PlanError(f"응답 JSON 문법 오류: {exc}") from exc
    if not isinstance(data, dict):
        raise PlanError(f"응답이 JSON 객체가 아닙니다: {type(data).__name__}")
    return data


def _merge(*lists: Any) -> list[str]:
    merged: list[str] = []
    for items in lists:
        for item in items or []:
            text = str(item or "").strip()
            if text and text not in merged:
                merged.append(text)
    return merged
