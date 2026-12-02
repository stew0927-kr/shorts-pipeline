"""플래너 공용 텍스트 유틸(순수 함수).

두 플래너 구현이 같은 문장 규칙을 쓰도록 한곳에 모은다: 언어 코드 정리, slug, 발화 길이
추정, 고유명사 표 기반 주제어 이동, 제목 만들기. I/O·네트워크가 없어 단위 테스트가 쉽다.

    normalize_languages(["ko_KR", "en"])   -> ["ko", "en"]
    estimate_speech_s("바다 밑의 도시", "ko") -> 1.9  (초, 대략치)
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Mapping, Sequence

from ..models import slugify as _model_slugify
from . import templates

#: 발화 속도 추정치. TTS 음성·말 속도에 따라 달라지므로 '대략'으로만 쓴다.
KO_CHARS_PER_SEC = 5.2
EN_WORDS_PER_SEC = 2.6
SPEECH_LEAD_S = 0.25

_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")


# ---------------------------------------------------------------------------
# 작은 텍스트 유틸
# ---------------------------------------------------------------------------
def normalize_languages(languages: Sequence[str] | str | None, default: str = "ko") -> list[str]:
    """언어 목록을 ``['ko', 'en']`` 처럼 정리한다(소문자, 지역코드 제거, 중복 제거)."""
    if languages is None:
        return ["ko", "en"]
    if isinstance(languages, str):
        languages = [languages]
    ordered: list[str] = []
    for raw in languages:
        code = str(raw or "").strip().replace("_", "-").lower()
        if not code:
            continue
        primary = code.split("-")[0]
        if primary and primary not in ordered:
            ordered.append(primary)
    if not ordered:
        ordered = [default]
    if default and default not in ordered:
        ordered.insert(0, default)
    return ordered


def detect_language(text: str) -> str:
    """한글이 있으면 ko, 아니면 en. 아이디어 한 줄의 언어를 짐작할 때만 쓴다."""
    return "ko" if _HANGUL_RE.search(text or "") else "en"


def slugify(value: Any, fallback: str = "shorts-plan") -> str:
    """제목/아이디어를 파일·URL 에 쓸 수 있는 slug 로. 한글은 남긴다.

    규칙은 ``src.models.slugify`` 한 벌만 쓴다(서버·파이프라인과 어긋나지 않게).
    """
    return _model_slugify(value, fallback)


def clean_phrase(text: str) -> str:
    """아이디어 한 줄에서 따옴표·말줄임·마침표를 걷어 낸다."""
    cleaned = str(text or "").strip()
    cleaned = cleaned.strip("\"'“”‘’「」『』 ")
    cleaned = cleaned.rstrip(".。!?！？ ")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def _stable_ratio(*parts: Any) -> float:
    """같은 입력이면 언제나 같은 0~1 값. 무작위 대신 결정적 선택에 쓴다."""
    digest = hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


#: 한국어 조사 선택(받침 유무). 템플릿이 ``{motif}가`` 처럼 조사를 고정하면 "보름달가" 가 된다.
JOSA_PAIRS = {
    "이/가": ("이", "가"),
    "은/는": ("은", "는"),
    "을/를": ("을", "를"),
    "과/와": ("과", "와"),
}


def josa(word: str, pair: str = "이/가") -> str:
    """마지막 글자의 받침 유무로 조사를 고른다(한국어 템플릿 접합 품질).

    ``josa("보름달")`` -> ``"이"``, ``josa("종이 촉수")`` -> ``"가"``.
    한글이 아닌 글자로 끝나면 읽는 소리를 모르므로 받침 없는 쪽을 쓴다(영어 문장은 별도 템플릿).
    """
    with_batchim, without_batchim = JOSA_PAIRS[pair]
    body = str(word or "").strip()
    if not body:
        return without_batchim
    last = body[-1]
    if not ("가" <= last <= "힣"):
        return without_batchim
    return without_batchim if (ord(last) - 0xAC00) % 28 == 0 else with_batchim


def stable_pick(seq: Sequence[Any], *seed_parts: Any) -> Any:
    """시드 문자열로 목록에서 하나를 결정적으로 고른다(비어 있으면 None)."""
    if not seq:
        return None
    return seq[int(_stable_ratio(*seed_parts) * len(seq)) % len(seq)]


def estimate_speech_s(text: str, lang: str = "ko") -> float:
    """TTS 없이 나레이션 길이를 대략 잰다. 훅 3초 같은 길이 예산을 볼 때 쓴다."""
    body = str(text or "").strip()
    if not body:
        return 0.0
    if lang.startswith("ko") or _HANGUL_RE.search(body):
        chars = len(re.sub(r"\s+", "", body))
        return round(SPEECH_LEAD_S + chars / KO_CHARS_PER_SEC, 2)
    words = len(body.split())
    return round(SPEECH_LEAD_S + words / EN_WORDS_PER_SEC, 2)


def glossary_terms(text: str, source_lang: str, target_lang: str) -> list[str]:
    """고유명사 표에서 ``text`` 에 들어 있는 항목을 target 언어 표기로 돌려준다.

    긴 표기(고유명사)를 먼저 고른다. '바다 밑의 크툴루'에서 '바다'보다 '크툴루'를
    주제어로 쓰기 위해서다.
    """
    if source_lang == target_lang:
        return []
    pairs = sorted(templates.GLOSSARY, key=lambda pair: len(pair[0]), reverse=True)
    found: list[tuple[int, int, int, str]] = []
    lowered = (text or "").lower()
    for ko, en in pairs:
        source, target = (ko, en) if source_lang == "ko" else (en, ko)
        needle = source.lower()
        if not needle or (source_lang == "ko" and len(needle) < 2):
            # 한 글자 표기('신', '달')는 다른 단어 안에서도 걸리므로 건너뛴다.
            continue
        index = lowered.find(needle)
        if index >= 0:
            # 영어 고유명사(대문자 시작)를 일반명사보다 먼저 고른다: Zeus > prophecy
            proper = 1 if source[:1].isupper() else 0
            found.append((proper, len(needle), index, target))
    found.sort(key=lambda item: (-item[0], -item[1], item[2]))
    terms: list[str] = []
    for _, _, _, target in found:
        if target not in terms:
            terms.append(target)
    return terms


def short_subject(text: str, lang: str = "ko", limit: int | None = None) -> str:
    """나레이션에 끼워 넣을 짧은 주제어. 길면 뒤쪽(핵심 명사)을 남긴다.

    '바다 밑에서 잠든 크툴루의 도시' -> '크툴루의 도시' (한국어는 어미가 뒤에 오므로)
    """
    cleaned = clean_phrase(text)
    limit = limit or (22 if lang.startswith("ko") else 48)
    if len(cleaned) <= limit:
        return cleaned
    tokens = cleaned.split(" ")
    kept: list[str] = []
    for token in reversed(tokens):
        candidate = " ".join([token, *kept])
        if len(candidate) > limit and kept:
            break
        kept.insert(0, token)
        if len(" ".join(kept)) >= limit * 0.6:
            break
    result = " ".join(kept).strip()
    return result or cleaned[:limit]


def cta_is_redundant(narration: str, cta: str) -> bool:
    """CTA 가 이미 나레이션에 녹아 있으면 덧붙이지 않는다(같은 말 두 번 방지)."""
    body = str(narration or "")
    addition = str(cta or "").strip()
    if not addition:
        return True
    if addition in body:
        return True
    tokens = [token for token in re.split(r"[\s,.!?\"'·]+", addition) if len(token) >= 2]
    if not tokens:
        return False
    hits = sum(1 for token in tokens if token in body)
    return hits / len(tokens) >= 0.6


def localized_subject(
    idea: str,
    lang: str,
    fallback: Mapping[str, str],
    warnings: list[str] | None = None,
) -> str:
    """대본에 끼워 넣을 주제어.

    * 아이디어가 그 언어로 쓰였으면 그대로 쓴다.
    * 다른 언어면 고유명사 표로 옮긴다. 못 옮기면 장르별 일반 표현으로 대체하고 경고한다.
    """
    cleaned = clean_phrase(idea)
    source_lang = detect_language(cleaned)
    if lang.startswith("ko") and source_lang == "ko":
        return short_subject(cleaned, "ko")
    if lang.startswith("en") and source_lang == "en":
        return short_subject(cleaned, "en")
    terms = glossary_terms(cleaned, source_lang, "ko" if lang.startswith("ko") else "en")
    if terms:
        if warnings is not None:
            extra = f" (다른 후보: {', '.join(terms[1:])})" if len(terms) > 1 else ""
            warnings.append(
                f"'{lang}' 대본의 주제어를 고유명사 표 기준 '{terms[0]}'로 옮겼습니다{extra}. "
                "원문 전체를 번역하려면 LLM 플래너를 쓰세요."
            )
        if lang.startswith("en") and len(terms) > 1 and all(term[:1].isupper() for term in terms[:2]):
            return " and ".join(terms[:2])
        return terms[0]
    if warnings is not None:
        warnings.append(
            f"'{lang}' 대본의 주제어를 고유명사 표에서 찾지 못해 일반 표현"
            f"('{fallback.get(lang, '')}')으로 대체했습니다. LLM 플래너를 연결하면 정확히 번역됩니다."
        )
    return str(fallback.get(lang) or fallback.get("ko") or clean_phrase(idea))


def _trim(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def title_term(term: str) -> str:
    """제목에 쓸 고유명사 표기. 관사(a/an/the)를 빼고 첫 글자를 대문자로."""
    text = str(term or "").strip()
    for article in ("the ", "an ", "a "):
        if text.lower().startswith(article):
            text = text[len(article) :]
            break
    return text[:1].upper() + text[1:] if text else text


def build_title(
    idea: str,
    template: Mapping[str, Any],
    languages: Sequence[str],
    default_lang: str,
    warnings: list[str] | None = None,
) -> dict[str, str]:
    """언어별 제목. 다른 언어는 고유명사 + 장르 태그라인으로 만든다(과장 없이)."""
    cleaned = clean_phrase(idea)
    source_lang = detect_language(cleaned)
    tagline = template.get("tagline") or {}
    fallback = template.get("title_fallback") or {}
    title: dict[str, str] = {}
    for lang in languages:
        if lang not in ("ko", "en"):
            # 규칙 기반 플래너는 ko/en 문장만 갖고 있다. 다른 언어는 영어 제목으로 채운다.
            title[lang] = title.get("en") or build_title(idea, template, ["en"], "en", warnings).get("en", base_fallback(lang))
            continue
        if lang == source_lang:
            title[lang] = _trim(cleaned, 28 if lang == "ko" else 64)
            continue
        terms = glossary_terms(cleaned, source_lang, lang)
        tag = str(tagline.get(lang) or "").strip()
        if terms:
            base = title_term(terms[0])
            title[lang] = f"{base} — {tag}" if tag and len(base) <= 24 else base
        else:
            title[lang] = str(fallback.get(lang) or tag or base_fallback(lang))
    if default_lang not in title or not title[default_lang]:
        title[default_lang] = _trim(cleaned, 28) or "shorts"
    return title


def base_fallback(lang: str) -> str:
    return "이름 없는 이야기" if lang.startswith("ko") else "A Story With No Name"
