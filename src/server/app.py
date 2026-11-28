"""쇼츠 파이프라인 경량 API 서버.

    uvicorn src.server.app:app --reload --port 8000

관제실(control-room) 상단 상태 바와 웹 UI 가 쓰는 최소 API 만 담는다.

    GET    /api/health                     상태 바용 헬스체크
    GET    /api/projects                   프로젝트 목록
    POST   /api/projects                   프로젝트 생성
    GET    /api/projects/{id}              프로젝트 상세(대본 포함)
    PUT    /api/projects/{id}              씬 대본/설정 저장(부분 수정)
    DELETE /api/projects/{id}              프로젝트 삭제
    POST   /api/projects/{id}/render       렌더 잡 등록 -> job_id
    GET    /api/jobs/{job_id}              렌더 진행률 조회
    GET    /api/jobs?project_id=...        잡 목록(최신순)

인증은 없다. 로컬(127.0.0.1)에서 관제실·웹 UI 와만 쓰는 전제이고, 외부에 열어야 한다면
리버스 프록시 뒤에 두고 ``SHORTS_CORS_ALLOW_ORIGINS`` 를 좁혀야 한다.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from . import __version__
from .jobs import MODE_AUTO, MODES, JobRegistry, RenderRunner
from .schema import StoryValidationError
from .store import ProjectExists, ProjectNotFound, ProjectStore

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
    """렌더 요청. 생략하면 프로필 default, 대본의 모든 언어."""

    model_config = ConfigDict(extra="allow")

    profile: str = "default"
    langs: list[str] | None = None
    dry_run: bool = False
    stills_only: bool = False
    bgm: str | None = None
    mode: str | None = None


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
    registry = JobRegistry()
    runner = runner or RenderRunner(store, registry=registry)

    app = FastAPI(
        title="shorts-pipeline API",
        version=__version__,
        description="릴스/쇼츠 파이프라인용 경량 FastAPI 서버 (관제실·웹 UI 연동)",
    )
    app.state.store = store
    app.state.runner = runner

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

    # -- 상태 --------------------------------------------------------------
    @app.get("/api/health", summary="관제실 상태 바용 헬스체크")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "shorts-pipeline"}

    # -- 프로젝트 ----------------------------------------------------------
    @app.get("/api/projects", summary="프로젝트 목록")
    def list_projects() -> dict[str, Any]:
        projects = store.list_projects()
        return {"projects": projects, "count": len(projects)}

    @app.post("/api/projects", status_code=201, summary="프로젝트 생성")
    def create_project(payload: ProjectIn) -> dict[str, Any]:
        return store.create_project(_payload(payload))

    @app.get("/api/projects/{project_id}", summary="프로젝트 상세")
    def get_project(project_id: str) -> dict[str, Any]:
        return store.get_project(project_id)

    @app.put("/api/projects/{project_id}", summary="씬 대본/설정 저장")
    def update_project(project_id: str, payload: ProjectIn) -> dict[str, Any]:
        return store.update_project(project_id, _payload(payload))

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

    @app.get("/api/jobs", summary="잡 목록(최신순)")
    def list_jobs(
        project_id: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        jobs = runner.registry.list(project_id=project_id, limit=limit)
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
        }

    return app


def cors_origins_from_env() -> list[str]:
    raw = os.environ.get(CORS_ENV)
    if not raw:
        return list(DEFAULT_CORS_ORIGINS)
    return [item.strip() for item in raw.split(",") if item.strip()]


app = create_app()
