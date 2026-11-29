"""합성기 레지스트리.

``create_composer(profile=..., work_dir=...)`` 처럼 만든다. 새 합성기는 ``COMPOSERS`` 에
한 줄 추가하면 CLI/파이프라인/테스트가 같은 방식으로 고를 수 있다.

    from src.composer import create_composer
    composer = create_composer(profile=profile, work_dir=build_dir)
    artifacts = composer.compose(renders, tracks, cues, out_path)
"""

from __future__ import annotations

from pathlib import Path

from ..profile import Profile
from .base import Composer, ComposerError
from .ffmpeg_composer import ComposeError, FFmpegComposer, ass_time, display_width, wrap_cue_text

COMPOSERS: dict[str, type[Composer]] = {
    FFmpegComposer.name: FFmpegComposer,
    # "remote": RemoteComposer,   # 외부 영상 합성 서비스를 붙일 자리
}

ALIASES = {
    "default": FFmpegComposer.name,
    "ffmpeg_composer": FFmpegComposer.name,
    "ffmpeg-composer": FFmpegComposer.name,
}


def composer_names() -> list[str]:
    return sorted(COMPOSERS)


def create_composer(
    name: str | None = None,
    *,
    profile: Profile,
    work_dir: str | Path,
) -> Composer:
    """이름으로 합성기를 만든다(기본: ``ffmpeg``)."""
    key = (name or FFmpegComposer.name).strip().lower()
    key = ALIASES.get(key, key)
    if key not in COMPOSERS:
        raise ComposerError(f"알 수 없는 합성기: {name!r} (사용 가능: {', '.join(composer_names())})")
    return COMPOSERS[key](profile, work_dir)


__all__ = [
    "COMPOSERS",
    "ComposeError",
    "Composer",
    "ComposerError",
    "FFmpegComposer",
    "ass_time",
    "composer_names",
    "create_composer",
    "display_width",
    "wrap_cue_text",
]
