"""파이프라인 본체: StoryScript + Profile + lang -> output_{lang}.mp4.

흐름
    텍스트(언어별) -> TTS(NarrationTrack) -> 장면 길이 확정 -> 자막 큐 -> 렌더(SceneRender)
    -> FFmpeg 합성(자막/BGM/ducking) -> BuildResult

이 파일은 "순서"만 담당한다. 엔진 교체는 ``tts``/``renderer`` 객체를 바꿔 끼우는 것으로 끝난다.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from .composer.ffmpeg_composer import FFmpegComposer, display_width
from .models import (
    BuildResult,
    NarrationTrack,
    SceneRender,
    SceneSpec,
    StoryScript,
    SubtitleCue,
    WordTiming,
    lang_primary,
)
from .profile import Profile
from .providers.renderer import VisualRenderer, create_renderer
from .providers.renderer.base import RenderRequest
from .providers.tts import TTSProvider, create_tts

#: 자막 한 덩어리의 최대 표시 폭(줄 폭 x 줄 수)을 넘으면 큐를 쪼갠다.
MIN_CUE_S = 0.7
MAX_CUE_GAP_S = 0.55

SENTENCE_END = re.compile(r"[.!?。！？…]['\"”’)\]]*$")


@dataclass
class ScenePlan:
    """한 장면의 확정된 타임라인."""

    scene: SceneSpec
    text: str
    duration_s: float
    narration_s: float = 0.0
    track: NarrationTrack | None = None
    render: SceneRender | None = None
    offset_s: float = 0.0

    @property
    def id(self) -> str:
        return self.scene.id


@dataclass
class BuildOptions:
    work_dir: Path | None = None
    out_dir: Path | None = None
    make_clips: bool = True
    keep_work: bool = True
    dry_run: bool = False
    bgm: Path | None = None
    log: Callable[[str], None] = print
    voice_overrides: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 자막 타이밍
# ---------------------------------------------------------------------------
def split_cues(
    text: str,
    duration_s: float,
    *,
    offset_s: float = 0.0,
    words: Sequence[WordTiming] | None = None,
    max_chars_per_line: int = 16,
    max_lines: int = 2,
) -> list[SubtitleCue]:
    """문장을 자막 큐로 나누고, 단어 타임스탬프가 있으면 그 시간에 맞춘다.

    단어 타임스탬프가 없으면 글자 수 비례로 나눈다(음성 길이는 이미 알고 있으므로 충분히 정확하다).
    """
    text = " ".join((text or "").split())
    if not text or duration_s <= 0:
        return []

    width_limit = max(8, max_chars_per_line * max_lines)
    units = _split_units(text, width_limit, max_chars_per_line)
    spans = _word_spans(text, words) if words else []

    cues: list[SubtitleCue] = []
    for unit_text, char_start, char_end in units:
        start = _time_at(char_start, text, duration_s, spans)
        end = _time_at(char_end, text, duration_s, spans)
        if end - start < MIN_CUE_S:
            end = min(duration_s, start + MIN_CUE_S)
        cues.append(SubtitleCue(round(offset_s + start, 3), round(offset_s + end, 3), unit_text))

    # 겹침/역전 정리 + 마지막 큐가 나레이션 끝을 넘지 않게.
    cleaned: list[SubtitleCue] = []
    for index, cue in enumerate(cues):
        start = max(0.0, cue.start_s - offset_s)
        end = max(start + MIN_CUE_S * 0.6, cue.end_s - offset_s)
        if index + 1 < len(cues):
            next_start = max(0.0, cues[index + 1].start_s - offset_s)
            end = min(end, next_start)
        end = min(end, duration_s)
        if end - start < 0.25:
            end = min(duration_s, start + 0.25)
        cleaned.append(SubtitleCue(round(offset_s + start, 3), round(offset_s + end, 3), cue.text))
    return cleaned


def _split_units(text: str, width_limit: float, per_line: int) -> list[tuple[str, int, int]]:
    """(큐 텍스트, 시작 글자 인덱스, 끝 글자 인덱스) 목록.

    문장 -> 줄(``per_line`` 폭) -> 큐(``max_lines`` 줄) 순으로 묶는다. 합성기의 줄바꿈과
    같은 규칙을 쓰기 때문에, 큐가 두 줄을 넘어 말줄임으로 잘리는 일이 거의 없다.
    """
    max_lines = max(1, int(round(width_limit / max(1, per_line))))
    units: list[tuple[str, int, int]] = []
    cursor = 0
    for sentence in _sentences(text):
        start = text.index(sentence, cursor)
        cursor = start + len(sentence)
        lines = _wrap_lines(sentence, per_line)
        group: list[tuple[str, int, int]] = []
        for line in lines:
            if group and len(group) >= max_lines:
                units.append(_join_group(group, start))
                group = []
            group.append(line)
        if group:
            units.append(_join_group(group, start))
    return [unit for unit in units if unit[0].strip()]


def _join_group(group: list[tuple[str, int, int]], base: int = 0) -> tuple[str, int, int]:
    offset = base + group[0][1]
    last = group[-1]
    text = " ".join(line for line, _, _ in group)
    return (text, offset, base + last[2])


def _sentences(text: str) -> list[str]:
    """문장부호 뒤에 공백이나 끝이 올 때만 문장을 끊는다(소수점·약어 오분할 방지)."""
    out: list[str] = []
    current = ""
    for index, char in enumerate(text):
        current += char
        if char in ".!?。！？…":
            following = text[index + 1] if index + 1 < len(text) else ""
            if following == "" or following.isspace():
                if SENTENCE_END.search(current.strip()):
                    out.append(current.strip())
                    current = ""
    if current.strip():
        out.append(current.strip())
    return [sentence for sentence in out if sentence]


def _wrap_lines(text: str, per_line: float) -> list[tuple[str, int, int]]:
    """폭 제한에 맞춰 줄을 나눈다: (줄 텍스트, 원문 내 시작, 끝)."""
    lines: list[tuple[str, int, int]] = []
    words: list[tuple[str, int, int]] = []
    for match in re.finditer(r"\S+", text):
        word = match.group(0)
        start = match.start()
        if display_width(word) > per_line:
            # 공백 없는 긴 토큰은 글자 단위로 쪼갠다.
            chunk = ""
            chunk_start = start
            for index, char in enumerate(word):
                if display_width(chunk + char) > per_line and chunk:
                    lines.append((chunk, chunk_start, chunk_start + index))
                    chunk = char
                    chunk_start = start + index
                else:
                    chunk += char
            if chunk:
                lines.append((chunk, chunk_start, start + len(word)))
            continue
        candidate = " ".join([w for w, _, _ in words] + [word])
        if words and display_width(candidate) > per_line:
            lines.append((" ".join(w for w, _, _ in words), words[0][1], words[-1][2]))
            words = [(word, start, start + len(word))]
        else:
            words.append((word, start, start + len(word)))
    if words:
        lines.append((" ".join(w for w, _, _ in words), words[0][1], words[-1][2]))
    return lines


def _word_spans(text: str, words: Sequence[WordTiming]) -> list[tuple[int, int, float, float]]:
    """단어 타임스탬프를 원문 글자 구간에 맞춘다: (시작 글자, 끝 글자, 시작 초, 끝 초)."""
    spans: list[tuple[int, int, float, float]] = []
    cursor = 0
    for word in words:
        token = (word.word or "").strip()
        if not token:
            continue
        index = text.find(token, cursor)
        if index < 0:
            index = text.find(token)
        if index < 0:
            continue
        end = index + len(token)
        spans.append((index, end, float(word.start_s), float(word.end_s)))
        cursor = end
    return spans


def _time_at(char_index: int, text: str, duration_s: float, spans: Sequence[tuple[int, int, float, float]]) -> float:
    """원문 글자 위치 -> 초. 단어 내부는 선형 보간, 단어 밖은 가장 가까운 단어 경계."""
    if not spans:
        cleaned = sum(1 for c in text if not c.isspace()) or 1
        before = sum(1 for c in text[:char_index] if not c.isspace())
        return duration_s * before / cleaned
    if char_index <= spans[0][0]:
        return max(0.0, spans[0][2])
    if char_index >= spans[-1][1]:
        return min(duration_s, spans[-1][3])
    for start, end, t_start, t_end in spans:
        if start <= char_index <= end:
            span = max(1, end - start)
            ratio = (char_index - start) / span
            return t_start + (t_end - t_start) * ratio
    previous = spans[0]
    for span in spans:
        if span[1] <= char_index:
            previous = span
        else:
            break
    return previous[3]


# ---------------------------------------------------------------------------
# 빌드
# ---------------------------------------------------------------------------
def output_path_for(script: StoryScript, profile: Profile, lang: str, out_dir: Path) -> Path:
    name = profile.output_filename.format(lang=lang, slug=script.slug, profile=profile.name)
    return out_dir / name


def build_language(
    script: StoryScript,
    profile: Profile,
    lang: str,
    *,
    tts: TTSProvider | None = None,
    renderer: VisualRenderer | None = None,
    options: BuildOptions | None = None,
) -> BuildResult:
    options = options or BuildOptions()
    log = options.log
    tts = tts or create_tts(profile.tts.provider, profile.tts)
    renderer = renderer or create_renderer(profile.renderer.name, profile.renderer)
    if options.dry_run and tts.name != "silent":
        # 드라이런은 네트워크/크레딧 없이 시간만 어림한다.
        tts = create_tts("silent", profile.tts)

    lang = lang.lower()
    work_dir = Path(options.work_dir or Path(profile.work_dir) / script.slug / lang)
    out_dir = Path(options.out_dir or profile.output_dir)
    audio_dir = work_dir / "narration"
    render_dir = work_dir / "scenes"
    if not options.dry_run:
        audio_dir.mkdir(parents=True, exist_ok=True)
        render_dir.mkdir(parents=True, exist_ok=True)

    warnings = script.validate()
    ok, reason = tts.available()
    if not ok:
        raise RuntimeError(f"TTS 공급자 '{tts.name}' 를 쓸 수 없습니다: {reason}")

    audio_suffix = getattr(tts, "audio_suffix", ".mp3")
    head = profile.audio.head_padding_s
    tail = profile.audio.tail_padding_s

    plans: list[ScenePlan] = []
    offset = 0.0
    for index, scene in enumerate(script.scenes):
        text = script.text_for(scene, lang)
        voice = options.voice_overrides.get(lang) or options.voice_overrides.get(lang_primary(lang))
        log(f"[{lang}] {index + 1}/{len(script.scenes)} 합성: {scene.id} ({len(text)}자)")
        if options.dry_run and hasattr(tts, "speak_seconds"):
            # 드라이런은 파일을 만들지 않고 발화 시간만 어림한다.
            estimate = float(tts.speak_seconds(text, lang))
            track = NarrationTrack(
                lang=lang,
                duration_s=estimate,
                audio_path=None,
                voice=voice or "",
                provider=tts.name,
                meta={"estimate": True},
            )
        else:
            track = tts.synthesize(
                text,
                lang,
                audio_dir / f"{index:02d}_{scene.id}{audio_suffix}",
                voice=voice,
            )
        narration_s = float(track.duration_s)
        duration = head + narration_s + tail
        if scene.duration_hint_s:
            duration = max(duration, float(scene.duration_hint_s))
        plan = ScenePlan(
            scene=scene,
            text=text,
            duration_s=round(duration, 3),
            narration_s=narration_s,
            track=track,
            offset_s=round(offset, 3),
        )
        plans.append(plan)
        offset = round(offset + plan.duration_s, 3)

    total = round(sum(plan.duration_s for plan in plans), 3)

    # 자막 큐(전체 타임라인 기준)
    cues: list[SubtitleCue] = []
    if profile.subtitles.enabled:
        for plan in plans:
            scene_cues = split_cues(
                plan.text,
                plan.narration_s,
                offset_s=plan.offset_s + head,
                words=plan.track.words if plan.track else None,
                max_chars_per_line=profile.subtitles.max_chars_per_line,
                max_lines=profile.subtitles.max_lines,
            )
            scene_end = plan.offset_s + plan.duration_s
            for cue in scene_cues:
                cues.append(SubtitleCue(cue.start_s, min(cue.end_s, scene_end), cue.text))

    if options.dry_run:
        log(f"[{lang}] 드라이런: {len(plans)}장면, 예상 {total:.1f}s (합성/렌더 생략)")
        return BuildResult(
            script_slug=script.slug,
            lang=lang,
            output_path=output_path_for(script, profile, lang, out_dir),
            duration_s=total,
            cues=cues,
            warnings=warnings,
            work_dir=work_dir,
        )

    requests = [
        RenderRequest.from_profile(
            plan.scene,
            lang,
            plan.duration_s,
            render_dir,
            profile,
            script_title=script.title_for(lang),
            index=index,
            total=len(plans),
            make_clip=options.make_clips,
            subtitle_text=plan.text,
        )
        for index, plan in enumerate(plans)
    ]
    renderer.prepare(requests)
    for index, (plan, request) in enumerate(zip(plans, requests)):
        log(f"[{lang}] 렌더: {plan.scene.id} ({plan.duration_s:.2f}s)")
        plan.render = renderer.render(request)
        if plan.render.meta.get("fallback"):
            warnings.append(
                f"{plan.scene.id}: papercraft 대신 '{plan.render.meta['fallback']}' 로 렌더했습니다 "
                f"({plan.render.meta.get('papercraft_error') or plan.render.meta.get('papercraft_unavailable')})"
            )

    bgm = options.bgm
    if bgm is None:
        script_bgm = script.bgm_for(lang)
        if script_bgm:
            bgm = _resolve_relative(Path(script_bgm), [Path.cwd()])
    composer = FFmpegComposer(profile, work_dir)
    out_path = output_path_for(script, profile, lang, out_dir)
    log(f"[{lang}] 합성: {out_path}")
    composer.compose(
        [plan.render for plan in plans if plan.render],
        [plan.track for plan in plans if plan.track],
        cues,
        out_path,
        bgm=bgm,
        title=script.title_for(lang),
    )

    result = BuildResult(
        script_slug=script.slug,
        lang=lang,
        output_path=out_path,
        duration_s=total,
        subtitle_path=composer.last_ass,
        narration_path=composer.last_narration,
        mix_path=composer.last_mix,
        scenes=[plan.render for plan in plans if plan.render],
        cues=cues,
        warnings=warnings,
        work_dir=work_dir,
    )
    if not options.keep_work:
        shutil.rmtree(work_dir, ignore_errors=True)
        result.work_dir = None
    return result


def build(
    script: StoryScript,
    profile: Profile,
    langs: Sequence[str] | None = None,
    *,
    tts: TTSProvider | None = None,
    renderer: VisualRenderer | None = None,
    options: BuildOptions | None = None,
) -> list[BuildResult]:
    """여러 언어를 한 번에 빌드한다(같은 스크립트, 같은 프로필, 언어만 다르게)."""
    languages = list(langs or script.languages)
    results = []
    for lang in languages:
        results.append(build_language(script, profile, lang, tts=tts, renderer=renderer, options=options))
    return results


def _resolve_relative(path: Path, roots: Sequence[Path]) -> Path | None:
    if path.is_absolute():
        return path if path.exists() else None
    for root in roots:
        candidate = root / path
        if candidate.exists():
            return candidate
    return path if path.exists() else None
