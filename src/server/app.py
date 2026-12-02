"""쇼츠 파이프라인 경량 API 서버.

    uvicorn src.server.app:app --reload --port 8000

관제실(control-room) 상단 상태 바와 웹 UI 가 쓰는 최소 API 만 담는다.

    GET    /api/health                     상태 바용 헬스체크
    GET    /api/projects                   프로젝트 목록(상태/프로필 필터)
    POST   /api/projects                   프로젝트 생성
    GET    /api/projects/{id}              프로젝트 상세(대본 + 편 상태)
    PUT    /api/projects/{id}              씬 대본/설정/편 상태 저장(부분 수정)
    DELETE /api/projects/{id}              프로젝트 삭제
    PUT    /api/projects/{id}/episode      편 상태·단계·프로필만 수정
    GET    /api/projects/{id}/assets/used  이미 쓴 소재 목록
    POST   /api/projects/{id}/assets/used  이미 쓴 소재 등록
    POST   /api/projects/{id}/assets/filter 후보 소재 중복 필터(기록 안 함)
    GET    /api/projects/{id}/assets        프로젝트 assets/ 폴더의 소재 파일 목록
    POST   /api/projects/{id}/assets/{name} 소재 파일 업로드(본문 = 파일 바이트)
    GET    /api/projects/{id}/assets/file   소재 파일 내용(미리보기, ?path=assets/x.mp4)
    POST   /api/projects/{id}/tts-sync     문장별 TTS 재합성 + 타임코드 (동기)
    POST   /api/projects/{id}/tts-sync/jobs 문장별 TTS 재합성 잡 등록 -> job_id (비동기)
    POST   /api/projects/{id}/plan         대본 기획(플래너) → 계획서·대본 반영
    POST   /api/projects/{id}/hook-chips   첫 문장 후킹 후보(규칙/직접 주입)
    GET    /api/profiles                   프로필 목록(선택 드롭다운)
    POST   /api/projects/{id}/render       렌더 잡 등록 -> job_id
    GET    /api/jobs/{job_id}              렌더 진행률 조회
    DELETE /api/jobs/{job_id}              렌더 잡 취소(대기 즉시 / 실행 중 다음 단계)
    POST   /api/jobs/{job_id}/cancel       위와 같은 취소(UI가 DELETE 를 못 쓸 때)
    GET    /api/jobs?project_id=...        잡 목록(최신순, 재시작 후에는 디스크 이력)

인증은 없다. 로컬(127.0.0.1)에서 관제실·웹 UI 와만 쓰는 전제이고, 외부에 열어야 한다면
리버스 프록시 뒤에 두고 ``SHORTS_CORS_ALLOW_ORIGINS`` 를 좁혀야 한다.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict

from . import __version__
from .jobs import MODE_AUTO, MODES, JobRegistry, RenderRunner
from .planning import PlannerUnavailable, plan_project
from .schema import DEFAULT_PROFILE, StoryValidationError
from .store import ProjectExists, ProjectNotFound, ProjectStore
from .tts_jobs import TtsSyncRunner
from .tts_sync import EngineUnavailable, PipelineFeatureUnavailable, sync_project

PROJECTS_DIR_ENV = "SHORTS_PROJECTS_DIR"
CORS_ENV = "SHORTS_CORS_ALLOW_ORIGINS"
DEFAULT_CORS_ORIGINS = ("*",)


# ---------------------------------------------------------------------------
# 요청 모델
# ---------------------------------------------------------------------------
class SceneIn(BaseModel):
    """씬 하나. 파이프라인이 모르는 키(확장 필드)도 받아 그대로 저장한다."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    narration: str | dict[str, str] | None = None
    heading: str | dict[str, str] | None = None
    visual: str | dict[str, str] | None = None
    asset: str | dict[str, str] | None = None
    duration_hint_s: float | None = None
    mood: str | None = None
    transition: str | None = None
    notes: str | None = None


class ProjectIn(BaseModel):
    """프로젝트 생성/수정 본문(``story.json`` 규격 + ``id``)."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    slug: str | None = None
    title: str | dict[str, str] | None = None
    default_lang: str | None = None
    scenes: list[SceneIn] | None = None
    bgm: str | dict[str, str] | None = None
    meta: dict[str, Any] | None = None


class RenderIn(BaseModel):
    """렌더 요청. ``profile`` 을 생략하면 프로젝트 편 프로필을 따르고, 대본의 모든 언어를 렌더한다.

    ``profile`` 은 **요청에 적힐 때만** 프로필을 덮어쓴다(생략 = ``episode.profile`` → 없으면
    ``default``). 관제실/Hermes 가 ``project_id`` 만 보내도 프로젝트가 고른 채널 컨셉으로 나간다.

    ``sentences``(씬 id -> 문장들)를 보내면 그 언어(``sentences_lang``, 생략 시 대본 기본 언어)의
    나레이션 대신 이 문장으로 합성·자막한다(스튜디오 ③ 의 사람이 나눈 문장).

    ``scene_ids`` 를 보내면 그 씬만 다시 렌더한다(부분 렌더). 출력 파일명에 컷 목록이 붙어
    전체 렌더 산출물을 덮지 않는다.

    자막 위치·원어 자막 블러는 ``subtitle_y``/``blur_original_subtitles``/``blur_box``
    또는 ``layout: {...}`` 로 보낸다. 보내면 프로젝트 저장값(``meta.control_room.render``)
    으로 남아 다음 렌더도 같은 자리에서 나온다.
    """

    model_config = ConfigDict(extra="allow")

    profile: str | None = None
    langs: list[str] | None = None
    dry_run: bool = False
    stills_only: bool = False
    bgm: str | None = None
    mode: str | None = None
    subtitle_y: float | None = None
    blur_original_subtitles: bool | None = None
    blur_box: dict[str, Any] | None = None
    layout: dict[str, Any] | None = None
    sentences: dict[str, list[str]] | None = None
    sentences_lang: str | None = None
    scene_ids: list[str] | None = None


class EpisodeIn(BaseModel):
    """편 상태·단계·프로필만 바꾸는 본문(대본은 건드리지 않는다)."""

    model_config = ConfigDict(extra="allow")

    status: str | None = None
    step: int | None = None
    blocked_reason: str | None = None
    profile: str | None = None


class AssetIn(BaseModel):
    """소재 하나(문자열 대신 객체로 보낼 때). url/hash/path 중 하나가 있으면 된다."""

    model_config = ConfigDict(extra="allow")

    url: str | None = None
    asset_hash: str | None = None
    path: str | None = None
    label: str | None = None
    source: str | None = None
    scene_id: str | None = None


class UsedAssetsIn(BaseModel):
    """이미 쓴 소재 등록 본문."""

    model_config = ConfigDict(extra="allow")

    assets: list[AssetIn | str]
    source: str | None = None
    scene_id: str | None = None


class AssetFilterIn(BaseModel):
    """중복 필터 본문 — 후보 소재 목록만 보낸다(기록은 바꾸지 않는다)."""

    model_config = ConfigDict(extra="allow")

    assets: list[AssetIn | str]


class TTSSyncIn(BaseModel):
    """문장별 TTS 재합성 요청. 전부 선택이고, 비우면 대본·편 메타의 값을 쓴다."""

    model_config = ConfigDict(extra="allow")

    lang: str | None = None
    profile: str | None = None
    inner: str | None = None  #: 실제 합성 엔진(silent 면 오프라인)
    speed: float | None = None
    voice: str | None = None
    force: bool = False
    scene_durations: dict[str, float] | None = None
    sentences: dict[str, list[str]] | None = None


class PlanIn(BaseModel):
    """대본 기획 요청. 모두 선택이고, 비우면 편 제목·프로필·기본 언어를 쓴다.

    ``apply``(기본 true) 면 계획서의 씬이 ``story.json`` 을 대체한다. ``False`` 면 미리보기만 한다.
    API 키는 받지 않는다(LLM 플래너는 서버 환경변수 설정을 따른다).
    """

    model_config = ConfigDict(extra="allow")

    topic: str | None = None
    planner: str | None = None
    palette: str | None = None
    scenes: int | None = None
    duration_s: float | None = None
    languages: list[str] | None = None
    lang: str | None = None
    seed: int | None = None
    apply: bool = True


class HookChipsIn(BaseModel):
    """후킹 첫 문장 후보 요청. ``candidates`` 를 주면 그것을 먼저 쓰고 모자라면 규칙으로 채운다."""

    model_config = ConfigDict(extra="allow")

    topic: str | None = None
    tone: str | None = None
    profile: str | None = None
    lang: str | None = None
    count: int = 3
    candidates: list[str | dict[str, Any]] | None = None


def _require_profile_exists(profile_ref: str) -> None:
    """프로필 id 오타를 저장 전에 잡아 400 으로 돌려준다(프로필 모듈이 없는 배포에는 건너뜀)."""
    if not profile_ref:
        return
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from src.profile import ProfileError, load_profile
    except Exception:  # noqa: BLE001 - 서버만 있는 배포에서는 검증하지 않는다
        return
    try:
        load_profile(profile_ref)
    except (ProfileError, OSError) as exc:
        raise HTTPException(status_code=400, detail=f"프로필을 찾을 수 없습니다({profile_ref}): {exc}") from exc


def _validate_profile_fields(body: dict[str, Any]) -> None:
    """본문의 ``profile``(최상위 또는 ``episode`` 안) 이 실제 프로필인지 확인한다."""
    _require_profile_exists(str(body.get("profile") or ""))
    nested = body.get("episode")
    if isinstance(nested, dict):
        _require_profile_exists(str(nested.get("profile") or ""))


def _project_tone(profile_ref: str) -> str | None:
    """프로필의 ``planner_tone`` (프로필 패키지를 쓸 수 없으면 None)."""
    if not profile_ref:
        return None
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from src.profile import ProfileError, load_profile
    except Exception:  # noqa: BLE001 - 톤은 힌트일 뿐이라 없으면 기본 톤
        return None
    try:
        return load_profile(profile_ref).planner_tone
    except (ProfileError, OSError):
        return None


def _payload(model: BaseModel | None) -> dict[str, Any]:
    """설정된 필드만 + 확장 필드까지 dict 로."""
    if model is None:
        return {}
    data = model.model_dump(exclude_unset=True)
    for key, value in (model.model_extra or {}).items():
        data.setdefault(key, value)
    return data


# ---------------------------------------------------------------------------
# 앱 팩토리
# ---------------------------------------------------------------------------
def create_app(
    *,
    store: ProjectStore | None = None,
    runner: RenderRunner | None = None,
    cors_origins: list[str] | None = None,
) -> FastAPI:
    store = store or ProjectStore()
    registry = JobRegistry(store=store)
    runner = runner or RenderRunner(store, registry=registry)
    tts_runner = TtsSyncRunner(store, registry=registry)

    app = FastAPI(
        title="shorts-pipeline API",
        version=__version__,
        description="릴스/쇼츠 파이프라인용 경량 FastAPI 서버 (관제실·웹 UI 연동)",
    )
    app.state.store = store
    app.state.runner = runner
    app.state.tts_runner = tts_runner

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins if cors_origins is not None else cors_origins_from_env(),
        allow_credentials=False,  # 인증이 없는 로컬 서버라 자격증명은 허용하지 않는다
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )

    # -- 오류 -> HTTP ------------------------------------------------------
    @app.exception_handler(ProjectNotFound)
    async def _not_found(_: Request, exc: ProjectNotFound) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc), "project_id": exc.project_id})

    @app.exception_handler(ProjectExists)
    async def _conflict(_: Request, exc: ProjectExists) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc), "project_id": exc.project_id})

    @app.exception_handler(StoryValidationError)
    async def _invalid(_: Request, exc: StoryValidationError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(PipelineFeatureUnavailable)
    async def _feature_missing(_: Request, exc: PipelineFeatureUnavailable) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": str(exc), "hint": "파이프라인 코드가 있는 저장소 루트에서 서버를 띄워 주세요."},
        )

    @app.exception_handler(EngineUnavailable)
    async def _engine_missing(_: Request, exc: EngineUnavailable) -> JSONResponse:
        return JSONResponse(
            status_code=502,
            content={
                "detail": str(exc),
                "engine": exc.engine,
                "hint": "오프라인·키 없이 확인하려면 inner 에 silent 를 보내세요.",
            },
        )

    @app.exception_handler(PlannerUnavailable)
    async def _planner_missing(_: Request, exc: PlannerUnavailable) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "detail": str(exc),
                "hint": "키 없이 대본을 만들려면 planner='rule' 을 쓰세요.",
            },
        )

    # -- 상태 --------------------------------------------------------------
    @app.get("/api/health", summary="관제실 상태 바용 헬스체크")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "shorts-pipeline"}

    # -- 프로젝트 ----------------------------------------------------------
    @app.get("/api/projects", summary="프로젝트 목록")
    def list_projects(
        status: str | None = Query(default=None, description="편 상태(쉼표로 여러 개)"),
        profile: str | None = Query(default=None, description="프로필 id"),
    ) -> dict[str, Any]:
        projects = store.list_projects(status=status, profile=profile)
        return {"projects": projects, "count": len(projects)}

    @app.post("/api/projects", status_code=201, summary="프로젝트 생성")
    def create_project(payload: ProjectIn) -> dict[str, Any]:
        body = _payload(payload)
        _validate_profile_fields(body)
        return store.create_project(body)

    @app.get("/api/projects/{project_id}", summary="프로젝트 상세")
    def get_project(project_id: str) -> dict[str, Any]:
        return store.get_project(project_id)

    @app.put("/api/projects/{project_id}", summary="씬 대본/설정 저장")
    def update_project(project_id: str, payload: ProjectIn) -> dict[str, Any]:
        body = _payload(payload)
        _validate_profile_fields(body)
        return store.update_project(project_id, body)

    @app.delete("/api/projects/{project_id}", status_code=204, summary="프로젝트 삭제")
    def delete_project(project_id: str) -> Response:
        store.delete_project(project_id)
        return Response(status_code=204)

    # -- 씬 단위 수정(브릿지가 쓰는 편의 엔드포인트) -------------------------
    @app.put("/api/projects/{project_id}/scenes/{scene_id}", summary="씬 하나만 수정")
    def update_scene(project_id: str, scene_id: str, payload: SceneIn) -> dict[str, Any]:
        try:
            project = store.update_scene(project_id, scene_id, _payload(payload))
        except KeyError as exc:
            project = store.get_project(project_id)
            raise HTTPException(
                status_code=404,
                detail={
                    "message": f"씬을 찾을 수 없습니다: {scene_id}",
                    "scene_ids": project["scene_ids"],
                },
            ) from exc
        scene = next((item for item in project["scenes"] if item.get("id") == scene_id), None)
        return {"scene": scene, "project": project}

    # -- 편 상태 ----------------------------------------------------------
    @app.put("/api/projects/{project_id}/episode", summary="편 상태·단계·프로필 수정")
    def update_episode(project_id: str, payload: EpisodeIn) -> dict[str, Any]:
        body = _payload(payload)
        _validate_profile_fields(body)
        return store.update_episode(project_id, body)

    # -- 사용 소재(중복 필터) --------------------------------------------
    @app.get("/api/projects/{project_id}/assets/used", summary="이미 쓴 소재 목록")
    def get_used_assets(project_id: str) -> dict[str, Any]:
        return {"project_id": project_id, **store.get_used_assets(project_id)}

    @app.post("/api/projects/{project_id}/assets/used", status_code=201, summary="이미 쓴 소재 등록")
    def record_used_assets(project_id: str, payload: UsedAssetsIn) -> dict[str, Any]:
        body = _payload(payload)
        assets = body.pop("assets", [])
        result = store.record_used_assets(
            project_id,
            assets,
            source=str(body.get("source") or ""),
            scene_id=str(body.get("scene_id") or ""),
        )
        return {"project_id": project_id, **result}

    @app.post("/api/projects/{project_id}/assets/filter", summary="후보 소재 중복 필터")
    def filter_assets(project_id: str, payload: AssetFilterIn) -> dict[str, Any]:
        body = _payload(payload)
        result = store.filter_assets(project_id, body.get("assets") or [])
        return {"project_id": project_id, **result}

    # -- 소재 파일(프로젝트 assets/ 폴더) -------------------------------
    @app.get("/api/projects/{project_id}/assets", summary="프로젝트 소재 파일 목록")
    def list_assets(project_id: str, dir: str | None = Query(default=None, description="assets 기준 하위 폴더")) -> dict[str, Any]:
        return store.list_assets(project_id, str(dir or ""))

    @app.get("/api/projects/{project_id}/assets/file", summary="소재 파일 내용(미리보기)")
    def get_asset_file(project_id: str, path: str = Query(description="assets 기준 상대 경로")) -> FileResponse:
        try:
            target = store.asset_file(project_id, path)
        except StoryValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return FileResponse(target, filename=target.name)

    @app.post("/api/projects/{project_id}/assets/{filename}", status_code=201, summary="소재 파일 업로드(본문=파일 바이트)")
    async def upload_asset(project_id: str, filename: str, request: Request) -> dict[str, Any]:
        payload = await request.body()
        try:
            entry = store.save_asset(project_id, filename, payload)
        except StoryValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"project_id": project_id, "asset": entry}

    # -- 대본·음성 동기화 -------------------------------------------------
    @app.post("/api/projects/{project_id}/tts-sync", summary="문장별 TTS 재합성 + 타임코드")
    def tts_sync(project_id: str, payload: TTSSyncIn | None = None) -> dict[str, Any]:
        body = _payload(payload)
        return sync_project(
            store,
            project_id,
            lang=body.get("lang"),
            profile=body.get("profile"),
            inner=body.get("inner"),
            speed=body.get("speed"),
            voice=body.get("voice"),
            force=bool(body.get("force")),
            scene_durations=body.get("scene_durations"),
            sentences=body.get("sentences"),
        )

    @app.post("/api/projects/{project_id}/tts-sync/jobs", status_code=202, summary="문장별 TTS 재합성 잡 등록(비동기)")
    def tts_sync_job(project_id: str, payload: TTSSyncIn | None = None) -> dict[str, Any]:
        job = tts_runner.submit(project_id, _payload(payload))
        return {
            "job_id": job["job_id"],
            "project_id": job["project_id"],
            "kind": job.get("kind"),
            "status": job["status"],
            "poll_url": f"/api/jobs/{job['job_id']}",
        }

    # -- 대본 기획(플래너) -------------------------------------------------
    @app.post("/api/projects/{project_id}/plan", summary="대본 기획 — 계획서를 만들고 대본에 반영")
    def plan_script(project_id: str, payload: PlanIn | None = None) -> dict[str, Any]:
        body = _payload(payload)
        return plan_project(
            store,
            project_id,
            topic=body.get("topic"),
            planner=body.get("planner"),
            palette=body.get("palette"),
            scenes=body.get("scenes"),
            duration_s=body.get("duration_s"),
            languages=body.get("languages"),
            lang=body.get("lang"),
            seed=body.get("seed"),
            apply=bool(body.get("apply", True)),
        )

    # -- 후킹 첫 문장 칩 ---------------------------------------------------
    @app.post("/api/projects/{project_id}/hook-chips", summary="후킹 첫 문장 후보")
    def hook_chips(project_id: str, payload: HookChipsIn | None = None) -> dict[str, Any]:
        body = _payload(payload)
        detail = store.get_project(project_id)
        topic = str(body.get("topic") or "").strip() or str(detail.get("title_text") or project_id)
        profile_ref = str(body.get("profile") or detail.get("profile") or "").strip()
        tone = body.get("tone") or _project_tone(profile_ref)
        try:
            from src.planner.hooks import build_hook_chips  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - 파이프라인 없는 배포
            raise HTTPException(
                status_code=503,
                detail=f"후킹 칩 모듈(src.planner.hooks)을 불러올 수 없습니다: {exc}",
            ) from exc
        result = build_hook_chips(
            topic,
            tone=str(tone or "epic_story"),
            profile=profile_ref,
            count=body.get("count", 3),
            lang=str(body.get("lang") or detail.get("default_lang") or "ko"),
            candidates=body.get("candidates"),
        )
        return {"project_id": project_id, **result.to_dict()}

    # -- 프로필 ----------------------------------------------------------
    @app.get("/api/profiles", summary="프로필 목록(선택 드롭다운)")
    def list_profiles() -> dict[str, Any]:
        root = Path(__file__).resolve().parents[2]
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        try:
            from src.profile import profile_summaries  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=503,
                detail=f"프로필 모듈(src.profile)을 불러올 수 없습니다: {exc}",
            ) from exc
        items = profile_summaries()
        tones: list[str] = []
        try:
            from src.planner.hooks import known_tones  # type: ignore[import-not-found]

            tones = known_tones()
        except Exception:  # noqa: BLE001 - 톤 목록은 없어도 프로필 목록은 보여 준다
            tones = []
        return {"profiles": items, "count": len(items), "default": DEFAULT_PROFILE, "planner_tones": tones}

    # -- 렌더 --------------------------------------------------------------
    @app.post("/api/projects/{project_id}/render", status_code=202, summary="렌더 잡 등록")
    def render_project(project_id: str, payload: RenderIn | None = None) -> dict[str, Any]:
        try:
            job = runner.submit(project_id, _payload(payload))
        except ValueError as exc:  # 잘못된 mode/profile 값
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "job_id": job["job_id"],
            "project_id": job["project_id"],
            "status": job["status"],
            "mode": job["mode"],
            "poll_url": f"/api/jobs/{job['job_id']}",
        }

    @app.get("/api/jobs/{job_id}", summary="렌더 진행률")
    def get_job(job_id: str) -> dict[str, Any]:
        job = runner.registry.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"잡을 찾을 수 없습니다: {job_id}")
        return job

    def _cancel_job(job_id: str) -> dict[str, Any]:
        job = runner.cancel(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"잡을 찾을 수 없습니다: {job_id}")
        return {
            "job_id": job["job_id"],
            "project_id": job["project_id"],
            "status": job["status"],
            "cancelled": job["status"] == "cancelled",
            "cancel_requested": bool(job.get("cancel_requested")),
            "message": job.get("message"),
            "job": job,
        }

    @app.delete("/api/jobs/{job_id}", summary="렌더 잡 취소")
    def cancel_job(job_id: str) -> dict[str, Any]:
        return _cancel_job(job_id)

    @app.post("/api/jobs/{job_id}/cancel", summary="렌더 잡 취소(POST 별칭)")
    def cancel_job_post(job_id: str) -> dict[str, Any]:
        return _cancel_job(job_id)

    @app.get("/api/jobs", summary="잡 목록(최신순)")
    def list_jobs(
        project_id: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        kind: str | None = Query(default=None, description="잡 종류(render | tts_sync)"),
    ) -> dict[str, Any]:
        jobs = runner.registry.list(project_id=project_id, limit=limit, kind=kind)
        return {"jobs": jobs, "count": len(jobs)}

    # -- 메타 --------------------------------------------------------------
    @app.get("/api/meta", summary="서버 능력/설정 요약")
    def meta() -> dict[str, Any]:
        from .jobs import pipeline_available

        return {
            "service": "shorts-pipeline",
            "version": __version__,
            "projects_dir": str(store.root),
            "pipeline_available": pipeline_available(runner.repo_root),
            "render_mode": runner.mode,
            "render_modes": list(MODES),
            "default_render_mode": MODE_AUTO,
            "render_workers": runner.max_workers,
            "tts_sync_workers": tts_runner.max_workers,
            "job_history": True,
        }

    return app


def cors_origins_from_env() -> list[str]:
    raw = os.environ.get(CORS_ENV)
    if not raw:
        return list(DEFAULT_CORS_ORIGINS)
    return [item.strip() for item in raw.split(",") if item.strip()]


app = create_app()
