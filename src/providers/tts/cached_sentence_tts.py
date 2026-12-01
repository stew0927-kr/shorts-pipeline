"""문장 단위 캐시 TTS — 바뀐 문장만 다시 합성하고 전체 타임코드를 돌려준다.

역할 분담(레이어 규칙)
    * 실제 합성: 내부(injected) ``TTSProvider`` — ``edge_tts`` / ``silent`` / 유료 엔진 등.
      이 모듈은 구체 엔진 모듈을 import 하지 않고 레지스트리(``create_tts``)에 이름으로만 묻는다.
    * 문장 나누기: ``split_sentences`` (순수 함수, 네트워크 없음).
    * 캐시: ``projects/{id}/tts_cache`` 안의 오디오 조각 + ``index.json``.
      키는 ``sha256(text + voice + speed)`` 이므로 문장 하나를 고치면 그 문장만 다시 합성한다.
    * 결과 계약: ``models.SentenceTiming`` / ``SceneTiming`` / ``TTSSyncResult`` (이 파일은 값을 만들 뿐).

프로필 사용 예::

    tts:
      provider: cached_sentence
      inner: edge_tts          # 실제 합성 엔진(없으면 edge_tts)
      speed: 1.15              # 숫자 배속(1.15 -> rate "+15%")

오프라인/에이전트 경로
    * ``inner: silent`` 이면 네트워크·API 키 없이 길이만 어림해 타임코드를 만든다(테스트·드라이런).
    * 이미 나눠 둔 문장이 있으면 ``SceneText.sentences`` 로 넘긴다(사람/에이전트가 직접 나눈 대본).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Sequence

from ...models import (
    NarrationTrack,
    SentenceTiming,
    SceneText,
    SceneTiming,
    TTSSyncResult,
    WordTiming,
    normalize_lang,
    shift_words,
)
from .base import TTSProvider, TTSError

log = logging.getLogger(__name__)

CACHE_DIR_ENV = "SHORTS_TTS_CACHE_DIR"
INDEX_FILENAME = "index.json"
INDEX_VERSION = 1
DEFAULT_INNER = "edge_tts"
MIN_SPEED = 0.5
MAX_SPEED = 2.0

#: 캐시 상한·재시도 기본값(환경변수로 조절).
CACHE_MAX_ENTRIES_ENV = "SHORTS_TTS_CACHE_MAX_ENTRIES"
RETRIES_ENV = "SHORTS_TTS_RETRIES"
RETRY_DELAY_ENV = "SHORTS_TTS_RETRY_DELAY"
DEFAULT_MAX_ENTRIES = 2000
DEFAULT_RETRIES = 2  #: 첫 시도 + 재시도 2회 = 최대 3회
DEFAULT_RETRY_DELAY_S = 0.5  #: 지수 백오프 기준(0.5s -> 1s -> ...)

#: 문장 끝으로 보는 문자. 이 문자 뒤에 공백/줄바꿈이 올 때만 자른다(3.5초·Mr. 같은 표기를 지킨다).
SENTENCE_END_CHARS = ".!?…。？！"
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…。？！])\s+|\n+")


# ---------------------------------------------------------------------------
# 순수 유틸
# ---------------------------------------------------------------------------
def split_sentences(text: str) -> list[str]:
    """문장부호 뒤 공백/줄바꿈에서 자른다. 빈 문장은 버린다(순수 함수)."""
    chunks: list[str] = []
    for raw in _SENTENCE_SPLIT_RE.split(str(text or "")):
        item = raw.strip()
        if item:
            chunks.append(item)
    return chunks


def sentence_cache_key(text: str, voice: str, speed: float) -> str:
    """문장 캐시 키 = ``sha256(text + voice + speed)``.

    구분자(0x1f)를 넣어 ``("ab","c")`` 와 ``("a","bc")`` 가 같은 키가 되지 않게 하고,
    배속은 소수 3자리로 고정해 ``1.1``/``1.10`` 같은 표기 차이를 흡수한다.
    """
    payload = f"{text}\x1f{voice}\x1f{float(speed):.3f}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def speed_to_rate(speed: float | None) -> str:
    """숫자 배속 -> edge-tts rate 문자열(``1.15`` -> ``"+15%"``)."""
    if speed in (None, ""):
        return "+0%"
    percent = int(round((float(speed) - 1.0) * 100))
    return f"{percent:+d}%"


def rate_to_speed(rate: str | None, default: float = 1.0) -> float:
    """rate 문자열 -> 숫자 배속(``"+15%"`` -> ``1.15``). 형식이 다르면 ``default``."""
    match = re.match(r"^\s*([+-]?\d+(?:\.\d+)?)\s*%\s*$", str(rate or ""))
    if not match:
        return float(default)
    return 1.0 + float(match.group(1)) / 100.0


def clamp_speed(value: float) -> float:
    speed = float(value)
    if not MIN_SPEED <= speed <= MAX_SPEED:
        raise TTSError(f"배속(speed)은 {MIN_SPEED}~{MAX_SPEED} 사이여야 합니다: {value!r}")
    return speed


def parse_words(raw: Any) -> list[WordTiming]:
    """캐시 인덱스/외부 입력의 단어 타임스탬프를 ``WordTiming`` 목록으로(깨진 항목은 건너뜀)."""
    if not isinstance(raw, list):
        return []
    words: list[WordTiming] = []
    for item in raw:
        if isinstance(item, WordTiming):
            words.append(item)
            continue
        if not isinstance(item, dict):
            continue
        token = str(item.get("word") or "").strip()
        if not token:
            continue
        try:
            start = float(item.get("start_s") or 0.0)
            end = float(item.get("end_s") or start)
        except (TypeError, ValueError):
            continue
        words.append(WordTiming(token, round(start, 3), round(max(start, end), 3)))
    return words


def _stamp() -> str:
    """캐시 엔트리 시각(초 단위 UTC ISO)."""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _env_number(name: str, default: float, *, cast=float):
    """환경변수 숫자(없거나 이상하면 ``default``)."""
    raw = os.environ.get(name)
    if raw in (None, ""):
        return default
    try:
        return cast(float(raw))
    except (TypeError, ValueError):
        return default


def default_cache_dir() -> Path:
    """프로젝트 밖 기본 캐시 위치 — ``SHORTS_TTS_CACHE_DIR`` 또는 ``<cwd>/build/tts_cache``."""
    env = os.environ.get(CACHE_DIR_ENV)
    if env:
        return Path(env).expanduser()
    return Path.cwd() / "build" / "tts_cache"


# ---------------------------------------------------------------------------
# 공급자
# ---------------------------------------------------------------------------
class CachedSentenceTTSProvider(TTSProvider):
    """문장 조각을 캐시하는 TTS 래퍼(다른 TTS 엔진을 감싼다)."""

    name = "cached_sentence"

    def __init__(
        self,
        config=None,
        *,
        inner: str | TTSProvider | None = None,
        cache_dir: str | Path | None = None,
        speed: float | None = None,
        force: bool = False,
        max_entries: int | None = None,
        retries: int | None = None,
        retry_delay_s: float | None = None,
    ) -> None:
        super().__init__(config)
        self._inner_ref = inner
        self._inner: TTSProvider | None = inner if isinstance(inner, TTSProvider) else None
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._speed = float(speed) if speed is not None else None
        self._force = bool(force)
        self._lock = threading.RLock()
        self._max_entries = int(max_entries) if max_entries is not None else None
        self._retries = int(retries) if retries is not None else None
        self._retry_delay_s = float(retry_delay_s) if retry_delay_s is not None else None
        self._last_index_write = 0.0

    # -- 상한·재시도 설정 ---------------------------------------------------
    @property
    def max_entries(self) -> int:
        """캐시 문장 수 상한(``SHORTS_TTS_CACHE_MAX_ENTRIES``, 0 이하면 무제한)."""
        if self._max_entries is not None:
            return self._max_entries
        return int(_env_number(CACHE_MAX_ENTRIES_ENV, DEFAULT_MAX_ENTRIES, cast=int))

    @property
    def retries(self) -> int:
        """합성 재시도 횟수(``SHORTS_TTS_RETRIES``, 첫 시도 제외)."""
        if self._retries is not None:
            return max(0, self._retries)
        return max(0, int(_env_number(RETRIES_ENV, DEFAULT_RETRIES, cast=int)))

    @property
    def retry_delay_s(self) -> float:
        """재시도 첫 대기(``SHORTS_TTS_RETRY_DELAY``, 이후 2배씩)."""
        if self._retry_delay_s is not None:
            return max(0.0, self._retry_delay_s)
        return max(0.0, _env_number(RETRY_DELAY_ENV, DEFAULT_RETRY_DELAY_S))

    # -- 감싼 엔진 ----------------------------------------------------------
    @property
    def inner_name(self) -> str:
        """실제 합성 엔진 이름(인스턴스를 만들지 않고 이름만)."""
        if self._inner is not None:
            return self._inner.name
        ref = self._inner_ref
        if ref is None:
            ref = self.config.options.get("inner") or DEFAULT_INNER
        if isinstance(ref, TTSProvider):
            return ref.name
        return str(ref).strip().lower()

    def inner(self) -> TTSProvider:
        """감싼 TTS 엔진(없으면 레지스트리에서 만든다)."""
        if self._inner is None:
            ref = self._inner_ref
            if ref is None:
                ref = self.config.options.get("inner") or DEFAULT_INNER
            if isinstance(ref, TTSProvider):
                self._inner = ref
            else:
                # 레지스트리와 이 모듈이 서로 import 하므로 지연 import 로 순환을 끊는다.
                from . import create_tts

                name = str(ref).strip().lower()
                if name == self.name:
                    raise TTSError("cached_sentence 의 inner 로 자기 자신을 쓸 수 없습니다.")
                self._inner = create_tts(name, self.config)
        return self._inner

    @property
    def audio_suffix(self) -> str:  # type: ignore[override]
        """오디오 확장자는 감싼 엔진을 따른다(mp3/wav)."""
        return getattr(self.inner(), "audio_suffix", ".mp3")

    def available(self) -> tuple[bool, str]:
        try:
            ok, reason = self.inner().available()
        except TTSError as exc:
            return False, str(exc)
        if not ok:
            return False, reason
        return True, f"{self.inner_name} + 문장 캐시({self.cache_dir})"

    def voices(self, lang: str | None = None) -> list[dict]:
        return self.inner().voices(lang)

    def default_voice(self, lang: str) -> str:
        return self.inner().default_voice(lang)

    # -- 배속 ---------------------------------------------------------------
    def resolve_speed(self, speed: float | None = None) -> float:
        """배속 결정 순서: 호출 인자 -> 생성자 -> 프로필(``tts.speed`` != 1.0) -> ``tts.rate``."""
        if speed is not None:
            return clamp_speed(speed)
        if self._speed is not None:
            return clamp_speed(self._speed)
        configured = float(getattr(self.config, "speed", 1.0) or 1.0)
        if abs(configured - 1.0) > 1e-9:
            return clamp_speed(configured)
        return clamp_speed(rate_to_speed(getattr(self.config, "rate", None), configured))

    # -- 캐시 ---------------------------------------------------------------
    @property
    def cache_dir(self) -> Path:
        return Path(self._cache_dir) if self._cache_dir is not None else default_cache_dir()

    @property
    def index_path(self) -> Path:
        return self.cache_dir / INDEX_FILENAME

    def _read_index(self) -> dict[str, dict[str, Any]]:
        path = self.index_path
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("문장 캐시 인덱스를 읽지 못해 새로 시작합니다: %s (%s)", path, exc)
            return {}
        entries = raw.get("entries") if isinstance(raw, dict) else None
        return dict(entries) if isinstance(entries, dict) else {}

    def _write_index(self, entries: dict[str, dict[str, Any]]) -> None:
        path = self.index_path
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"version": INDEX_VERSION, "entries": entries},
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(payload + "\n", encoding="utf-8")
        os.replace(tmp, path)
        self._last_index_write = time.monotonic()

    def cache_stats(self) -> dict[str, Any]:
        """캐시 현황(문장 수·용량·상한). UI 상태 표시용."""
        entries = self._read_index()
        total_bytes = 0
        for entry in entries.values():
            file = self.cache_dir / str(entry.get("file") or "")
            if file.is_file():
                total_bytes += file.stat().st_size
        return {
            "cache_dir": str(self.cache_dir),
            "sentences": len(entries),
            "bytes": total_bytes,
            "max_entries": self.max_entries,
        }

    def _prune_entries(self, entries: dict[str, dict[str, Any]], limit: int) -> dict[str, dict[str, Any]]:
        """상한을 넘은 캐시를 오래 안 쓴 순서(used_at)로 지운다(파일 포함)."""
        if limit <= 0 or len(entries) <= limit:
            return entries

        def staleness(item: tuple[str, dict[str, Any]]) -> str:
            entry = item[1]
            return str(entry.get("used_at") or entry.get("created_at") or "")

        excess = len(entries) - limit
        for key, entry in sorted(entries.items(), key=staleness)[:excess]:
            try:
                self._cache_file(entry).unlink(missing_ok=True)
            except OSError as exc:
                log.warning("캐시 오디오를 지우지 못했습니다: %s (%s)", entry.get("file"), exc)
            entries.pop(key, None)
        return entries

    def prune(self, limit: int | None = None) -> dict[str, Any]:
        """캐시를 지금 줄인다(기본은 설정된 상한). 남은 현황을 돌려준다."""
        with self._lock:
            entries = self._read_index()
            before = len(entries)
            target = self.max_entries if limit is None else max(0, int(limit))
            self._prune_entries(entries, target)
            if len(entries) != before:
                self._write_index(entries)
            return {"removed": before - len(entries), **self.cache_stats()}

    def _synthesize_with_retry(
        self,
        text: str,
        lang: str,
        out_path: Path,
        *,
        voice: str,
        speed: float,
    ) -> Any:
        """감쌌 엔진 호출을 지수 백오프로 재시도한다(레이트리밋·일시 네트워크 오류).

        ``TTSError``/``OSError``/``TimeoutError`` 만 재시도하고, 마지막 실패는 그대로 올린다.
        """
        attempts = 1 + self.retries
        delay = self.retry_delay_s
        for attempt in range(1, attempts + 1):
            try:
                return self.inner().synthesize(
                    text,
                    lang,
                    out_path,
                    voice=voice,
                    rate=speed_to_rate(speed),
                )
            except (TTSError, OSError, TimeoutError) as exc:
                if attempt >= attempts:
                    raise
                log.warning(
                    "TTS 합성 실패(%d/%d), %.2fs 뒤 재시도합니다: %s (%s)",
                    attempt,
                    attempts,
                    delay,
                    text[:40],
                    exc,
                )
                if delay > 0:
                    time.sleep(delay)
                delay = delay * 2 if delay > 0 else 0.0
        raise TTSError("TTS 합성 재시도를 모두 소진했습니다.")  # pragma: no cover - 도달하지 않음

    def _ensure_cached(
        self,
        text: str,
        lang: str,
        voice: str,
        speed: float,
        *,
        filename: str,
        out_dir: Path,
        scene_id: str = "",
        force: bool | None = None,
    ) -> SentenceTiming:
        """문장 하나를 캐시 우선으로 확보하고 파일을 ``out_dir/filename`` 에 둔다."""
        raw_text = str(text or "").strip()
        if not raw_text:
            raise TTSError("빈 문장은 합성할 수 없습니다.")
        key = sentence_cache_key(raw_text, voice, speed)
        skip_cache = self._force if force is None else bool(force)
        out_dir.mkdir(parents=True, exist_ok=True)

        with self._lock:
            entries = self._read_index()
            entry = None if skip_cache else entries.get(key)
            if entry and str(entry.get("lang") or "") in ("", lang) and self._cache_file(entry).is_file():
                duration = float(entry.get("duration_s") or 0.0)
                if duration > 0:
                    entry["used_at"] = _stamp()
                    if time.monotonic() - self._last_index_write > 60:
                        # 자주 쓰는 문장이 정리 대상이 되지 않도록 used_at 을 가끔 저장한다.
                        self._write_index(entries)
                    target = out_dir / filename
                    self._copy(self._cache_file(entry), target)
                    return SentenceTiming(
                        index=0,
                        text=raw_text,
                        start_s=0.0,
                        end_s=round(duration, 3),
                        duration_s=round(duration, 3),
                        cached=True,
                        scene_id=scene_id,
                        audio_path=target,
                        voice=voice,
                        speed=speed,
                        # 캐시에서 꺼내도 단어 타임스탬프를 유지한다(자막이 글자 수 비례로 떨어지지 않게).
                        words=parse_words(entry.get("words")),
                    )

            # -- 캐시 미스: 감싼 엔진으로 이 문장만 합성한다 -------------------
            suffix = self.audio_suffix
            tmp = out_dir / f".{filename.rsplit('.', 1)[0]}{suffix}"
            track = self._synthesize_with_retry(
                raw_text,
                lang,
                tmp,
                voice=voice,
                speed=speed,
            )
            duration = float(track.duration_s or 0.0)
            if duration <= 0:
                raise TTSError(f"합성 결과 길이가 0 입니다(엔진={self.inner_name}, 문장={raw_text[:40]!r}).")

            cache_file = self.cache_dir / f"{key}{suffix}"
            self._copy(Path(track.audio_path) if track.audio_path else tmp, cache_file)
            target = out_dir / filename
            self._copy(cache_file, target)
            if tmp.exists() and tmp.resolve() != target.resolve():
                tmp.unlink(missing_ok=True)  # 감싼 엔진이 만든 임시 파일은 남기지 않는다
            stamp = _stamp()
            entries[key] = {
                "file": cache_file.name,
                "duration_s": round(duration, 3),
                "text": raw_text,
                "voice": track.voice or voice,
                "speed": round(speed, 3),
                "lang": lang,
                "chars": len(raw_text),
                "provider": self.inner_name,
                # 단어 타임스탬프도 같이 캐시한다 — 재합성 없이 자막을 단어 단위로 맞춘다(P1-1).
                "words": [word.to_dict() for word in (track.words or [])],
                "created_at": stamp,
                "used_at": stamp,
            }
            # 상한을 넘으면 오래 안 쓴 문장캐시부터 지운다(디스크 무한 증가 방지).
            self._prune_entries(entries, self.max_entries)
            self._write_index(entries)
            return SentenceTiming(
                index=0,
                text=raw_text,
                start_s=0.0,
                end_s=round(duration, 3),
                duration_s=round(duration, 3),
                cached=False,
                scene_id=scene_id,
                audio_path=target,
                voice=track.voice or voice,
                speed=speed,
                words=list(track.words or []),
            )

    def _cache_file(self, entry: dict[str, Any]) -> Path:
        return self.cache_dir / str(entry.get("file") or "")

    @staticmethod
    def _copy(source: Path, target: Path) -> None:
        if source.resolve() == target.resolve():
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    # -- 문장 단위 API ------------------------------------------------------
    def synthesize_sentences(
        self,
        sentences: Iterable[str],
        lang: str,
        out_dir: str | Path,
        *,
        voice: str | None = None,
        speed: float | None = None,
        prefix: str = "",
        scene_id: str = "",
        force: bool | None = None,
        start_index: int = 0,
    ) -> list[SentenceTiming]:
        """문장 목록을 캐시 우선으로 합성해 **0초부터** 이어 붙인 타임코드를 돌려준다."""
        texts = [str(item).strip() for item in sentences if str(item).strip()]
        if not texts:
            return []
        lang = normalize_lang(lang) or "ko"
        resolved_voice = self.resolve_voice(lang, voice)
        resolved_speed = self.resolve_speed(speed)
        out_dir = Path(out_dir)
        timings: list[SentenceTiming] = []
        cursor = 0.0
        for offset, text in enumerate(texts, start=1):
            index = start_index + offset
            key = sentence_cache_key(text, resolved_voice, resolved_speed)
            filename = f"{prefix}{offset:02d}_{key[:10]}{self.audio_suffix}"
            item = self._ensure_cached(
                text,
                lang,
                resolved_voice,
                resolved_speed,
                filename=filename,
                out_dir=out_dir,
                scene_id=scene_id,
                force=force,
            )
            timings.append(
                SentenceTiming(
                    index=index,
                    text=item.text,
                    start_s=round(cursor, 3),
                    end_s=round(cursor + item.duration_s, 3),
                    duration_s=item.duration_s,
                    cached=item.cached,
                    scene_id=scene_id,
                    audio_path=item.audio_path,
                    voice=item.voice,
                    speed=item.speed,
                    # 단어 타임은 문장 오디오 기준 — 타임라인 기준으로 옮긴다.
                    words=shift_words(item.words, cursor),
                )
            )
            cursor = round(cursor + item.duration_s, 3)
        return timings

    def synthesize_timeline(
        self,
        scenes: Sequence[SceneText],
        lang: str,
        out_dir: str | Path,
        *,
        voice: str | None = None,
        speed: float | None = None,
        force: bool | None = None,
        profile: str = "",
        splitter=None,
        head_padding_s: float = 0.0,
        tail_padding_s: float = 0.0,
    ) -> TTSSyncResult:
        """장면 목록 -> 전체 타임코드(``TTSSyncResult``).

        * 문장은 ``SceneText.sentences`` 가 있으면 그것을, 없으면 ``splitter``(기본 문장 분리)를 쓴다.
        * 장면 길이는 ``max(head + 문장 합 + tail, duration_hint_s)`` — 파이프라인의
          ``duration = max(head+narration+tail, hint)`` 와 **같은 식**이다. 그래서 타임코드표·
          컷 길이·프리뷰 총 길이가 실제 mp4 길이와 맞는다(프로필의 ``audio.head_padding_s``·
          ``audio.tail_padding_s`` 를 그대로 넘긴다).
        * 문장 시작은 ``장면 시작 + head`` 부터다(렌더가 발화 전에 두는 여백과 같은 자리).
        * 캐시 키가 같으면 오디오를 다시 만들지 않는다 — 네트워크/API 키 없이도 동작한다.
        """
        split = splitter or split_sentences
        lang = normalize_lang(lang) or "ko"
        resolved_voice = self.resolve_voice(lang, voice)
        resolved_speed = self.resolve_speed(speed)
        head = max(0.0, float(head_padding_s or 0.0))
        tail = max(0.0, float(tail_padding_s or 0.0))
        out_dir = Path(out_dir)
        warnings: list[str] = []
        scene_timings: list[SceneTiming] = []
        cursor = 0.0
        sentence_index = 0

        for position, scene in enumerate(scenes, start=1):
            texts = scene.resolved_sentences(split)
            if not texts:
                warnings.append(f"{scene.scene_id}: 나레이션 문장이 비어 있습니다.")
            timings = self.synthesize_sentences(
                texts,
                lang,
                out_dir,
                voice=resolved_voice,
                speed=resolved_speed,
                prefix=f"{scene.index or position:02d}_{scene.scene_id}_",
                scene_id=scene.scene_id,
                force=force,
                start_index=sentence_index,
            )
            sentence_index += len(timings)
            scene_start = cursor
            narration = round(sum(item.duration_s for item in timings), 3)
            hint = float(scene.hint_duration_s) if scene.hint_duration_s else None
            render_duration = round(max(head + narration + tail, hint or 0.0), 3)
            scene_end = round(scene_start + render_duration, 3)
            first_voice_start = round(scene_start + head, 3)
            scene_timings.append(
                SceneTiming(
                    scene_id=scene.scene_id,
                    index=scene.index or position,
                    text=scene.text,
                    start_s=round(scene_start, 3),
                    end_s=scene_end,
                    duration_s=narration,
                    hint_duration_s=hint,
                    head_padding_s=head,
                    tail_padding_s=tail,
                    sentences=[item.shifted(first_voice_start) for item in timings],
                )
            )
            cursor = scene_end

        return TTSSyncResult(
            lang=lang,
            scenes=scene_timings,
            total_duration_s=round(cursor, 3),
            profile=profile,
            provider=self.name,
            inner_provider=self.inner_name,
            voice=resolved_voice,
            speed=resolved_speed,
            head_padding_s=head,
            tail_padding_s=tail,
            cache_dir=self.cache_dir,
            warnings=warnings,
            meta={"engine": self.inner_name, "cache_index": str(self.index_path)},
        )

    # -- TTSProvider 필수 구현 ---------------------------------------------
    def synthesize(
        self,
        text: str,
        lang: str,
        out_path: str | Path,
        *,
        voice: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
        volume: str | None = None,
    ) -> NarrationTrack:
        """문장 하나(또는 문단 전체)를 캐시 경유로 합성한다.

        파이프라인의 장면 단위 호출은 이 경로를 쓴다 — 문단을 통째로 키로 잡으므로 같은
        대본을 다시 빌드하면 합성을 건너뛴다. 문장별 부분 재생성은 ``synthesize_sentences``.
        """
        path = Path(out_path)
        lang = normalize_lang(lang) or "ko"
        speed = self.resolve_speed(rate_to_speed(rate, 1.0) if rate else None)
        resolved_voice = self.resolve_voice(lang, voice)
        item = self._ensure_cached(
            text,
            lang,
            resolved_voice,
            speed,
            filename=path.name,
            out_dir=path.parent,
        )
        return NarrationTrack(
            lang=lang,
            duration_s=item.duration_s,
            audio_path=item.audio_path,
            voice=item.voice,
            provider=self.name,
            words=list(item.words),  # 캐시에 있던 단어 타임스탬프까지 그대로 돌려준다(P1-1)
            sample_rate=0,
            meta={
                "cache_key": sentence_cache_key(str(text).strip(), resolved_voice, speed),
                "cached": item.cached,
                "inner_provider": self.inner_name,
                "speed": speed,
            },
        )
