"""경량 API 서버 · MCP 브릿지 스모크 테스트.

    pip install -r requirements-server.txt
    python -m pytest tests/test_server_smoke.py -q

서버(TestClient) — 헬스체크, 프로젝트 CRUD, 씬 수정, 렌더 잡 등록/진행률
브릿지 — 로컬 백엔드로 도구 4종, stdio MCP 서버(하위 프로세스)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from src.mcp_bridge import tools as bridge_tools  # noqa: E402
from src.server.app import create_app  # noqa: E402
from src.server.jobs import RenderRunner  # noqa: E402
from src.server.store import ProjectStore  # noqa: E402

TERMINAL = {"succeeded", "failed", "unavailable", "cancelled"}

SAMPLE_SCENES = [
    {
        "narration": "밤이 올림포스를 덮었다. 제우스는 예언을 떠올린다.",
        "heading": "예언",
        "visual": "2.5D 종이 디오라마, 크림색 달",
        "duration_hint_s": 8,
        "mood": "night",
    },
    {
        "id": "scene_02",
        "narration": {"ko": "그는 메티스를 삼켰다.", "en": "He swallowed Metis whole."},
        "heading": {"ko": "삼킨 예언", "en": "Swallowed Fate"},
    },
]


@pytest.fixture()
def store(tmp_path: Path) -> ProjectStore:
    return ProjectStore(tmp_path / "projects")


@pytest.fixture()
def client(store: ProjectStore, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SHORTS_RENDER_MODE", "mock")
    app = create_app(store=store)
    with TestClient(app) as test_client:
        yield test_client


def _create(client: TestClient, **overrides) -> dict:
    payload = {
        "id": "athena-birth",
        "title": {"ko": "아테나의 탄생", "en": "The Birth of Athena"},
        "scenes": SAMPLE_SCENES,
        "meta": {"series": "그리스로마 신화"},
    }
    payload.update(overrides)
    response = client.post("/api/projects", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _wait_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in TERMINAL:
            return last
        time.sleep(0.05)
    raise AssertionError(f"잡이 끝나지 않았습니다: {last}")


# ---------------------------------------------------------------------------
# 서버
# ---------------------------------------------------------------------------
def test_health_and_cors(client: TestClient) -> None:
    response = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "shorts-pipeline"}
    assert response.headers.get("access-control-allow-origin") == "*"


def test_meta_reports_capabilities(client: TestClient) -> None:
    data = client.get("/api/meta").json()
    assert data["service"] == "shorts-pipeline"
    assert data["render_mode"] == "mock"
    assert isinstance(data["pipeline_available"], bool)


def test_project_crud_roundtrip(client: TestClient, store: ProjectStore) -> None:
    project = _create(client)
    assert project["id"] == "athena-birth"
    assert project["scene_count"] == 2
    assert project["scene_ids"] == ["scene_01", "scene_02"]
    assert project["display_title"] == "아테나의 탄생"
    assert project["title_text"] == "아테나의 탄생"

    # 단일 진실 공급원: projects/{id}/story.json
    story_path = store.story_path("athena-birth")
    assert story_path.is_file()
    story = json.loads(story_path.read_text(encoding="utf-8"))
    assert story["slug"] == "아테나의-탄생"  # 제목에서 만든 슬러그(파이프라인과 같은 규칙)
    assert story["title"]["ko"] == "아테나의 탄생"
    assert story["scenes"][0]["narration"]["ko"].startswith("밤이 올림포스를")
    assert story["meta"]["control_room"]["created_at"]

    listing = client.get("/api/projects").json()
    assert listing["count"] == 1
    assert listing["projects"][0]["id"] == "athena-birth"

    updated = client.put(
        "/api/projects/athena-birth",
        json={
            "title": {"ko": "아테나, 지혜의 탄생"},
            "scenes": [
                {**story["scenes"][0], "narration": {"ko": "수정된 첫 장면", "en": "Rewritten first scene"}},
                story["scenes"][1],
            ],
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["title"]["ko"] == "아테나, 지혜의 탄생"
    assert body["title"]["en"] == "The Birth of Athena"  # 언어 단위 병합
    assert body["scenes"][0]["narration"]["en"] == "Rewritten first scene"

    stored = json.loads(story_path.read_text(encoding="utf-8"))
    assert stored["scenes"][0]["narration"]["ko"] == "수정된 첫 장면"

    assert client.get("/api/projects/no-such-project").status_code == 404
    assert client.put("/api/projects/no-such-project", json={"title": "x"}).status_code == 404


def test_create_generates_id_from_title(client: TestClient) -> None:
    project = _create(client, id=None, title="Athena Birth")
    assert project["id"] == "athena-birth"
    second = _create(client, id=None, title="Athena Birth")
    assert second["id"] == "athena-birth-2"
    # 다국어 제목: 기본 언어가 한글이면 ASCII 슬러그가 나오는 쪽(영어)을 쓴다
    localized = _create(client, id=None, title={"ko": "아테나", "en": "Athena Rising"})
    assert localized["id"] == "athena-rising"


def test_create_validation_errors(client: TestClient) -> None:
    assert client.post("/api/projects", json={"title": "씬 없음", "scenes": []}).status_code == 400
    assert client.post("/api/projects", json={"title": "나레이션 없음", "scenes": [{"heading": "x"}]}).status_code == 400
    duplicate = client.post(
        "/api/projects",
        json={
            "title": "중복",
            "scenes": [
                {"id": "same", "narration": "a"},
                {"id": "same", "narration": "b"},
            ],
        },
    )
    assert duplicate.status_code == 400 and "중복" in duplicate.text
    bad_id = client.post("/api/projects", json={"id": "Bad/ID", "title": "x", "scenes": [{"narration": "a"}]})
    assert bad_id.status_code == 400
    conflict = client.post(
        "/api/projects",
        json={"id": "dup", "title": "dup", "scenes": [{"narration": "a"}]},
    )
    assert conflict.status_code == 201
    assert client.post("/api/projects", json={"id": "dup", "title": "dup", "scenes": [{"narration": "a"}]}).status_code == 409


def test_update_single_scene_merges_languages(client: TestClient) -> None:
    _create(client)
    response = client.put(
        "/api/projects/athena-birth/scenes/scene_02",
        json={"narration": {"en": "He swallowed her whole."}, "mood": "dusk"},
    )
    assert response.status_code == 200, response.text
    scene = response.json()["scene"]
    assert scene["narration"]["ko"] == "그는 메티스를 삼켰다."
    assert scene["narration"]["en"] == "He swallowed her whole."
    assert scene["mood"] == "dusk"

    missing = client.put("/api/projects/athena-birth/scenes/scene_99", json={"mood": "dawn"})
    assert missing.status_code == 404
    assert missing.json()["detail"]["scene_ids"] == ["scene_01", "scene_02"]


def test_render_job_registration_and_polling(client: TestClient) -> None:
    _create(client)
    response = client.post("/api/projects/athena-birth/render", json={"langs": ["ko"], "profile": "default"})
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["job_id"].startswith("job_")
    assert accepted["poll_url"] == f"/api/jobs/{accepted['job_id']}"

    job = _wait_job(client, accepted["job_id"])
    # 이 브랜치에는 src.pipeline 이 없으므로 모의(unavailable)로 정직하게 마감한다.
    assert job["status"] == "unavailable"
    assert job["mode"] == "mock"
    assert job["outputs"] == []
    assert "파이프라인" in job["message"]

    jobs = client.get("/api/jobs", params={"project_id": "athena-birth"}).json()
    assert jobs["count"] == 1
    assert jobs["jobs"][0]["job_id"] == accepted["job_id"]

    assert client.post("/api/projects/nope/render", json={}).status_code == 404
    assert client.get("/api/jobs/job_missing").status_code == 404
    assert client.post(
        "/api/projects/athena-birth/render", json={"mode": "turbo"}
    ).status_code == 400


def test_list_skips_broken_story(client: TestClient, store: ProjectStore) -> None:
    _create(client)
    broken = store.root / "broken-project"
    broken.mkdir(parents=True)
    (broken / "story.json").write_text("{not json", encoding="utf-8")
    listing = client.get("/api/projects").json()
    assert listing["count"] == 1


def test_delete_project(client: TestClient, store: ProjectStore) -> None:
    _create(client)
    assert client.delete("/api/projects/athena-birth").status_code == 204
    assert not store.story_path("athena-birth").exists()
    assert client.get("/api/projects/athena-birth").status_code == 404


# ---------------------------------------------------------------------------
# P0-4 — 동시 렌더 격리 · 취소 · 타임아웃 · 잡 이력
# ---------------------------------------------------------------------------
def test_render_jobs_use_a_separate_work_dir_per_job(client: TestClient) -> None:
    """같은 프로젝트를 두 번 렌더해도 잡마다 다른 빌드 폴더를 쓴다(클립·자막 덮어쓰기 방지)."""
    _create(client)
    work_dirs: list[str] = []
    job_ids: list[str] = []
    for _ in range(2):
        response = client.post(
            "/api/projects/athena-birth/render",
            json={"mode": "pipeline", "langs": ["ko"], "dry_run": True},
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        job = _wait_job(client, job_id)
        assert job["status"] == "succeeded", job
        job_ids.append(job_id)
        work_dirs.append(job["outputs"][0]["work_dir"])

    assert work_dirs[0] != work_dirs[1]
    for job_id, work_dir in zip(job_ids, work_dirs):
        assert Path(work_dir).name == job_id
        assert Path(work_dir).parent.name == "build"


def _slow_pipeline(runner):
    """외부 엔진 없이 '오래 걸리는 렌더'를 흉내 낸다(장면마다 log 훅 = 취소 확인 지점)."""

    def _fake(job_id: str, project_id: str, options):
        hook = runner._log_hook(job_id)
        for _ in range(500):
            hook(f"[{job_id}] 가짜 장면 렌더")
            time.sleep(0.01)
        return (
            [
                {
                    "lang": "ko",
                    "output_path": "output_ko.mp4",
                    "duration_s": 1.0,
                    "subtitle_path": None,
                    "work_dir": None,
                    "scenes": 1,
                    "dry_run": False,
                }
            ],
            [],
        )

    return _fake


def test_cancel_queued_and_running_jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """워커가 하나면 둘째 잡은 대기한다 — 대기는 즉시, 실행 중은 다음 단계에서 취소된다."""
    from src.server.jobs import RenderRunner

    monkeypatch.setenv("SHORTS_RENDER_MODE", "pipeline")
    store = ProjectStore(tmp_path / "projects")
    runner = RenderRunner(store, max_workers=1)
    runner._render_with_pipeline = _slow_pipeline(runner)  # type: ignore[method-assign]
    with TestClient(create_app(store=store, runner=runner)) as client:
        _create(client)
        first = client.post("/api/projects/athena-birth/render", json={"langs": ["ko"]}).json()["job_id"]
        deadline = time.time() + 10
        while time.time() < deadline and runner.registry.get(first)["status"] != "running":
            time.sleep(0.02)
        assert runner.registry.get(first)["status"] == "running"

        second = client.post("/api/projects/athena-birth/render", json={"langs": ["ko"]}).json()["job_id"]
        assert runner.registry.get(second)["status"] in {"queued", "running"}
        # 워커가 하나이므로 둘째는 대기 상태여야 한다(취소 즉시 끝나는지 보기 위한 전제).
        assert runner.registry.get(second)["status"] == "queued"

        cancelled = client.delete(f"/api/jobs/{second}")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["cancelled"] is True
        assert runner.registry.get(second)["status"] == "cancelled"

        running_cancel = client.post(f"/api/jobs/{first}/cancel")
        assert running_cancel.status_code == 200, running_cancel.text
        assert running_cancel.json()["cancel_requested"] is True
        deadline = time.time() + 10
        while time.time() < deadline:
            job = runner.registry.get(first)
            if job["status"] in TERMINAL:
                break
            time.sleep(0.02)
        job = runner.registry.get(first)
        assert job["status"] == "cancelled", job
        assert job["finished_at"]

        assert client.delete("/api/jobs/job_missing").status_code == 404
        assert client.post("/api/jobs/job_missing/cancel").status_code == 404
    runner.shutdown(wait=True)


def test_job_status_survives_a_server_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """잡 상태 JSON 영속화 — 새 프로세스(새 레지스트리)에서도 완료/실패 이력을 본다."""
    monkeypatch.setenv("SHORTS_RENDER_MODE", "mock")
    store = ProjectStore(tmp_path / "projects")
    with TestClient(create_app(store=store)) as client:
        _create(client)
        job_id = client.post("/api/projects/athena-birth/render", json={"langs": ["ko"]}).json()["job_id"]
        job = _wait_job(client, job_id)
        assert job["status"] == "unavailable"

    history = tmp_path / "projects" / "athena-birth" / "jobs" / f"{job_id}.json"
    assert history.is_file(), "잡 상태 JSON 이 남지 않았습니다"
    assert json.loads(history.read_text(encoding="utf-8"))["status"] == "unavailable"

    # “재시작”: 같은 폴더를 보는 새 스토어·새 레지스트리
    restarted = create_app(store=ProjectStore(tmp_path / "projects"))
    with TestClient(restarted) as client:
        loaded = client.get(f"/api/jobs/{job_id}")
        assert loaded.status_code == 200, loaded.text
        assert loaded.json()["status"] == "unavailable"
        listing = client.get("/api/jobs", params={"project_id": "athena-birth"}).json()
        assert [item["job_id"] for item in listing["jobs"]] == [job_id]


def test_cancelling_a_finished_job_leaves_it_alone(client: TestClient) -> None:
    _create(client)
    job_id = client.post("/api/projects/athena-birth/render", json={"langs": ["ko"]}).json()["job_id"]
    assert _wait_job(client, job_id)["status"] == "unavailable"

    response = client.delete(f"/api/jobs/{job_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "unavailable" and body["cancelled"] is False


# ---------------------------------------------------------------------------
# P1-2 — 서버 잡의 실제 렌더 실행 경로(_render_with_pipeline)
# ---------------------------------------------------------------------------
#: CI 에서 몇 초에 끝나는 축소 프로필(무음 TTS, 320x568, ultrafast).
TINY_PIPELINE_PROFILE = """extends: default
name: tiny_pipeline
video:
  width: 320
  height: 568
  fps: 10
  crf: 34
  preset: ultrafast
tts:
  provider: silent
  speed: 1.0
  rate: "+0%"
output:
  dir: output
  work_dir: build
  filename: "output_{lang}.mp4"
"""


def test_pipeline_render_execution_path_succeeds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """렌더 API -> 잡 스레드 -> build_language -> mp4 까지 실제로 돌아 `succeeded` 가 되는지.

    다른 렌더 테스트는 `SHORTS_RENDER_MODE=mock` 이라 `_render_with_pipeline` 을 한 번도
    실행하지 않는다(감사 P1-2). 여기서는 축소 프로필 + 무음 TTS 로 실제 경로를 끝까지 돌린다.
    """
    from src.media import has_ffmpeg, probe_media
    from src.server.jobs import RenderRunner

    try:
        import PIL  # noqa: F401
    except ImportError:  # pragma: no cover
        pytest.skip("Pillow 없음: simple_card 렌더러를 쓸 수 없습니다")
    if not has_ffmpeg():  # pragma: no cover
        pytest.skip("ffmpeg 없음: 실제 렌더 테스트를 건너뜁니다")

    monkeypatch.delenv("SHORTS_RENDER_MODE", raising=False)
    profile_path = tmp_path / "tiny_pipeline.yaml"
    profile_path.write_text(TINY_PIPELINE_PROFILE, encoding="utf-8")
    store = ProjectStore(tmp_path / "projects")
    runner = RenderRunner(store, mode="pipeline")
    with TestClient(create_app(store=store, runner=runner)) as client:
        _create(
            client,
            scenes=[
                {"narration": "짧은 첫 장면입니다."},
                {"narration": "두 번째 장면입니다.", "duration_hint_s": 2},
            ],
        )
        response = client.post(
            "/api/projects/athena-birth/render",
            json={"mode": "pipeline", "profile": str(profile_path), "langs": ["ko"]},
        )
        assert response.status_code == 202, response.text
        job = _wait_job(client, response.json()["job_id"], timeout=120)
        assert job["status"] == "succeeded", job.get("error") or job
        assert job["mode"] == "pipeline" and job["progress"] == 100
        assert not job["warnings"], job["warnings"]

        output = job["outputs"][0]
        path = Path(output["output_path"])
        assert path.is_file() and path.suffix == ".mp4" and path.stat().st_size > 0
        assert output["duration_s"] > 1.0
        assert Path(output["subtitle_path"]).is_file()
        assert Path(output["work_dir"]).name == job["job_id"]
        media = probe_media(path)
        assert media["video"]["width"] == 320 and media["video"]["height"] == 568
        assert media["duration_s"] == pytest.approx(output["duration_s"], abs=0.8)
    runner.shutdown(wait=True)




# ---------------------------------------------------------------------------
# 부분 렌더(scene_ids) — P2-6
# ---------------------------------------------------------------------------
def test_scene_ids_validation_and_dry_run_cover_selected_scenes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SHORTS_RENDER_MODE", raising=False)
    store = ProjectStore(tmp_path / "projects")
    runner = RenderRunner(store, mode="pipeline")
    with TestClient(create_app(store=store, runner=runner)) as client:
        _create(
            client,
            scenes=[
                {"narration": "첫 장면입니다.", "duration_hint_s": 2},
                {"narration": "둘째 장면입니다.", "duration_hint_s": 3},
                {"narration": "셋째 장면입니다.", "duration_hint_s": 4},
            ],
        )
        # 없는 씬 id 는 대본을 렌더하기 전에 400 으로 돌려준다.
        bad = client.post("/api/projects/athena-birth/render", json={"scene_ids": ["scene_99"]})
        assert bad.status_code == 400
        assert "scene_99" in bad.text and "scene_01" in bad.text

        full = _wait_job(client, client.post("/api/projects/athena-birth/render", json={"dry_run": True, "langs": ["ko"]}).json()["job_id"])
        assert full["status"] == "succeeded"

        partial = client.post(
            "/api/projects/athena-birth/render",
            json={"dry_run": True, "langs": ["ko"], "scene_ids": ["scene_01", "scene_03"]},
        )
        assert partial.status_code == 202, partial.text
        job = _wait_job(client, partial.json()["job_id"])
        assert job["status"] == "succeeded", job
        output = job["outputs"][0]
        assert output["scene_ids"] == ["scene_01", "scene_03"]
        assert output["partial"] is True
        assert output["scenes"] == 2
        assert "_partial_scene_01-scene_03" in Path(output["output_path"]).name
        # 선택한 컷 길이(2+4)만 계산하고, 전체(2+3+4+패딩)보다 짧다.
        assert output["duration_s"] == pytest.approx(6.0, abs=0.8)  # 2+4초 + 프로필 패딩
        assert output["duration_s"] < full["outputs"][0]["duration_s"] - 2.0
        assert any("부분 렌더: 2/3컷" in warning for warning in job["warnings"])
    runner.shutdown(wait=True)


def test_scene_ids_real_partial_render_writes_separate_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """부분 렌더가 실제 mp4 를 만들고, 전체 산출물 이름을 덮지 않는가."""
    from src.media import has_ffmpeg, probe_media

    try:
        import PIL  # noqa: F401
    except ImportError:  # pragma: no cover
        pytest.skip("Pillow 없음: simple_card 렌더러를 쓸 수 없습니다")
    if not has_ffmpeg():  # pragma: no cover
        pytest.skip("ffmpeg 없음: 실제 렌더 테스트를 건너뜁니다")

    monkeypatch.delenv("SHORTS_RENDER_MODE", raising=False)
    profile_path = tmp_path / "tiny_pipeline.yaml"
    profile_path.write_text(TINY_PIPELINE_PROFILE, encoding="utf-8")
    store = ProjectStore(tmp_path / "projects")
    runner = RenderRunner(store, mode="pipeline")
    with TestClient(create_app(store=store, runner=runner)) as client:
        _create(
            client,
            scenes=[
                {"narration": "첫 장면입니다.", "duration_hint_s": 2},
                {"narration": "둘째 장면입니다.", "duration_hint_s": 2},
                {"narration": "셋째 장면입니다.", "duration_hint_s": 2},
            ],
        )
        response = client.post(
            "/api/projects/athena-birth/render",
            json={"mode": "pipeline", "profile": str(profile_path), "langs": ["ko"], "scene_ids": ["scene_02"]},
        )
        assert response.status_code == 202, response.text
        job = _wait_job(client, response.json()["job_id"], timeout=120)
        assert job["status"] == "succeeded", job.get("error") or job
        output = job["outputs"][0]
        path = Path(output["output_path"])
        assert path.is_file() and path.stat().st_size > 0
        assert "_partial_scene_02" in path.name
        assert output["duration_s"] < 4.0  # 셋 다 렌더한 6초대가 아니다
        assert probe_media(path)["duration_s"] == pytest.approx(output["duration_s"], abs=0.8)
        assert "부분 렌더 완료(1컷)" in job["message"]
        # 전체 렌더 파일(output_ko.mp4)은 만들어지지 않았다.
        assert not (path.parent / "output_ko.mp4").exists()
    runner.shutdown(wait=True)


# ---------------------------------------------------------------------------
# MCP 브릿지
# ---------------------------------------------------------------------------
@pytest.fixture()
def local_backend(tmp_path: Path) -> bridge_tools.LocalBackend:
    return bridge_tools.LocalBackend(projects_dir=tmp_path / "projects", mode="mock")


def test_bridge_tool_specs() -> None:
    names = [tool["name"] for tool in bridge_tools.list_tools()]
    assert names == [
        "shorts_create_project",
        "shorts_update_scene",
        "shorts_render_video",
        "shorts_get_status",
        "shorts_plan_script",
        "shorts_hook_chips",
        "shorts_tts_sync",
    ]
    for tool in bridge_tools.list_tools():
        assert tool["inputSchema"]["type"] == "object"
        assert tool["description"]


def test_bridge_end_to_end(local_backend: bridge_tools.LocalBackend) -> None:
    created = bridge_tools.invoke(
        "shorts_create_project",
        {
            "title": "브릿지 테스트",
            "default_lang": "ko",
            "scenes": [
                {"narration": "첫 장면", "heading": "시작"},
                {"narration": "둘째 장면"},
            ],
        },
        backend=local_backend,
    )
    project_id = created["project"]["id"]
    assert created["project"]["scene_count"] == 2

    updated = bridge_tools.invoke(
        "shorts_update_scene",
        {"project_id": project_id, "scene_id": "scene_02", "narration": "고친 둘째 장면"},
        backend=local_backend,
    )
    assert updated["scene"]["narration"]["ko"] == "고친 둘째 장면"

    status = bridge_tools.invoke("shorts_get_status", {"project_id": project_id}, backend=local_backend)
    assert status["project"]["id"] == project_id
    assert status["latest_job"] is None

    rendered = bridge_tools.invoke("shorts_render_video", {"project_id": project_id}, backend=local_backend)
    job_id = rendered["job"]["job_id"]
    deadline = time.time() + 10
    while time.time() < deadline:
        job_status = bridge_tools.invoke("shorts_get_status", {"job_id": job_id}, backend=local_backend)["job"]
        if job_status["status"] in TERMINAL:
            break
        time.sleep(0.05)
    assert job_status["status"] == "unavailable"
    assert job_status["mode"] == "mock"

    envelope = bridge_tools.call_tool("shorts_get_status", {"project_id": project_id}, backend=local_backend)
    assert envelope["isError"] is False
    assert json.loads(envelope["content"][0]["text"])["project"]["id"] == project_id


def test_bridge_plan_script_returns_plan_and_replaces_scenes(local_backend: bridge_tools.LocalBackend) -> None:
    created = bridge_tools.invoke(
        "shorts_create_project",
        {"title": "크툴루의 귀환", "default_lang": "ko", "scenes": [{"narration": "시작"}]},
        backend=local_backend,
    )
    project_id = created["project"]["id"]

    planned = bridge_tools.invoke("shorts_plan_script", {"project_id": project_id, "palette": "cthulhu_abyss"}, backend=local_backend)
    assert planned["planner"] == "rule" and planned["applied"] is True
    assert planned["scene_count"] == 6
    assert planned["palette"] == "cthulhu_abyss"
    assert planned["plan"]["schema"] == "shorts-pipeline/plan@1"

    project = bridge_tools.invoke("shorts_get_status", {"project_id": project_id}, backend=local_backend)["project"]
    assert project["scene_count"] == 6
    assert project["meta"]["control_room"]["plan"]["palette"]["name"] == "cthulhu_abyss"

    preview = bridge_tools.invoke(
        "shorts_plan_script", {"project_id": project_id, "apply": False, "scenes": 5}, backend=local_backend
    )
    assert preview["applied"] is False and preview["scene_count"] == 5
    assert bridge_tools.invoke("shorts_get_status", {"project_id": project_id}, backend=local_backend)["project"][
        "scene_count"
    ] == 6


def test_bridge_tts_sync_async_returns_job(local_backend: bridge_tools.LocalBackend) -> None:
    """P2-5: MCP 도구도 async=true 면 잡으로 등록하고 shorts_get_status 로 결과를 준다."""
    created = bridge_tools.invoke(
        "shorts_create_project",
        {"title": "tts 잡", "default_lang": "ko", "scenes": [{"narration": "첫 문장입니다. 둘째 문장입니다."}]},
        backend=local_backend,
    )
    project_id = created["project"]["id"]

    submitted = bridge_tools.invoke(
        "shorts_tts_sync", {"project_id": project_id, "inner": "silent", "async": True}, backend=local_backend
    )
    job_id = submitted["job"]["job_id"]
    assert submitted["job"]["kind"] == "tts_sync"

    deadline = time.time() + 10
    job: dict = {}
    while time.time() < deadline:
        job = bridge_tools.invoke("shorts_get_status", {"job_id": job_id}, backend=local_backend)["job"]
        if job["status"] in TERMINAL:
            break
        time.sleep(0.05)
    assert job["status"] == "succeeded", job
    assert job["result"]["scene_count"] == 1
    assert job["result"]["scenes"][0]["sentences"]

    sync = bridge_tools.invoke("shorts_tts_sync", {"project_id": project_id, "inner": "silent"}, backend=local_backend)
    assert sync["scene_count"] == 1


def test_bridge_errors_are_reported(local_backend: bridge_tools.LocalBackend) -> None:
    unknown = bridge_tools.call_tool("shorts_fly_to_moon", {}, backend=local_backend)
    assert unknown["isError"] is True

    missing = bridge_tools.call_tool("shorts_get_status", {"project_id": "nope"}, backend=local_backend)
    assert missing["isError"] is True
    assert "찾을 수 없" in missing["content"][0]["text"]

    invalid = bridge_tools.call_tool(
        "shorts_create_project", {"title": "x", "scenes": [{"heading": "나레이션 없음"}]}, backend=local_backend
    )
    assert invalid["isError"] is True


STUB_PIPELINE = {
    "src/__init__.py": "",
    "src/models.py": (
        "class StoryScript:\n"
        "    languages = ['ko', 'en']\n"
        "    scenes = []\n"
        "    @classmethod\n"
        "    def from_json(cls, path):\n"
        "        return cls()\n"
        "    def validate(self):\n"
        "        return []\n"
        "\n\n"
        "class SubtitleLayout:\n"
        "    @classmethod\n"
        "    def coerce(cls, raw):\n"
        "        return cls()\n"
        "\n\n"
        "def render_layout_from_meta(meta):\n"
        "    return None\n"
    ),
    "src/profile.py": "def load_profile(name):\n    return object()\n",
    "src/pipeline.py": (
        "from dataclasses import dataclass, field\n"
        "from pathlib import Path\n"
        "\n"
        "\n"
        "@dataclass\n"
        "class BuildOptions:\n"
        "    work_dir: Path | None = None\n"
        "    out_dir: Path | None = None\n"
        "    make_clips: bool = True\n"
        "    keep_work: bool = True\n"
        "    dry_run: bool = False\n"
        "    bgm: Path | None = None\n"
        "    log: object = print\n"
        "    voice_overrides: dict = field(default_factory=dict)\n"
        "    layout: object = None\n"
        "    scene_ids: list = field(default_factory=list)\n"
        "    text_overrides: dict = field(default_factory=dict)\n"
        "\n"
        "\n"
        "class _Result:\n"
        "    def __init__(self, lang, out_dir):\n"
        "        self.output_path = Path(out_dir) / f'output_{lang}.mp4'\n"
        "        self.duration_s = 12.5\n"
        "        self.subtitle_path = None\n"
        "        self.scenes = []\n"
        "        self.warnings = []\n"
        "\n"
        "\n"
        "def build_language(script, profile, lang, *, tts=None, renderer=None, options=None):\n"
        "    options.log(f'[{lang}] 스텁 빌드')\n"
        "    result = _Result(lang, options.out_dir)\n"
        "    result.work_dir = options.work_dir\n"
        "    return result\n"
    ),
}



def test_render_pipeline_branch_with_stub(tmp_path: Path) -> None:
    """src.pipeline 이 있는 저장소에서는 렌더가 succeeded 로 끝나고 outputs 가 채워진다.

    실제 파이프라인은 ffmpeg/TTS 가 필요해 CI 에서 돌릴 수 없으므로, 이 테스트는
    ``src/server``·``src/mcp_bridge`` 를 임시 폴더로 복사하고 계약만 지키는 스텁
    ``src/pipeline.py`` 를 옆에 두어 어댑터 경로만 검증한다(저장소 상태와 무관하게 동작).
    """
    stub = tmp_path / "stub"
    for package in ("server", "mcp_bridge"):
        shutil.copytree(
            ROOT / "src" / package,
            stub / "src" / package,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    for relative, content in STUB_PIPELINE.items():
        path = stub / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    script = textwrap.dedent(
        """
        import json, time
        from src.server.jobs import RenderRunner, pipeline_available
        from src.server.store import ProjectStore

        store = ProjectStore()
        project = store.create_project({"title": "스텁 프로젝트", "scenes": [{"narration": "한 장면"}]})
        runner = RenderRunner(store)
        job = runner.submit(project["id"], {"langs": ["ko", "en"]})
        current = job
        for _ in range(300):
            current = runner.registry.get(job["job_id"])
            if current["status"] in ("succeeded", "failed", "unavailable"):
                break
            time.sleep(0.02)
        print(json.dumps({"pipeline": pipeline_available(), "job": current}, ensure_ascii=False))
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": str(stub),
        "SHORTS_PROJECTS_DIR": str(tmp_path / "projects"),
    }
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=str(stub),
        env=env,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    assert payload["pipeline"] is True
    job = payload["job"]
    assert job["status"] == "succeeded", job
    assert job["mode"] == "pipeline"
    assert job["progress"] == 100
    assert [item["lang"] for item in job["outputs"]] == ["ko", "en"]
    assert job["outputs"][0]["output_path"].endswith("output_ko.mp4")


def test_mcp_stdio_server(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "SHORTS_PROJECTS_DIR": str(tmp_path / "projects"),
        "SHORTS_RENDER_MODE": "mock",
        "PYTHONPATH": str(ROOT),
    }
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "shorts_create_project",
                "arguments": {
                    "title": "stdio 테스트",
                    "scenes": [{"narration": "안녕"}],
                },
            },
        },
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
    ]
    stdin = "\n".join(json.dumps(item, ensure_ascii=False) for item in requests) + "\n"
    completed = subprocess.run(
        [sys.executable, "-m", "src.mcp_bridge"],
        input=stdin,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=env,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    lines = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
    assert [item["id"] for item in lines] == [1, 2, 3, 4]  # 알림에는 응답하지 않는다

    assert lines[0]["result"]["serverInfo"]["name"] == "shorts-pipeline-bridge"
    assert len(lines[1]["result"]["tools"]) == 7
    created = lines[2]["result"]
    assert created["isError"] is False
    payload = created["structuredContent"]
    assert payload["project"]["scene_count"] == 1
    assert (tmp_path / "projects" / payload["project"]["id"] / "story.json").is_file()
    assert lines[3]["result"]["isError"] is True


# ---------------------------------------------------------------------------
# requirements-server.txt 만 설치한 배포에서도 프로필 API 가 살아 있는가 (P1-5)
# ---------------------------------------------------------------------------
def test_server_requirements_include_pyyaml() -> None:
    """``/api/profiles``·``/api/tts-sync`` 는 ``src/profile.py``(import yaml) 를 쓴다.

    서버 요구사항에 PyYAML 이 빠지면 서버만 설치한 배포에서 그 두 엔드포인트가 503 이 된다.
    """
    profile_source = (ROOT / "src" / "profile.py").read_text(encoding="utf-8")
    assert "import yaml" in profile_source  # 이유: 이 import 가 요구사항의 근거다

    text = (ROOT / "requirements-server.txt").read_text(encoding="utf-8")
    packages = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = line.split("==")[0].split(">=")[0].split("<")[0].split(";")[0].strip().lower()
        if name:
            packages.add(name)
    assert "pyyaml" in packages
    # 렌더 전용(Pillow)은 주석으로만 남겨 서버 배포를 가볍게 둔다.
    assert "pillow" not in packages
    assert "#   pillow" in text
