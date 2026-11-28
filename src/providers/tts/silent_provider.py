"""오프라인 무음 TTS (개발·테스트·CI 전용).

네트워크 없이 파이프라인 전체(렌더 -> 자막 -> 믹싱 -> mp4)를 한 번 돌려보기 위한 어댑터다.
문장 길이로 말하는 시간을 어림해 무음 WAV 를 만들고, 단어 타임스탬프도 비례로 채운다.
실제 납품용 나레이션은 ``--tts edge_tts`` (또는 유료 엔진)로 뽑는다.
"""

from __future__ import annotations

import re
import wave
from pathlib import Path

from ...models import NarrationTrack, WordTiming, lang_primary, normalize_lang
from .base import TTSProvider, TTSError

#: 초당 글자 수 어림값(문장부호/공백 제외). CJK 는 음절당 시간이 길다.
CHARS_PER_SECOND = {"ko": 5.4, "ja": 5.8, "zh": 5.6, "th": 6.0, "vi": 9.0}
DEFAULT_CHARS_PER_SECOND = 13.0

_TOKEN_RE = re.compile(r"[^\s]+")


class SilentTTSProvider(TTSProvider):
    name = "silent"
    audio_suffix = ".wav"

    def __init__(self, config=None, *, sample_rate: int = 24000, channels: int = 1, lead_s: float = 0.08) -> None:
        super().__init__(config)
        self.sample_rate = sample_rate
        self.channels = channels
        self.lead_s = lead_s

    def available(self) -> tuple[bool, str]:
        return True, "offline placeholder audio"

    def default_voice(self, lang: str) -> str:
        return self.config.voice_for(lang) or f"silent-{normalize_lang(lang)}"

    def speak_seconds(self, text: str, lang: str) -> float:
        cps = CHARS_PER_SECOND.get(lang_primary(lang), DEFAULT_CHARS_PER_SECOND)
        clean = re.sub(r"[\s\.,!?…·\"'()\[\]{}:;~-]", "", text or "")
        return max(0.8, len(clean) / cps + 0.25)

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
        total = round(self.speak_seconds(text, lang), 3)
        self._write_silence(path, total)
        tokens = _TOKEN_RE.findall(text)
        weights = [max(1, len(token)) for token in tokens] or [1]
        span = max(0.2, total - self.lead_s)
        words: list[WordTiming] = []
        cursor = self.lead_s
        for token, weight in zip(tokens, weights):
            share = span * weight / sum(weights)
            words.append(WordTiming(token, round(cursor, 3), round(cursor + share, 3)))
            cursor += share
        return NarrationTrack(
            lang=normalize_lang(lang),
            duration_s=total,
            audio_path=path,
            voice=self.resolve_voice(lang, voice),
            provider=self.name,
            words=words,
            sample_rate=self.sample_rate,
            meta={"placeholder": True, "chars": len(text)},
        )

    def _write_silence(self, path: Path, duration_s: float) -> None:
        sample_rate = self.sample_rate
        frame_count = max(1, int(round(duration_s * sample_rate)))
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(self.channels)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(b"\x00\x00" * frame_count * self.channels)
