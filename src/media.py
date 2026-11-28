"""FFmpeg/FFprobe 탐색과 미디어 길이 측정.

모든 외부 실행은 이 모듈을 지나간다. ffmpeg 가 없는 환경에서도 테스트가 돌도록
"있는지 확인"과 "없으면 명확한 오류"를 분리해 둔다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Sequence

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


class MediaError(RuntimeError):
    """ffmpeg 실행 실패, 파일 없음, 길이 측정 실패 등."""


def find_ffmpeg() -> str | None:
    """``SHORTS_FFMPEG`` -> PATH -> imageio-ffmpeg 번들 바이너리 순으로 찾는다."""
    override = os.environ.get("SHORTS_FFMPEG") or os.environ.get("FFMPEG_BIN")
    if override:
        return override if Path(override).exists() or shutil.which(override) else None
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:  # 선택 의존성: pip install imageio-ffmpeg
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # pragma: no cover - 설치되지 않은 환경
        return None


def find_ffprobe() -> str | None:
    override = os.environ.get("SHORTS_FFPROBE")
    if override and Path(override).exists():
        return override
    return shutil.which("ffprobe")


def has_ffmpeg() -> bool:
    return find_ffmpeg() is not None


def ffmpeg_path() -> str:
    path = find_ffmpeg()
    if not path:
        raise MediaError(
            "ffmpeg 를 찾을 수 없습니다. `brew install ffmpeg` / `apt install ffmpeg` / "
            "`winget install Gyan.FFmpeg` 중 하나로 설치하거나, `pip install imageio-ffmpeg` 로 번들 바이너리를 쓰세요."
        )
    return path


def run(cmd: Sequence[str], *, timeout: int = 1800, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        list(cmd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        timeout=timeout,
    )
    if check and proc.returncode != 0:
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-12:])
        raise MediaError(f"명령 실패 ({proc.returncode}): {' '.join(cmd[:4])} ...\n{tail}")
    return proc


def run_ffmpeg(args: Sequence[str], *, timeout: int = 1800) -> None:
    """``ffmpeg -hide_banner -y <args>`` 를 실행한다."""
    run([ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", *args], timeout=timeout)


def wav_duration(path: str | Path) -> float | None:
    """wave 모듈로 바로 읽을 수 있는 WAV 의 길이(초)."""
    try:
        with wave.open(str(path), "rb") as handle:
            rate = handle.getframerate() or 1
            return handle.getnframes() / float(rate)
    except Exception:
        return None


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def probe_duration(path: str | Path) -> float:
    """오디오/영상 파일의 길이(초). ffprobe -> ffmpeg stderr -> wave 순으로 시도."""
    path = Path(path)
    if not path.exists():
        raise MediaError(f"파일이 없습니다: {path}")
    if path.suffix.lower() == ".wav":
        duration = wav_duration(path)
        if duration is not None:
            return duration

    ffprobe = find_ffprobe()
    if ffprobe:
        proc = run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            check=False,
        )
        if proc.returncode == 0:
            try:
                value = float(json.loads(proc.stdout)["format"]["duration"])
                if value > 0:
                    return value
            except Exception:
                pass

    proc = run([ffmpeg_path(), "-hide_banner", "-i", str(path)], check=False)
    match = _DURATION_RE.search(proc.stderr or "")
    if match:
        hours, minutes, seconds = int(match.group(1)), int(match.group(2)), float(match.group(3))
        return hours * 3600 + minutes * 60 + seconds
    raise MediaError(f"길이를 읽을 수 없습니다: {path}")


def probe_media(path: str | Path) -> dict:
    """``{'duration_s': float, 'video': {...}|None, 'audio': {...}|None}`` 요약."""
    path = Path(path)
    result: dict = {"duration_s": None, "video": None, "audio": None, "size_bytes": path.stat().st_size if path.exists() else 0}
    ffprobe = find_ffprobe()
    if ffprobe:
        proc = run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration,size",
                "-show_streams",
                "-of",
                "json",
                str(path),
            ],
            check=False,
        )
        if proc.returncode == 0:
            data = json.loads(proc.stdout or "{}")
            try:
                result["duration_s"] = float(data.get("format", {}).get("duration") or 0.0) or None
            except Exception:
                result["duration_s"] = None
            for stream in data.get("streams", []):
                kind = stream.get("codec_type")
                if kind == "video" and result["video"] is None:
                    result["video"] = {
                        "codec": stream.get("codec_name"),
                        "width": stream.get("width"),
                        "height": stream.get("height"),
                        "fps": stream.get("r_frame_rate"),
                        "frames": stream.get("nb_frames"),
                    }
                elif kind == "audio" and result["audio"] is None:
                    result["audio"] = {
                        "codec": stream.get("codec_name"),
                        "sample_rate": stream.get("sample_rate"),
                        "channels": stream.get("channels"),
                    }
            if result["duration_s"] is None:
                try:
                    result["duration_s"] = probe_duration(path)
                except MediaError:
                    result["duration_s"] = None
            return result
    # ffprobe 가 없을 때: ffmpeg -i 의 stderr 에서 최소한의 정보만 읽는다.
    proc = run([ffmpeg_path(), "-hide_banner", "-i", str(path)], check=False)
    err = proc.stderr or ""
    if result["duration_s"] is None:
        match = _DURATION_RE.search(err)
        if match:
            result["duration_s"] = int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))
    video_match = re.search(r"Video: (\w+).*?(\d{2,5})x(\d{2,5})", err)
    if video_match and result["video"] is None:
        result["video"] = {
            "codec": video_match.group(1),
            "width": int(video_match.group(2)),
            "height": int(video_match.group(3)),
            "fps": None,
            "frames": None,
        }
    audio_match = re.search(r"Audio: (\w+).*?(\d{4,6}) Hz, (mono|stereo|\d+ channels)", err)
    if audio_match and result["audio"] is None:
        result["audio"] = {
            "codec": audio_match.group(1),
            "sample_rate": int(audio_match.group(2)),
            "channels": audio_match.group(3),
        }
    return result


def is_image(path: str | Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_SUFFIXES


def escape_filter_path(path: str | Path) -> str:
    """ffmpeg 필터 인자에 넣을 경로 이스케이프 (``:``, ``,``, ``'``, ``\\``, ``[``, ``]``)."""
    text = str(path).replace("\\", "/")
    for char in ("\\", ":", "'", ",", "[", "]", ";"):
        text = text.replace(char, "\\" + char)
    return text


def still_to_clip(
    still: str | Path,
    out: str | Path,
    *,
    duration_s: float,
    fps: int,
    size: tuple[int, int],
    crf: int = 20,
    preset: str = "medium",
    zoom: float = 1.06,
    fade_in_s: float = 0.0,
    fade_out_s: float = 0.0,
    fps_source: int = 30,
) -> Path:
    """스틸 한 장을 살짝 밀어 넣는(켄번즈) 클립으로 만든다.

    렌더러가 클립을 직접 만들지 못할 때(스틸만 있는 기본 렌더러, 정지컷) 쓰는 공통 경로.
    """
    width, height = size
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames = max(1, int(round(duration_s * fps)))
    filters = [
        f"scale={width}:{height}:force_original_aspect_ratio=increase",
        f"crop={width}:{height}",
        (
            "zoompan="
            f"z='min(1+{max(0.0, zoom - 1.0):.6f}*on/{max(1, frames - 1)},{zoom:.4f})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={width}x{height}:fps={fps}"
        ),
        "format=yuv420p",
    ]
    if fade_in_s > 0:
        filters.append(f"fade=t=in:st=0:d={fade_in_s:.2f}")
    if fade_out_s > 0:
        start = max(0.0, duration_s - fade_out_s)
        filters.append(f"fade=t=out:st={start:.2f}:d={fade_out_s:.2f}")
    run_ffmpeg(
        [
            "-loop",
            "1",
            "-framerate",
            str(fps_source),
            "-i",
            str(still),
            "-t",
            f"{duration_s:.3f}",
            "-vf",
            ",".join(filters),
            "-r",
            str(fps),
            "-frames:v",
            str(frames),
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            str(crf),
            "-preset",
            preset,
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out),
        ]
    )
    return out


def silence_wav(out: str | Path, duration_s: float, *, sample_rate: int = 48000, channels: int = 2) -> Path:
    """무음 WAV 생성(테스트·오프라인 프리뷰용)."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame_count = max(1, int(round(duration_s * sample_rate)))
    with wave.open(str(out), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00\x00" * frame_count * channels)
    return out
