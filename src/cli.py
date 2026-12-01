"""명령줄 진입점.

    python -m src.cli build  --script examples/myth_zeus_sample.json --profile myth_papercraft --lang ko en
    python -m src.cli build  --script examples/myth_zeus_sample.json --dry-run      # 네트워크 없이 타임라인만
    python -m src.cli voices --provider edge_tts --lang ko
    python -m src.cli inspect --script examples/myth_zeus_sample.json --profile myth_papercraft
    python -m src.cli profiles
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .media import has_ffmpeg
from .models import ScriptError, StoryScript
from .pipeline import BuildOptions, build_language, output_path_for
from .profile import ProfileError, list_profiles, load_profile
from .providers.renderer import create_renderer, renderer_names
from .providers.tts import create_tts, provider_names

VERSION = "0.1.0"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.cli",
        description="릴스/쇼츠 반자동 제작 파이프라인 (대본 JSON + 프로필 -> output_{lang}.mp4)",
    )
    parser.add_argument("--version", action="version", version=f"shorts-pipeline {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    # -- build -------------------------------------------------------------
    b = sub.add_parser("build", help="대본을 영상으로 빌드")
    b.add_argument("--script", required=True, help="StoryScript JSON 경로")
    b.add_argument("--profile", default="default", help="프로필 이름 또는 YAML 경로 (기본: default)")
    b.add_argument("--lang", dest="langs", action="append", default=None, help="출력 언어(여러 번 지정 가능). 생략 시 대본의 모든 언어")
    b.add_argument("--out-dir", default=None, help="출력 폴더(기본: 프로필 output.dir)")
    b.add_argument("--work-dir", default=None, help="중간 산출물 폴더(기본: 프로필 output.work_dir/<slug>/<lang>)")
    b.add_argument("--tts", default=None, help=f"TTS 공급자: {', '.join(provider_names())}")
    b.add_argument("--renderer", default=None, help=f"비주얼 렌더러: {', '.join(renderer_names())}")
    b.add_argument("--voice", action="append", default=None, metavar="LANG=VOICE", help="언어별 음성 덮어쓰기 (예: ko=ko-KR-InJoonNeural)")
    b.add_argument("--bgm", default=None, help="BGM 파일 경로(대본 bgm 보다 우선)")
    b.add_argument("--dry-run", action="store_true", help="합성/렌더 없이 타임라인만 계산(무음 추정, 네트워크 없음)")
    b.add_argument("--stills-only", action="store_true", help="장면 클립 대신 스틸만 렌더(빠른 프리뷰)")
    b.add_argument("--clean", action="store_true", help="빌드 후 중간 산출물 삭제")
    b.add_argument("--quiet", action="store_true", help="진행 로그 숨김")
    b.add_argument("--json", action="store_true", help="결과를 JSON 으로 출력")

    # -- voices ------------------------------------------------------------
    v = sub.add_parser("voices", help="TTS 음성 목록")
    v.add_argument("--provider", default="edge_tts", help=f"TTS 공급자: {', '.join(provider_names())}")
    v.add_argument("--lang", default=None, help="언어 필터(예: ko, en-US)")
    v.add_argument("--limit", type=int, default=40)
    v.add_argument("--json", action="store_true")

    # -- inspect -----------------------------------------------------------
    i = sub.add_parser("inspect", help="대본/프로필 해석 결과와 예상 타임라인 확인")
    i.add_argument("--script", required=True)
    i.add_argument("--profile", default="default")
    i.add_argument("--lang", dest="langs", action="append", default=None)
    i.add_argument("--json", action="store_true")

    # -- profiles ----------------------------------------------------------
    p = sub.add_parser("profiles", help="사용 가능한 프로필 목록")
    p.add_argument("--json", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "build": _cmd_build,
        "voices": _cmd_voices,
        "inspect": _cmd_inspect,
        "profiles": _cmd_profiles,
    }
    try:
        return handlers[args.command](args)
    except (ScriptError, ProfileError, RuntimeError, FileNotFoundError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1


# ---------------------------------------------------------------------------
def _cmd_build(args: argparse.Namespace) -> int:
    script = StoryScript.from_json(args.script)
    profile = load_profile(args.profile)
    langs = [lang.lower() for lang in (args.langs or script.languages)]
    unknown = [lang for lang in langs if lang not in script.languages]
    if unknown:
        print(f"경고: 대본에 없는 언어는 기본 언어로 대체됩니다: {', '.join(unknown)}", file=sys.stderr)

    tts = create_tts(args.tts, profile.tts) if args.tts else None
    renderer = create_renderer(args.renderer, profile.renderer) if args.renderer else None
    if not args.dry_run and renderer is not None:
        ok, reason = renderer.available()
        if not ok:
            print(f"경고: 렌더러 '{renderer.name}' 준비 안 됨: {reason}", file=sys.stderr)
    if not args.dry_run and not has_ffmpeg():
        print("오류: ffmpeg 가 필요합니다(설치 후 다시 실행하거나 --dry-run).", file=sys.stderr)
        return 2
    if args.bgm and not Path(args.bgm).is_file():
        # 렌더·합성 단계까지 가서야 실패하거나, 조용히 BGM 없는 영상이 나가는 일을 막는다.
        print(f"오류: BGM 파일을 찾을 수 없습니다: {args.bgm}", file=sys.stderr)
        return 2

    overrides: dict[str, str] = {}
    for item in args.voice or []:
        if "=" not in item:
            print(f"오류: --voice 는 LANG=VOICE 형식이어야 합니다: {item}", file=sys.stderr)
            return 2
        key, value = item.split("=", 1)
        overrides[key.strip().lower()] = value.strip()

    options = BuildOptions(
        work_dir=Path(args.work_dir) if args.work_dir else None,
        out_dir=Path(args.out_dir) if args.out_dir else None,
        make_clips=not args.stills_only,
        keep_work=not args.clean,
        dry_run=args.dry_run,
        bgm=Path(args.bgm) if args.bgm else None,
        log=(lambda *_: None) if args.quiet else print,
        voice_overrides=overrides,
    )

    results = []
    for lang in langs:
        results.append(build_language(script, profile, lang, tts=tts, renderer=renderer, options=options))

    if args.json:
        print(json.dumps([result.to_dict() for result in results], ensure_ascii=False, indent=2))
        return 0

    for result in results:
        print("")
        count = f"{len(result.scenes)}장면" if result.scenes else "드라이런(장면 렌더 생략)"
        print(f"■ {result.lang}  {result.duration_s:.1f}s  {count}")
        print(f"  출력: {result.output_path}")
        if result.subtitle_path:
            print(f"  자막: {result.subtitle_path}")
        if result.work_dir:
            print(f"  작업: {result.work_dir}")
        for warning in result.warnings:
            print(f"  ! {warning}")
    return 0


def _cmd_voices(args: argparse.Namespace) -> int:
    provider = create_tts(args.provider)
    ok, reason = provider.available()
    if not ok:
        print(f"오류: {reason}", file=sys.stderr)
        return 1
    voices = provider.voices(args.lang)
    if args.json:
        print(json.dumps(voices[: args.limit], ensure_ascii=False, indent=2))
        return 0
    print(f"{provider.name}: {len(voices)}개 음성" + (f" ({args.lang})" if args.lang else ""))
    for voice in voices[: args.limit]:
        print(f"  {voice.get('name'):38s} {voice.get('locale') or '':8s} {voice.get('gender') or ''}")
    if len(voices) > args.limit:
        print(f"  ... {len(voices) - args.limit}개 더 (--limit)")
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    script = StoryScript.from_json(args.script)
    profile = load_profile(args.profile)
    langs = [lang.lower() for lang in (args.langs or script.languages)]
    payload = {
        "script": {
            "slug": script.slug,
            "title": script.title.to_dict(),
            "default_lang": script.default_lang,
            "languages": script.languages,
            "scenes": len(script.scenes),
        },
        "profile": {
            "name": profile.name,
            "size": f"{profile.video.width}x{profile.video.height}",
            "fps": profile.video.fps,
            "tts": profile.tts.provider,
            "renderer": profile.renderer.name,
            "voices": {lang: profile.tts.voice_for(lang) for lang in langs},
            "subtitle_font": profile.subtitles.font_name,
            "bgm_gain_db": profile.audio.bgm_gain_db,
            "ducking": profile.audio.ducking.enabled,
        },
        "timeline": {},
        "warnings": script.validate(),
    }
    for lang in langs:
        result = build_language(script, profile, lang, options=BuildOptions(dry_run=True, log=lambda *_: None))
        payload["timeline"][lang] = {
            "duration_s": result.duration_s,
            "output": str(result.output_path) if args.langs else output_path_for(script, profile, lang, Path(profile.output_dir)).name,
            "cues": [cue.to_dict() for cue in result.cues],
        }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(f"대본 {script.slug} · {len(script.scenes)}장면 · 언어 {', '.join(script.languages)}")
    print(f"프로필 {profile.name} · {profile.video.width}x{profile.video.height}@{profile.video.fps} · "
          f"TTS {profile.tts.provider} · 렌더러 {profile.renderer.name}")
    for lang in langs:
        item = payload["timeline"][lang]
        print(f"  [{lang}] {item['duration_s']:.1f}s · 자막 {len(item['cues'])}줄")
        for cue in item["cues"][:4]:
            print(f"     {cue['start_s']:6.2f}-{cue['end_s']:6.2f}  {cue['text']}")
        if len(item["cues"]) > 4:
            print(f"     ... {len(item['cues']) - 4}줄 더")
    for warning in payload["warnings"]:
        print(f"  ! {warning}")
    return 0


def _cmd_profiles(args: argparse.Namespace) -> int:
    entries = []
    for path in list_profiles():
        try:
            profile = load_profile(path)
            entries.append(
                {
                    "name": profile.name,
                    "path": str(path),
                    "description": profile.description,
                    "size": f"{profile.video.width}x{profile.video.height}",
                    "renderer": profile.renderer.name,
                    "voices": profile.tts.voice_by_lang,
                }
            )
        except ProfileError as exc:
            entries.append({"name": path.stem, "path": str(path), "error": str(exc)})
    if args.json:
        print(json.dumps(entries, ensure_ascii=False, indent=2))
        return 0
    for entry in entries:
        print(f"{entry['name']:18s} {entry.get('size', ''):10s} {entry.get('renderer', ''):12s} {entry.get('description', '')}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
