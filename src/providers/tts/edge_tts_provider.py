"""무료 ``edge-tts`` 어댑터 (Microsoft Edge 읽기 음성, API 키 불필요).

- 다국어 음성(ko-KR / en-US / ja-JP / zh-CN ...)을 한 인터페이스로 쓴다.
- 스트림에서 오디오(mp3)와 ``WordBoundary`` 를 함께 받아 단어 타임스탬프를 남긴다.
  자막은 이 타임스탬프를 쓰고, 없으면 글자 수 비례로 떨어진다.
- 유료 엔진으로 바꿀 때는 이 파일을 건드리지 말고 같은 인터페이스의 새 모듈을 추가한다.

참고: edge-tts 는 비공식 무료 경로라 호출 제한/차단이 있을 수 있다. 상업적 배포에는
Azure Speech 같은 정식 키 기반 엔진으로 교체하는 것을 권장한다(README '무료 -> 유료' 참고).
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from ...media import MediaError, probe_duration
from ...models import NarrationTrack, WordTiming, normalize_lang
from .base import TTSProvider, TTSError

#: 언어별 기본 음성. 프로필의 ``tts.voice_by_lang`` 이 있으면 그쪽이 우선한다.
DEFAULT_VOICES: dict[str, str] = {
    "ko": "ko-KR-SunHiNeural",
    "en": "en-US-AriaNeural",
    "ja": "ja-JP-NanamiNeural",
    "zh": "zh-CN-XiaoxiaoNeural",
    "es": "es-ES-ElviraNeural",
    "fr": "fr-FR-DeniseNeural",
    "de": "de-DE-KatjaNeural",
    "hi": "hi-IN-SwaraNeural",
    "pt": "pt-BR-FranciscaNeural",
    "ru": "ru-RU-SvetlanaNeural",
    "ar": "ar-EG-SalmaNeural",
    "id": "id-ID-GadisNeural",
    "vi": "vi-VN-HoaiMyNeural",
    "th": "th-TH-PremwadeeNeural",
    "tr": "tr-TR-EmelNeural",
    "it": "it-IT-ElsaNeural",
}

#: 한 사람이 여러 언어를 읽는 "멀티링구얼" 음성. 같은 화자 느낌을 유지하고 싶을 때.
#: 주의: 멀티링구얼 음성은 edge 엔드포인트에서 제공되지 않는 경우가 있다(NoAudioReceived).
#: 2026-11 확인: ko Hyunsu / en Brian·Emma 는 동작, en Andrew / ja Keita / zh Yunyi·XiaoxiaoMultilingual 은 무응답.
#: 그래서 기본값(DEFAULT_VOICES)은 표준 음성을 쓰고, 멀티링구얼은 프로필에서 직접 고른다.
MULTILINGUAL_VOICES: dict[str, str] = {
    "ko": "ko-KR-HyunsuMultilingualNeural",
    "en": "en-US-BrianMultilingualNeural",
}


class EdgeTTSProvider(TTSProvider):
    name = "edge_tts"
    audio_suffix = ".mp3"

    def __init__(self, config=None) -> None:
        super().__init__(config)
        self._edge = None
        # edge-tts 7.x 기본값은 문장 경계다. 자막을 단어 단위로 맞추려면 단어 경계를 요청한다.
        self.boundary = str(self.config.options.get("boundary") or "WordBoundary")

    # -- 준비 ---------------------------------------------------------------
    def _module(self):
        if self._edge is None:
            try:
                import edge_tts  # type: ignore
            except ImportError as exc:  # pragma: no cover - 설치 안내용
                raise TTSError(
                    "edge-tts 가 설치되어 있지 않습니다: `pip install edge-tts` "
                    "(오프라인 프리뷰는 --tts silent 로 실행할 수 있습니다)"
                ) from exc
            self._edge = edge_tts
        return self._edge

    def available(self) -> tuple[bool, str]:
        try:
            module = self._module()
        except TTSError as exc:
            return False, str(exc)
        return True, getattr(module, "__version__", "")

    def default_voice(self, lang: str) -> str:
        voice = self.config.voice_for(lang)
        if voice:
            return voice
        key = normalize_lang(lang).split("-")[0]
        return DEFAULT_VOICES.get(key, "en-US-AriaNeural")

    # -- 합성 ---------------------------------------------------------------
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
        text = (text or "").strip()
        if not text:
            raise TTSError("빈 문장은 합성할 수 없습니다.")
        path = self._prepare_path(out_path)
        chosen = self.resolve_voice(lang, voice)
        rate = rate or self.config.rate
        pitch = pitch or self.config.pitch
        volume = volume or self.config.volume

        audio, words, used_voice, error = self._speak_with_fallback(
            text, lang, chosen, rate, pitch, volume
        )
        if not audio:
            detail = f" ({type(error).__name__}: {error})" if error else ""
            raise TTSError(
                f"edge-tts 가 오디오를 돌려주지 않았습니다 (voice={chosen}){detail}. "
                f"음성이 이 엔드포인트에서 제공되지 않거나 일시적으로 차단되었을 수 있습니다. "
                f"프로필의 tts.voice_by_lang 을 표준 음성(예: en-US-AriaNeural)으로 바꾸거나 잠시 뒤 다시 시도하세요."
            )
        path.write_bytes(audio)

        duration = words[-1].end_s if words else 0.0
        try:
            probed = probe_duration(path)
            duration = max(duration, probed)
        except MediaError:
            pass
        if duration <= 0:
            duration = max(0.8, len(text) / 8.0)

        return NarrationTrack(
            lang=normalize_lang(lang),
            duration_s=round(duration, 3),
            audio_path=path,
            voice=used_voice,
            provider=self.name,
            words=words,
            meta={"rate": rate, "pitch": pitch, "volume": volume, "chars": len(text), "boundary": self.boundary},
        )

    def _speak_with_fallback(
        self,
        text: str,
        lang: str,
        chosen: str,
        rate: str,
        pitch: str,
        volume: str,
    ) -> tuple[bytes, list[WordTiming], str, BaseException | None]:
        """고른 음성이 무응답이면 언어별 표준 음성으로 한 번 더 시도한다."""
        candidates = [chosen]
        fallback = DEFAULT_VOICES.get(normalize_lang(lang).split("-")[0])
        if fallback and fallback not in candidates:
            candidates.append(fallback)
        last_error: BaseException | None = None
        for voice in candidates:
            try:
                audio, words = _run_sync(self._stream(text, voice, rate, pitch, volume))
            except Exception as exc:  # NoAudioReceived, UnexpectedResponse, 네트워크 오류
                last_error = exc
                continue
            if audio:
                return audio, words, voice, None
            last_error = RuntimeError("empty audio")
        return b"", [], chosen, last_error

    async def _stream(
        self,
        text: str,
        voice: str,
        rate: str,
        pitch: str,
        volume: str,
    ) -> tuple[bytes, list[WordTiming]]:
        module = self._module()
        communicate = module.Communicate(
            text,
            voice,
            rate=rate,
            pitch=pitch,
            volume=volume,
            boundary=self.boundary,  # type: ignore[arg-type]
        )
        audio = bytearray()
        words: list[WordTiming] = []
        async for chunk in communicate.stream():
            kind = chunk.get("type")
            if kind == "audio":
                audio.extend(chunk.get("data", b""))
            elif kind in ("WordBoundary", "SentenceBoundary"):
                # edge-tts 의 offset/duration 은 100ns 단위
                start = float(chunk.get("offset", 0)) / 1e7
                end = start + float(chunk.get("duration", 0)) / 1e7
                words.append(WordTiming(str(chunk.get("text", "")), round(start, 3), round(end, 3)))
        return bytes(audio), words

    # -- 목록 ---------------------------------------------------------------
    def voices(self, lang: str | None = None) -> list[dict]:
        module = self._module()
        listing = _run_sync(module.list_voices())
        items = []
        wanted = normalize_lang(lang) if lang else None
        for item in listing:
            name = item.get("ShortName", "")
            locale = normalize_lang(item.get("Locale", ""))
            if wanted and not (locale == wanted or locale.startswith(wanted.split("-")[0])):
                continue
            items.append(
                {
                    "name": name,
                    "locale": item.get("Locale"),
                    "gender": item.get("Gender"),
                    "friendly": (item.get("FriendlyName") or "").split(" - ")[0],
                }
            )
        return items


def _run_sync(coro):
    """이미 돌고 있는 이벤트 루프(노트북 등) 안에서도 안전하게 코루틴을 끝낸다."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    box: dict[str, object] = {}

    def runner() -> None:
        try:
            box["value"] = asyncio.run(coro)
        except BaseException as exc:  # pragma: no cover - 스레드 전달
            box["error"] = exc

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return box.get("value")
