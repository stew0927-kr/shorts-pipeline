"""구조 가드: ``docs/ARCHITECTURE.md`` 의 레이어 규칙이 코드에서 깨지지 않는지 검사한다.

여기서 검사하는 것은 "동작"이 아니라 "경계"다. 구조를 바꿀 때 이 테스트가 깨지면
문서(ARCHITECTURE.md)와 실제 의존 관계가 어긋났다는 뜻이므로, 둘 중 하나를 함께 고친다.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 단독 실행(pytest 말고 python tests/...)도 지원
    sys.path.insert(0, str(ROOT))

ARCH_DOC = ROOT / "docs" / "ARCHITECTURE.md"

#: ``src/pipeline.py`` 가 직접 import 하면 안 되는 구체 엔진 모듈 이름 조각.
CONCRETE_ENGINE_TOKENS = (
    "edge_tts_provider",
    "silent_provider",
    "cached_sentence_tts",
    "simple_card_renderer",
    "papercraft_adapter",
    "ffmpeg_composer",
    "rule_planner",
    "openai_compatible_planner",
)

#: ``src/server`` 가 모듈 import 시점에 끌어오면 안 되는 파이프라인 층.
#: (서버만 있는 배포에서 API 가 떠야 하므로 파이프라인은 함수 안에서 지연 import 한다.)
PIPELINE_PACKAGES = (
    "src.models",
    "src.pipeline",
    "src.profile",
    "src.providers",
    "src.planner",
    "src.composer",
    "src.subtitles",
    "src.media",
    "src.cli",
)


class _DropTypeChecking(ast.NodeTransformer):
    """``if TYPE_CHECKING:`` 블록은 런타임 의존이 아니므로 검사에서 뺀다."""

    @staticmethod
    def _is_type_checking(test: ast.expr) -> bool:
        if isinstance(test, ast.Name):
            return test.id == "TYPE_CHECKING"
        if isinstance(test, ast.Attribute):
            return test.attr == "TYPE_CHECKING"
        return False

    def visit_If(self, node: ast.If) -> ast.AST | None:  # noqa: N802 - AST API 이름
        if self._is_type_checking(node.test):
            return None
        return self.generic_visit(node)


def _runtime_imports(path: Path) -> list[tuple[int, str]]:
    """(상대 import 레벨, 모듈 경로) 목록. TYPE_CHECKING 블록은 제외."""
    tree = _DropTypeChecking().visit(ast.parse(path.read_text(encoding="utf-8")))
    ast.fix_missing_locations(tree)
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            found.append((node.level or 0, node.module or ""))
        elif isinstance(node, ast.Import):
            found.extend((0, alias.name) for alias in node.names)
    return found


def _module_level_imports(path: Path) -> list[tuple[int, str]]:
    """파일 최상단(함수 밖)의 import 만. 지연 import 는 경계 위반이 아니다."""
    tree = _DropTypeChecking().visit(ast.parse(path.read_text(encoding="utf-8")))
    ast.fix_missing_locations(tree)
    found: list[tuple[int, str]] = []
    for node in tree.body:  # type: ignore[attr-defined] - Module
        if isinstance(node, ast.ImportFrom):
            found.append((node.level or 0, node.module or ""))
        elif isinstance(node, ast.Import):
            found.extend((0, alias.name) for alias in node.names)
    return found


def test_models_imports_only_stdlib() -> None:
    """계약 모듈은 프로젝트 내부를 import 하지 않는다(어느 단계에서든 안전하게 import)."""
    offenders = [
        (level, module)
        for level, module in _runtime_imports(ROOT / "src" / "models.py")
        if level > 0 or module.startswith("src")
    ]
    assert not offenders, f"src/models.py 가 프로젝트 내부 모듈을 import 합니다: {offenders}"


def test_pipeline_does_not_import_concrete_engines() -> None:
    """오케스트레이션은 인터페이스·레지스트리만 알고, 구체 엔진은 이름으로 만든다."""
    imports = _runtime_imports(ROOT / "src" / "pipeline.py")
    offenders = [
        module for _, module in imports if any(token in module for token in CONCRETE_ENGINE_TOKENS)
    ]
    assert not offenders, f"src/pipeline.py 가 구체 엔진을 직접 import 합니다: {offenders}"


def test_pipeline_uses_registries_for_engines() -> None:
    """엔진은 반드시 create_* 레지스트리를 지나서 만든다(새 엔진이 코드 수정 없이 붙도록)."""
    source = (ROOT / "src" / "pipeline.py").read_text(encoding="utf-8")
    for factory in ("create_tts(", "create_renderer(", "create_composer("):
        assert factory in source, f"src/pipeline.py 가 {factory} 를 쓰지 않습니다"


def test_render_contract_has_single_source() -> None:
    """렌더 단계 계약은 models 한곳에서만 정의되고, 공급자 패키지는 재수출만 한다."""
    from src.models import ComposeArtifacts, RenderRequest, SceneRender
    from src.providers.renderer.base import (
        RenderRequest as BaseRenderRequest,
        SceneRender as BaseSceneRender,
    )
    from src.composer.base import Composer

    assert BaseRenderRequest is RenderRequest
    assert BaseSceneRender is SceneRender
    assert RenderRequest.__module__ == "src.models"
    assert SceneRender.__module__ == "src.models"
    assert ComposeArtifacts.__module__ == "src.models"
    assert Composer.__abstractmethods__ == frozenset({"compose"})


def test_engine_registries_are_wired() -> None:
    """레지스트리의 모든 항목이 올바른 인터페이스를 따르고 이름이 일치한다."""
    from src.composer import COMPOSERS
    from src.composer.base import Composer
    from src.planner import PLANNERS
    from src.planner.contract import PlannerProvider
    from src.providers.renderer import RENDERERS
    from src.providers.renderer.base import VisualRenderer
    from src.providers.tts import PROVIDERS
    from src.providers.tts.base import TTSProvider

    registries = {
        "tts": (PROVIDERS, TTSProvider),
        "renderer": (RENDERERS, VisualRenderer),
        "composer": (COMPOSERS, Composer),
        "planner": (PLANNERS, PlannerProvider),
    }
    for label, (registry, base) in registries.items():
        assert registry, f"{label} 레지스트리가 비어 있습니다"
        for name, cls in registry.items():
            assert issubclass(cls, base), f"{label}:{name} 가 {base.__name__} 를 상속하지 않습니다"
            assert cls.name == name, f"{label}:{name} 의 name 속성이 {cls.name!r} 입니다"
            assert not getattr(cls, "__abstractmethods__", frozenset()), f"{label}:{name} 가 추상 메서드를 남겼습니다"


def test_server_normalization_matches_models() -> None:
    """서버(파이프라인 없이 뜨는 층)와 계약의 규칙이 어긋나지 않는지 확인한다."""
    from src import models
    from src.server import schema

    for code in ("ko_KR", "KO-kr", "en", "", None):
        assert schema.normalize_lang(code) == models.normalize_lang(code)
    for value in ("A Record: Wet!", "", "제우스의 예언", "  spaces  and_underscores "):
        assert schema.slugify(value) == models.slugify(value)
    assert schema.SCENE_KNOWN_KEYS == models.SCENE_KNOWN_KEYS
    assert schema.DEFAULT_LANG == models.DEFAULT_LANG


def test_server_mirrors_episode_rules() -> None:
    """편 상태·단계 규칙이 models(계약)와 schema(서버)에서 같은지."""
    from src import models
    from src.server import schema

    assert schema.EPISODE_STATUSES == models.EPISODE_STATUSES
    assert schema.EPISODE_STATUS_DEFAULT == models.EPISODE_STATUS_DEFAULT
    assert schema.EPISODE_STATUS_LABELS == models.EPISODE_STATUS_LABELS
    assert schema.EPISODE_STEPS == models.EPISODE_STEPS
    assert schema.EPISODE_STEP_DEFAULT == models.EPISODE_STEP_DEFAULT
    assert schema.EPISODE_STEP_LABELS == models.EPISODE_STEP_LABELS
    assert schema.EPISODE_META_FIELDS == models.EPISODE_META_FIELDS
    assert schema.DEFAULT_PROFILE == models.DEFAULT_PROFILE

    for value in ("in_progress", "DONE", " blocked ", "trash", "waiting", None, ""):
        assert schema.normalize_episode_status(value) == models.normalize_episode_status(value)
    for value in (1, "3", 3.0, 6, 7, 0, None, "x"):
        assert schema.normalize_episode_step(value) == models.normalize_episode_step(value)

    # 계약(EpisodeMeta)과 서버 dict 규칙이 같은 값을 내는지
    for raw in (
        None,
        {},
        {"status": "blocked", "step": "4", "blocked_reason": "  AI 한도 소진  ", "profile": "product_promo"},
        {"status": "DONE", "step": 6},
        {"status": "waiting", "step": 0},
    ):
        assert models.EpisodeMeta.coerce(raw).to_dict() == schema.normalize_episode_meta(raw, strict=False)


def test_server_mirrors_render_layout_rules() -> None:
    """렌더 배치(자막 위치·원어 자막 블러) 규칙이 models(계약)와 schema(서버)에서 같은지."""
    from src import models
    from src.server import schema

    assert schema.CONTROL_ROOM_NAMESPACE == models.CONTROL_ROOM_NAMESPACE
    assert schema.RENDER_LAYOUT_KEY == models.RENDER_LAYOUT_KEY
    assert schema.RENDER_LAYOUT_FIELDS == models.RENDER_LAYOUT_FIELDS
    assert schema.BLUR_BOX_FIELDS == models.BLUR_BOX_FIELDS
    assert schema.BLUR_MODES == models.BLUR_MODES
    assert schema.DEFAULT_SUBTITLE_Y == models.DEFAULT_SUBTITLE_Y
    assert schema.DEFAULT_BLUR_BOX == models.DEFAULT_BLUR_BOX

    samples = (
        None,
        {},
        {"subtitle_y": 0.5},
        {"subtitle_y": "0.3", "blur_original_subtitles": True},
        {"blur_box": {"y": 0.6, "height": 0.2, "mode": "band", "strength": 70}},
        {"blur_box": None, "top_title_lines": 3},  # 모르는 키는 무시
    )
    for raw in samples:
        assert schema.normalize_render_layout(raw, strict=False) == models.SubtitleLayout.coerce(raw).to_dict(), raw

    bases = (
        {"subtitle_y": 0.4, "blur_original_subtitles": True, "blur_box": {"y": 0.5, "height": 0.1}},
        {"subtitle_y": 0.7},
    )
    for base in bases:
        for raw in (None, {"subtitle_y": 0.55}, {"blur_original_subtitles": False}, {"blur_box": None}):
            expected = models.SubtitleLayout.coerce(raw, base=models.SubtitleLayout.coerce(base)).to_dict()
            assert schema.normalize_render_layout(raw, base=base, strict=False) == expected, (base, raw)

    for function in (models.SubtitleLayout.coerce, schema.normalize_render_layout):
        with pytest.raises(ValueError):
            function({"subtitle_y": 1.4})
        with pytest.raises(ValueError):
            function({"blur_box": {"mode": "pixelate"}})


def test_server_mirrors_asset_key_rules() -> None:
    """사용 소재 식별 키가 두 벌(계약/서버)에서 같은 결과를 내는지."""
    from src import models
    from src.server import schema

    samples = [
        {"url": "https://Example.com/clip-1.mp4#t=3"},
        {"url": "http://A.COM/path/"},
        {"asset_hash": "sha256:ABCDEF"},
        {"asset_hash": "deadBEEF"},
        {"path": "C:\\media\\cut 1.png"},
        {"path": "assets/x.png"},
    ]
    for kwargs in samples:
        assert schema.asset_key(**kwargs) == models.asset_key(**kwargs), kwargs

    for raw in ("https://a.com/1.jpg", "sha256:FF", {"url": "https://a.com/2.jpg"}, {"path": "a\\b.png"}):
        assert schema.normalize_asset_ref(raw)["key"] == models.AssetRef.from_dict(raw).key

    for function in (models.asset_key, schema.asset_key):
        with pytest.raises(ValueError):
            function()


def test_server_modules_stay_pipeline_free_at_import_time() -> None:
    """서버 패키지는 파이프라인 층을 함수 안에서만 import 한다(서버만 있는 배포 보호)."""
    offenders: dict[str, list[str]] = {}
    for path in sorted((ROOT / "src" / "server").glob("*.py")):
        bad = [
            module
            for level, module in _module_level_imports(path)
            if level == 0 and module.startswith(PIPELINE_PACKAGES)
        ]
        if bad:
            offenders[path.name] = bad
    assert not offenders, f"src/server 모듈이 import 시점에 파이프라인을 끌어옵니다: {offenders}"


def test_planner_hooks_depend_only_on_contracts() -> None:
    """후킹 칩은 계약(models)만 보고 동작한다(엔진·서버·오케스트레이션을 모른다)."""
    imports = _runtime_imports(ROOT / "src" / "planner" / "hooks.py")
    forbidden = ("providers", "server", "pipeline", "composer", "mcp_bridge")
    offenders = [module for _, module in imports if any(token in module for token in forbidden)]
    assert not offenders, f"src/planner/hooks.py 가 금지된 층을 import 합니다: {offenders}"
    assert (ROOT / "src" / "planner" / "hooks.py").is_file()


def test_cached_sentence_tts_is_an_adapter_not_an_orchestrator() -> None:
    """문장 캐시 TTS 는 TTSProvider 어댑터이고, 파이프라인/서버를 모른다."""
    from src.providers.tts import PROVIDERS
    from src.providers.tts.base import TTSProvider

    provider = PROVIDERS["cached_sentence"]
    assert issubclass(provider, TTSProvider)
    imports = _runtime_imports(ROOT / "src" / "providers" / "tts" / "cached_sentence_tts.py")
    offenders = [module for _, module in imports if "pipeline" in module or "server" in module]
    assert not offenders, f"cached_sentence_tts 가 상위 층을 import 합니다: {offenders}"


def test_video_provider_contract_and_registry_slot() -> None:
    """외부 영상 생성 API 계약(P2-1): 인터페이스·레지스트리 자리가 코드와 문서에 있다."""
    from src.providers.renderer import (
        VIDEO_PROVIDERS,
        VideoProvider,
        VideoProviderRenderer,
        VisualRenderer,
    )

    # 계약: 구현체는 generate_clip 하나만 채운다. 공급자 렌더러는 VisualRenderer 로 감싸진다.
    assert VideoProvider.__abstractmethods__ == frozenset({"generate_clip"})
    assert issubclass(VideoProviderRenderer, VisualRenderer)
    assert VideoProviderRenderer.name == "video_api"
    # 레지스트리 자리: 이름 -> VideoProvider 하위 클래스. 유료 어댑터는 여기에 꽂힌다.
    assert isinstance(VIDEO_PROVIDERS, dict)
    for name, cls in VIDEO_PROVIDERS.items():
        assert issubclass(cls, VideoProvider), f"video:{name} 가 VideoProvider 를 상속하지 않습니다"
        assert cls.name.strip().lower() == name, f"video:{name} 의 name 속성이 {cls.name!r} 입니다"
        assert not getattr(cls, "__abstractmethods__", frozenset()), f"video:{name} 가 추상 메서드를 남겼습니다"

    # 인터페이스 층(base.py)은 구체 엔진·상위 층을 모른다.
    imports = _runtime_imports(ROOT / "src" / "providers" / "renderer" / "base.py")
    forbidden = ("simple_card_renderer", "papercraft_adapter", "clip_kenburns_provider", "pipeline", "server")
    offenders = [module for _, module in imports if any(token in module for token in forbidden)]
    assert not offenders, f"renderer/base.py 가 금지된 층을 import 합니다: {offenders}"

    # 문서에 계약 이름이 있어야 어댑터 작성자가 찾을 수 있다.
    doc = ARCH_DOC.read_text(encoding="utf-8")
    assert "VideoProvider" in doc
    assert "VIDEO_PROVIDERS" in doc


def test_server_mirrors_plan_palette_rules() -> None:
    """계획서 팔레트 규칙(P2-3)이 계약(models)과 서버(schema)에서 같은지."""
    from src import models
    from src.server import schema

    assert schema.PLAN_META_KEY == models.PLAN_META_KEY
    assert schema.PALETTE_ROLES == models.PALETTE_ROLES

    metas = (
        None,
        {},
        {"control_room": {}},
        {"control_room": {"plan": None}},
        {"control_room": {"plan": {"palette": {"name": "deep", "colors": {"page": "#101820"}}}}},
        {"control_room": {"render": {"subtitle_y": 0.5}}},
    )
    for meta in metas:
        assert schema.plan_from_meta(meta) == models.plan_from_meta(meta), meta

    plans = (
        None,
        {},
        {"palette": None},
        {"palette": {"name": "deep", "colors": {"page": "#101820", "ink": "#FEFEFE", "nope": "#000000"}}},
        {"palette": {"page": "#101820", "ink": "not-a-color"}},
        {"palette": {"name": "deep", "colors": {"page": "#fff"}}},
    )
    for plan in plans:
        assert schema.plan_palette_name(plan) == models.plan_palette_name(plan), plan
        assert schema.plan_palette_colors(plan) == models.plan_palette_colors(plan), plan

    bases = ({}, {"page": "#ffffff", "ink": "#000000"}, {"page": "#101820"})
    for base in bases:
        for plan in plans:
            assert schema.resolve_render_palette(base, plan) == models.resolve_render_palette(base, plan), (base, plan)

    # 계획서를 그대로 대본으로 읽을 때 팔레트를 보존하는 규칙도 같다.
    assert models.PLAN_META_KEY == schema.PLAN_META_KEY
    story_samples = (
        {"title": "x", "scenes": [{"narration": "한 장면."}]},
        {
            "title": "x",
            "palette": {"name": "deep", "colors": {"page": "#101820"}},
            "audio": {"preset": "deep", "tempo_bpm": 48},
            "warnings": ["경고"],
            "scenes": [{"narration": "한 장면."}],
        },
        {"title": "x", "palette": "greek_olympus", "scenes": [{"narration": "한 장면."}]},
        {
            "title": "x",
            "palette": {"name": "ignored"},
            "meta": {"control_room": {"plan": {"palette": {"name": "kept"}}}},
            "scenes": [{"narration": "한 장면."}],
        },
    )
    for raw in story_samples:
        assert models.StoryScript.from_dict(raw).meta == schema.normalize_story(raw).get("meta", {}), raw


def test_architecture_doc_lists_every_module() -> None:
    """구조 문서가 모든 모듈을 나열한다(새 파일을 만들면 지도를 같이 고친다)."""
    assert ARCH_DOC.is_file(), "docs/ARCHITECTURE.md 가 없습니다"
    doc = ARCH_DOC.read_text(encoding="utf-8")
    missing = [
        path.relative_to(ROOT).as_posix()
        for path in sorted((ROOT / "src").rglob("*.py"))
        if "__pycache__" not in path.parts and path.relative_to(ROOT).as_posix() not in doc
    ]
    assert not missing, f"docs/ARCHITECTURE.md 에 빠진 모듈: {missing}"


def test_control_room_doc_lists_every_endpoint_and_tool() -> None:
    """관제실 연동 문서가 실제 HTTP 엔드포인트·MCP 도구를 하나도 빠뜨리지 않는지.

    문서가 코드보다 뒤처지면(예: 도구 "4종" vs 실제 6종) 에이전트가 없는 기능을 찾거나
    있는 기능을 못 찾는다. 경로의 `{...}` 이름은 달라도 된다(`{id}` vs `{project_id}`).
    """
    import re

    from src.mcp_bridge.tools import TOOL_NAMES
    from src.server.app import create_app

    doc_path = ROOT / "docs" / "control-room-integration.md"
    assert doc_path.is_file(), "docs/control-room-integration.md 가 없습니다"
    doc = doc_path.read_text(encoding="utf-8")

    def normalize(path: str) -> str:
        return re.sub(r"\{[^}]+\}", "{}", path)

    documented = set(re.findall(r"`(/api[^`?]*)`", doc))
    documented |= {path for path in re.findall(r"\| `([^`]+)` \|", doc) if path.startswith("/api")}
    documented_paths = {normalize(item.split("?")[0].rstrip("/")) for item in documented}

    app = create_app()
    missing: list[str] = []
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", None)
        if not methods or not path.startswith("/api"):
            continue
        if normalize(path) not in documented_paths:
            missing.append(",".join(sorted(methods - {"HEAD", "OPTIONS"})) + " " + path)
    assert not missing, f"docs/control-room-integration.md 에 빠진 엔드포인트: {missing}"

    missing_tools = [name for name in TOOL_NAMES if f"`{name}`" not in doc]
    assert not missing_tools, f"문서에 빠진 MCP 도구: {missing_tools}"
    # 개수 표기도 실제와 같아야 한다(도구 6종 / 엔드포인트 21개).
    endpoints = sum(
        1
        for route in app.routes
        if getattr(route, "methods", None) and getattr(route, "path", "").startswith("/api")
    )
    assert f"({endpoints}개)" in doc, f"문서의 엔드포인트 개수 표기가 실제({endpoints}개)와 다릅니다"
    assert f"도구 {len(TOOL_NAMES)}종" in doc, "문서의 MCP 도구 개수 표기가 실제와 다릅니다"
