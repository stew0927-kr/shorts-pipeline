"""합성기(Composer) 인터페이스.

장면 렌더 + 나레이션 + 자막 큐를 받아 최종 ``output_{lang}.mp4`` 를 만든다.

    class MyComposer(Composer):
        name = "my_composer"
        def compose(self, renders, tracks, cues, out_path, *, bgm=None, title="", layout=None) -> ComposeArtifacts: ...

``layout``(``models.SubtitleLayout``)은 자막 세로 위치와 원어 자막 블러 상자다. 합성기가
그 값을 모르는 백엔드라도 받아 주기만 하면 된다(무시해도 빌드는 깨지지 않는다).

기본 구현은 ``FFmpegComposer``(libass 자막 burn-in, BGM ducking) 하나뿐이다. 다른 백엔드
(예: 외부 영상 합성 서비스)를 붙일 때는 이 인터페이스를 구현하고 레지스트리
(``src/composer/__init__.py``)에 한 줄 추가한 뒤 ``create_composer("이름")`` 으로 만든다.
파이프라인은 이 인터페이스만 알기 때문에 합성기를 바꿔도 빌드 순서는 그대로다.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from ..models import ComposeArtifacts, NarrationTrack, SceneRender, SubtitleCue, SubtitleLayout

if TYPE_CHECKING:  # 타입 힌트만 필요하다(순환 import 방지).
    from ..profile import Profile


class ComposerError(RuntimeError):
    """합성 단계 실패(자막 필터 없음, 클립 길이 불일치, ffmpeg 오류 등)."""


class Composer(ABC):
    name: str = "base"

    def __init__(self, profile: "Profile", work_dir: str | Path) -> None:
        self.profile = profile
        self.work_dir = Path(work_dir)

    @abstractmethod
    def compose(
        self,
        renders: Sequence[SceneRender],
        tracks: Sequence[NarrationTrack],
        cues: Sequence[SubtitleCue],
        out_path: str | Path,
        *,
        bgm: str | Path | None = None,
        title: str = "",
        layout: SubtitleLayout | None = None,
    ) -> ComposeArtifacts:
        """장면/나레이션/자막을 합쳐 최종 파일을 만들고 산출물 경로를 돌려준다."""


__all__ = ["Composer", "ComposerError"]
