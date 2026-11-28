"""TTS 어댑터 인터페이스.

새 엔진(유료 포함)을 붙이는 방법은 하나다: ``TTSProvider`` 를 상속해
``synthesize`` 하나만 구현한다. 파이프라인은 ``name`` 과 ``available()`` 만 알면 된다.

    class ElevenLabsTTS(TTSProvider):
        name = "elevenlabs"
        def synthesize(self, text, lang, out_path, **kw) -> NarrationTrack: ...

"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ...models import NarrationTrack, normalize_lang
from ...profile import TTSConfig


class TTSError(RuntimeError):
    """엔진 미설치, 인증 실패, 합성 실패."""


class TTSProvider(ABC):
    name: str = "base"

    def __init__(self, config: TTSConfig | None = None) -> None:
        self.config = config or TTSConfig()

    # -- 선택 구현 ----------------------------------------------------------
    def available(self) -> tuple[bool, str]:
        """(사용 가능 여부, 사람이 읽을 사유/버전). 기본은 항상 가능."""
        return True, ""

    def voices(self, lang: str | None = None) -> list[dict]:
        """엔진이 음성 목록을 제공하면 dict 목록으로 돌려준다."""
        return []

    def default_voice(self, lang: str) -> str:
        """config 에 음성이 없을 때 엔진 기본 음성."""
        voice = self.config.voice_for(lang)
        if voice:
            return voice
        return f"{normalize_lang(lang)}-default"

    # -- 필수 구현 ----------------------------------------------------------
    @abstractmethod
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
        """문장 하나를 합성해 ``NarrationTrack`` 을 돌려준다.

        ``words`` 가 비어 있어도 된다. 비어 있으면 파이프라인이 글자 수 비례로 자막 타이밍을 만든다.
        """

    # -- 공용 헬퍼 ----------------------------------------------------------
    def resolve_voice(self, lang: str, voice: str | None) -> str:
        if voice:
            return voice
        explicit = self.config.voice_for(lang)
        if explicit:
            return explicit
        return self.default_voice(lang)

    def _prepare_path(self, out_path: str | Path) -> Path:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
