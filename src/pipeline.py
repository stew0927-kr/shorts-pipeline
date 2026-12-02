"""파이프라인 본체: StoryScript + Profile + lang -> output_{lang}.mp4.

흐름
    텍스트(언어별) -> TTS(NarrationTrack) -> 장면 길이 확정 -> 자막 큐 -> 렌더(SceneRender)
    -> FFmpeg 합성(자막/BGM/ducking) -> BuildResult

이 파일은 "순서"만 담당한다. 엔진 교체는 ``tts``/``renderer``/``composer`` 객체를 바꿔
끼우는 것으로 끝난다(생략하면 프로필과 기본 합성기로 만든다).
자막 큐 계산은 ``src.subtitles``, 합성은 ``src.composer``, 계약 객체는 ``src.models`` 에 있다.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Sequence

from .composer import Composer, create_composer
from .models import (
    BuildResult,
    NarrationTrack,
    RenderRequest,
    SceneRender,
    SceneSpec,
    StoryScript,
    SubtitleCue,
    SubtitleLayout,
    lang_primary,
    plan_audio_note,
    plan_from_meta,
    render_layout_from_meta,
    resolve_render_palette,
)
from .profile import Profile
from .providers.renderer import VisualRenderer, create_renderer
from .providers.tts import TTSProvider, create_tts

# 자막 큐 계산은 ``src.subtitles`` 에 있다. 예전 ``from src.pipeline import split_cues`` 를 쓰는
# 코드가 있어 이름은 여기서도 유지한다(재수출).
from .subtitles import split_cues  # noqa: F401  (하위 호환 재수출)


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
    #: 빌드가 실패했을 때 이번 빌드의 작업 폴더(반쪽 클립·자막·나레이션)를 지운다.
    clean_on_failure: bool = True
    dry_run: bool = False
    bgm: Path | None = None
    log: Callable[[str], None] = print
    voice_overrides: dict[str, str] = field(default_factory=dict)
    layout: SubtitleLayout | None = None  #: 화면 배치 override(없으면 대본 저장값 > 프로필)
    #: 고른 씬만 다시 렌더한다(부분 렌더). 비어 있으면 전체.
    scene_ids: list[str] = field(default_factory=list)
    #: 사람이 나눈 문장(언어 -> 씬 id -> 합칠 텍스트). 있으면 대본 narration 대신 이 문장으로 합성·자막한다.
    text_overrides: dict[str, dict[str, str]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 빌드
# ---------------------------------------------------------------------------
def output_path_for(
    script: StoryScript,
    profile: Profile,
    lang: str,
    out_dir: Path,
    scene_ids: Sequence[str] | None = None,
) -> Path:
    """출력 파일 경로. 부분 렌더(``scene_ids``)면 파일명에 컷 목록을 붙여 전체 렌더를 덮지 않는다."""
    name = profile.output_filename.format(lang=lang, slug=script.slug, profile=profile.name)
    path = out_dir / name
    if scene_ids:
        tag = "-".join(str(item) for item in scene_ids)[:80]
        path = out_dir / f"{path.stem}_partial_{tag}{path.suffix}"
    return path


def build_language(
    script: StoryScript,
    profile: Profile,
    lang: str,
    *,
    tts: TTSProvider | None = None,
    renderer: VisualRenderer | None = None,
    composer: Composer | None = None,
    options: BuildOptions | None = None,
) -> BuildResult:
    """한 언어를 빌드한다.

    엔진 주입: ``tts`` / ``renderer`` / ``composer`` 를 주면 그 객체를 쓰고, 생략하면
    프로필(``profile.tts.provider``, ``profile.renderer_name``)과 기본 합성기(ffmpeg)로 만든다.
    ``renderer_name`` 은 ``visual_renderer`` 가 있으면 그 이름이고, 없으면 ``renderer.name`` 이다.
    테스트·실험에서 가짜 엔진을 끼울 때 이 인자만 쓰면 된다.
    """
    options = options or BuildOptions()
    log = options.log
    tts = tts or create_tts(profile.tts.provider, profile.tts)
    injected_renderer = renderer is not None
    renderer = renderer or create_renderer(profile.renderer_name, profile.renderer)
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
    # 부분 렌더: 고른 씬만 TTS·자막·렌더한다(다시 만든 컷만 미리 보고 싶을 때).
    selected_scenes = list(script.scenes)
    requested_scene_ids = [str(item).strip() for item in options.scene_ids if str(item).strip()]
    if requested_scene_ids:
        known_ids = [scene.id for scene in script.scenes]
        unknown_ids = [item for item in requested_scene_ids if item not in known_ids]
        if unknown_ids:
            raise ValueError(
                f"대본에 없는 씬입니다: {', '.join(unknown_ids)} (사용 가능: {', '.join(known_ids)})"
            )
        wanted = set(requested_scene_ids)
        selected_scenes = [scene for scene in script.scenes if scene.id in wanted]
        warnings.append(
            f"부분 렌더: {len(selected_scenes)}/{len(script.scenes)}컷만 렌더합니다 "
            f"({', '.join(scene.id for scene in selected_scenes)})."
        )
    if not injected_renderer and profile.visual_renderer and profile.visual_renderer != profile.renderer.name:
        # 어떤 이름으로 렌더했는지 숨기지 않는다(profile.renderer_name 규칙).
        warnings.append(
            f"렌더러: 프로필 visual_renderer '{profile.visual_renderer}' 로 렌더했습니다 "
            f"(renderer.name '{profile.renderer.name}' 과 다릅니다)."
        )
    ok, reason = tts.available()
    if not ok:
        raise RuntimeError(f"TTS 공급자 '{tts.name}' 를 쓸 수 없습니다: {reason}")

    # 화면 배치: 요청 override > 프로젝트 저장값(meta.control_room.render) > 프로필 layout
    layout = SubtitleLayout.resolve(
        profile=profile.layout.to_dict() if hasattr(profile.layout, "to_dict") else None,
        saved=render_layout_from_meta(script.meta),
        override=options.layout,
    )
    log(
        f"[{lang}] 배치: 자막 y={layout.subtitle_y:.2f}"
        + (" · 원어 블러" if layout.blur_original_subtitles else "")
    )

    audio_suffix = getattr(tts, "audio_suffix", ".mp3")
    head = profile.audio.head_padding_s
    tail = profile.audio.tail_padding_s

    # BGM: 요청/CLI 값이 대본 값보다 우선. 파일이 없으면 소리 없이 나가지 않고 경고를 남긴다.
    bgm, bgm_warnings = _resolve_bgm(options.bgm, script, lang)
    warnings.extend(bgm_warnings)

    # 계획서(P2-2) 팔레트는 그 대본을 위해 만든 색이므로 프로필 색보다 우선하고,
    # audio 는 서술 정보라 실제 파일이 없어 "넣지 않았다"는 경고를 남긴다.
    plan_meta = plan_from_meta(script.meta)
    render_palette, palette_warnings = resolve_render_palette(profile.palette_with_defaults(), plan_meta)
    warnings.extend(palette_warnings)
    audio_note = plan_audio_note(plan_meta)
    if audio_note:
        warnings.append(audio_note)

    plans: list[ScenePlan] = []
    offset = 0.0
    overrides = _text_overrides_for(options, lang)
    for index, scene in enumerate(selected_scenes):
        text = overrides.get(scene.id) or script.text_for(scene, lang)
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
            output_path=output_path_for(script, profile, lang, out_dir, requested_scene_ids or None),
            duration_s=total,
            cues=cues,
            warnings=warnings,
            work_dir=work_dir,
        )

    out_path = output_path_for(script, profile, lang, out_dir, requested_scene_ids or None)
    output_existed = out_path.exists()
    try:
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
                layout=layout,
                palette=render_palette,
            )
            for index, plan in enumerate(plans)
        ]
        renderer.prepare(requests)
        for index, (plan, request) in enumerate(zip(plans, requests)):
            log(f"[{lang}] 렌더: {plan.scene.id} ({plan.duration_s:.2f}s)")
            plan.render = renderer.render(request)
            if plan.render.used_fallback:
                # 어탭터별 meta 키를 읽지 않고, 렌더러가 계약 필드에 남긴 폴백 사실만 본다.
                warnings.append(
                    f"{plan.scene.id}: '{plan.render.requested_renderer}' 대신 "
                    f"'{plan.render.renderer}' 로 렌더했습니다 ({plan.render.fallback_reason})"
                )

        composer = composer or create_composer(profile=profile, work_dir=work_dir)
        log(f"[{lang}] 합성: {out_path}")
        artifacts = composer.compose(
            [plan.render for plan in plans if plan.render],
            [plan.track for plan in plans if plan.track],
            cues,
            out_path,
            bgm=bgm,
            title=script.title_for(lang),
            layout=layout,
        )
        warnings.extend(getattr(artifacts, "warnings", []) or [])
    except Exception:
        # 실패하면 반쪽 클립·자막·wav 를 남기지 않는다(다음 빌드가 헷갈리지 않게).
        _cleanup_failed_build(work_dir, out_path, options, output_existed=output_existed)
        raise

    result = BuildResult(
        script_slug=script.slug,
        lang=lang,
        output_path=artifacts.output_path,
        duration_s=total,
        subtitle_path=artifacts.subtitle_path,
        narration_path=artifacts.narration_path,
        mix_path=artifacts.mix_path,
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
    composer: Composer | None = None,
    options: BuildOptions | None = None,
) -> list[BuildResult]:
    """여러 언어를 한 번에 빌드한다(같은 스크립트, 같은 프로필, 언어만 다르게)."""
    languages = list(langs or script.languages)
    results = []
    for lang in languages:
        results.append(
            build_language(
                script,
                profile,
                lang,
                tts=tts,
                renderer=renderer,
                composer=composer,
                options=options,
            )
        )
    return results


def _cleanup_failed_build(
    work_dir: Path,
    out_path: Path,
    options: BuildOptions,
    *,
    output_existed: bool,
) -> None:
    """실패한 빌드의 중간물을 정리한다(기존에 있던 멀쩡한 mp4 는 지우지 않는다)."""
    if options.clean_on_failure:
        shutil.rmtree(work_dir, ignore_errors=True)
    try:
        # 이번 빌드가 새로 만들었거나 0바이트로 남긴 출력은 반쪽 산출물이다.
        if out_path.exists() and (not output_existed or out_path.stat().st_size == 0):
            out_path.unlink()
    except OSError:
        pass


def _text_overrides_for(options: BuildOptions, lang: str) -> dict[str, str]:
    """이 언어에 적용할 씬 텍스트 override(없으면 빈 dict).

    키는 언어 코드(``ko``/``ko-kr``)이고, 정확한 코드 -> 주 언어 순으로 찾는다.
    """
    source = options.text_overrides or {}
    if not source:
        return {}
    exact = source.get(lang)
    if isinstance(exact, Mapping):
        return {str(key): str(value) for key, value in exact.items() if str(value).strip()}
    primary = lang_primary(lang)
    for code, value in source.items():
        if lang_primary(str(code)) == primary and isinstance(value, Mapping):
            return {str(key): str(text) for key, text in value.items() if str(text).strip()}
    return {}


def _resolve_bgm(
    requested: Path | None,
    script: StoryScript,
    lang: str,
) -> tuple[Path | None, list[str]]:
    """BGM 경로를 실제 파일로 해석한다. 요청(``--bgm``)이 대본보다 우선.

    찾지 못한 경로는 **조용히 버리지 않는다**. 경고 문장을 돌려주어 사용자가 "BGM 이 빠진
    영상"을 모른 채 내보내지 않게 한다. (BGM 은 선택 요소이므로 렌더를 실패시키지는 않는다.)
    """
    roots = [Path.cwd()]
    if requested is not None:
        path = _resolve_relative(Path(requested), roots)
        if path is None:
            return None, [f"BGM 파일을 찾지 못해 넣지 않았습니다: {requested}"]
        return path, []
    script_bgm = script.bgm_for(lang)
    if not script_bgm:
        return None, []
    path = _resolve_relative(Path(script_bgm), roots)
    if path is None:
        return None, [f"BGM 파일을 찾지 못해 넣지 않았습니다: {script_bgm}"]
    return path, []


def _resolve_relative(path: Path, roots: Sequence[Path]) -> Path | None:
    if path.is_absolute():
        return path if path.exists() else None
    for root in roots:
        candidate = root / path
        if candidate.exists():
            return candidate
    return path if path.exists() else None
