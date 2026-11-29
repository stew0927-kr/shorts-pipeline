"""명령줄: 아이디어 한 줄 -> 계획서 JSON.

    # 미리보기(요약만)
    python -m src.planner "바다 밑에서 잠든 크툴루의 도시" --palette cthulhu_abyss --seed 7

    # 저장(파이프라인 입력으로)
    python -m src.planner "제우스의 마지막 예언" --palette greek_olympus \
        --lang ko --lang en --scenes 6 --duration 38 --out examples/zeus_plan.json

    # 목록
    python -m src.planner --list-palettes
    python -m src.planner --list-planners

    # LLM 어댑터(환경변수 설정 필요)
    OPENAI_API_KEY=... python -m src.planner "..." --planner openai
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import PLANNERS, create_planner, palette_names
from .contract import PlanError
from .palette import get_palette
from .plan import plan_to_json


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.planner",
        description="아이디어 한 줄에서 다국어 대본 + 2.5D 종이인형 연출 계획서를 만든다.",
    )
    parser.add_argument("idea", nargs="?", help="주제 한 줄 (예: '제우스의 마지막 예언')")
    parser.add_argument("--planner", default="rule", choices=sorted(PLANNERS), help="사용할 플래너(기본 rule)")
    parser.add_argument("--palette", default=None, help="팔레트 프리셋 이름 (기본: 아이디어 키워드로 자동)")
    parser.add_argument("--lang", dest="languages", action="append", default=None, help="언어 코드(여러 번 지정 가능, 기본 ko en)")
    parser.add_argument("--scenes", type=int, default=None, choices=(5, 6), help="컷 수(5~6, 기본 6)")
    parser.add_argument("--duration", type=float, default=None, help="목표 길이(초, 기본 38)")
    parser.add_argument("--seed", default=None, help="문장 변형 시드(규칙 기반 플래너)")
    parser.add_argument("--profile", default=None, help="프로필 JSON 문자열 또는 .json 파일 경로")
    parser.add_argument("--out", default=None, help="계획서 JSON 저장 경로(.json)")
    parser.add_argument("--stdout", action="store_true", help="요약 대신 JSON 전체를 표준출력으로")
    parser.add_argument("--list-palettes", action="store_true", help="팔레트 프리셋 목록 출력")
    parser.add_argument("--list-planners", action="store_true", help="플래너 목록 출력")
    return parser


def _load_profile(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    path = Path(raw)
    if path.exists() and path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PlanError(f"--profile 은 JSON 문자열이나 .json 파일이어야 합니다: {exc}") from exc
    if not isinstance(data, dict):
        raise PlanError("--profile JSON 은 객체여야 합니다.")
    return data


def _summary(plan: dict[str, Any]) -> str:
    lines = [
        f"제목: {plan['title']}",
        f"슬러그: {plan['slug']} · 팔레트: {plan['palette']['name']} · {len(plan['scenes'])}컷 "
        f"· 총 {plan['meta']['duration_s']:.1f}s",
        "",
        "  #  역할     길이   구간        제목(ko) / 나레이션(ko)",
    ]
    for scene in plan["scenes"]:
        start, end = scene["time_range_s"]
        heading = (scene.get("heading") or {}).get(plan["default_lang"], "")
        narration = scene["narration"].get(plan["default_lang"], "")
        lines.append(
            f"  {scene['id']} {scene['role']:<8} {scene['duration_hint_s']:>4.1f}s "
            f"{start:>5.1f}-{end:<5.1f}  {heading} / {narration}"
        )
    if plan.get("warnings"):
        lines += ["", "경고:"]
        lines += [f"  - {warning}" for warning in plan["warnings"]]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.list_palettes:
        for name in palette_names():
            palette = get_palette(name)
            print(f"{name:<18} {palette.label.get('ko', '')} / {palette.label.get('en', '')} "
                  f"({len(palette.colors)} colors, {palette.bgm.get('tempo_bpm')} BPM)")
        return 0
    if args.list_planners:
        for name, cls in sorted(PLANNERS.items()):
            print(f"{name:<8} {getattr(cls, 'description', '')}")
        return 0

    if not args.idea:
        build_parser().print_help()
        return 2

    try:
        profile = _load_profile(args.profile)
        for key, value in (
            ("palette", args.palette),
            ("scenes", args.scenes),
            ("duration_s", args.duration),
        ):
            if value is not None:
                profile.setdefault(key, value)
        if args.seed is not None:
            profile["seed"] = args.seed

        options: dict[str, Any] = {}
        if args.palette:
            options["palette"] = args.palette
        if args.seed is not None:
            options["seed"] = args.seed
        if args.scenes is not None:
            options["scene_count"] = args.scenes
        if args.duration is not None:
            options["duration_s"] = args.duration

        planner = create_planner(args.planner, **options)
        plan = planner.generate_plan(args.idea, profile, args.languages)
    except (PlanError, ValueError, RuntimeError, FileNotFoundError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(plan_to_json(plan), encoding="utf-8")
        print(f"저장: {out} ({len(plan['scenes'])}컷, {plan['meta']['duration_s']:.1f}s)")
        if not args.stdout:
            print(_summary(plan))
    else:
        print(plan_to_json(plan) if args.stdout else _summary(plan))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
