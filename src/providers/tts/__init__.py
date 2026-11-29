"""TTS 공급자 레지스트리.

``create_tts("edge_tts", profile.tts)`` 처럼 이름으로 만든다. 새 엔진은 여기 한 줄만 추가한다.
"""

from __future__ import annotations

from ...profile import TTSConfig
from .base import TTSProvider, TTSError
from .cached_sentence_tts import CachedSentenceTTSProvider
from .edge_tts_provider import EdgeTTSProvider
from .silent_provider import SilentTTSProvider

PROVIDERS: dict[str, type[TTSProvider]] = {
    EdgeTTSProvider.name: EdgeTTSProvider,
    SilentTTSProvider.name: SilentTTSProvider,
    CachedSentenceTTSProvider.name: CachedSentenceTTSProvider,
    # "elevenlabs": ElevenLabsTTS,   # 유료 엔진을 붙일 자리
}

ALIASES = {
    "edge": EdgeTTSProvider.name,
    "edge-tts": EdgeTTSProvider.name,
    "edgetts": EdgeTTSProvider.name,
    "offline": SilentTTSProvider.name,
    "none": SilentTTSProvider.name,
    "cached": CachedSentenceTTSProvider.name,
    "sentence_cache": CachedSentenceTTSProvider.name,
    "sentence-cache": CachedSentenceTTSProvider.name,
}


def provider_names() -> list[str]:
    return sorted(PROVIDERS)


def create_tts(name: str | None, config: TTSConfig | None = None, **kwargs) -> TTSProvider:
    key = (name or (config.provider if config else "edge_tts") or "edge_tts").strip().lower()
    key = ALIASES.get(key, key)
    if key not in PROVIDERS:
        raise TTSError(f"알 수 없는 TTS 공급자: {name!r} (사용 가능: {', '.join(provider_names())})")
    return PROVIDERS[key](config, **kwargs)


__all__ = [
    "PROVIDERS",
    "TTSProvider",
    "TTSError",
    "EdgeTTSProvider",
    "SilentTTSProvider",
    "CachedSentenceTTSProvider",
    "create_tts",
    "provider_names",
]
