"""편(Episode) 상태 · 사용 소재 중복 필터 · 문장 TTS 동기화 · 후킹 칩 API 테스트.

    python -m pytest tests/test_episode_api.py -q

전부 오프라인이다(TTS inner 는 ``silent``). 기존 ``tests/test_server_smoke.py`` 위에
Phase 1 의 새 계약(편 상태·타임코드·후킹 칩·프로필 선택)을 덧붙인다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from src.server.app import create_app  # noqa: E402
from src.server.store import ProjectStore  # noqa: E402

SCENES = [
    {"narration": "밤이 내려왔습니다. 공원이 조용합니다.", "heading": "밤"},
    {"narration": "다음에 또 오겠습니다.", "duration_hint_s": 6},
]


@pytest.fixture()
def store(tmp_path: Path) -> ProjectStore:
    return ProjectStore(tmp_path / "projects")


@pytest.fixture()
def client(store: ProjectStore, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SHORTS_RENDER_MODE", "mock")
    with TestClient(create_app(store=store)) as test_client:
        yield test_client


def _create(client: TestClient, **overrides) -> dict:
    payload = {"id": "promo-demo", "title": {"ko": "보라매 야경", "en": "Park at night"}, "scenes": SCENES}
    payload.update(overrides)
    response = client.post("/api/projects", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 편 상태
# ---------------------------------------------------------------------------
def test_new_project_gets_default_episode_meta(client: TestClient) -> None:
    project = _create(client)
    assert project["status"] == "in_progress"
    assert project["step"] == 1
    assert project["blocked_reason"] is None
    assert project["profile"] == "myth_papercraft"
    assert project["status_label"] == "진행 중"
    assert project["step_label"] == "주제·링크"
    assert project["is_blocked"] is False
    assert project["episode"] == {
        "status": "in_progress",
        "step": 1,
        "blocked_reason": None,
        "profile": "myth_papercraft",
    }
    assert project["used_assets_path"] == "promo-demo/used_assets.json"


def test_episode_patch_keeps_scenes_and_other_fields(client: TestClient, store: ProjectStore) -> None:
    _create(client)
    story_before = json.loads(store.story_path("promo-demo").read_text(encoding="utf-8"))

    response = client.put(
        "/api/projects/promo-demo/episode",
        json={"status": "blocked", "step": 3, "blocked_reason": "AI 한도 소진 · 17:00 재개"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["episode"] == {
        "status": "blocked",
        "step": 3,
        "blocked_reason": "AI 한도 소진 · 17:00 재개",
        "profile": "myth_papercraft",
    }
    assert body["project"]["is_blocked"] is True
    assert body["project"]["step_label"] == "대본·음성"

    story_after = json.loads(store.story_path("promo-demo").read_text(encoding="utf-8"))
    assert story_after["scenes"] == story_before["scenes"]  # 대본은 그대로
    assert story_after["meta"]["control_room"]["episode"]["step"] == 3

    # 프로필만 바꾸면 나머지 편 상태는 유지된다
    moved = client.put("/api/projects/promo-demo/episode", json={"profile": "product_promo"}).json()
    assert moved["episode"]["profile"] == "product_promo"
    assert moved["episode"]["status"] == "blocked" and moved["episode"]["step"] == 3

    done = client.put("/api/projects/promo-demo/episode", json={"status": "done"}).json()
    assert done["episode"]["status"] == "done"


def test_episode_accepts_fields_through_normal_put(client: TestClient) -> None:
    _create(client)
    response = client.put(
        "/api/projects/promo-demo",
        json={"status": "trash", "step": 6, "profile": "product_promo", "title": "보라매 야경 2"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "trash" and body["step"] == 6 and body["profile"] == "product_promo"
    assert body["title"]["ko"] == "보라매 야경 2"


def test_episode_validation_errors(client: TestClient) -> None:
    _create(client)
    bad_status = client.put("/api/projects/promo-demo/episode", json={"status": "waiting"})
    assert bad_status.status_code == 400 and "status" in bad_status.text

    bad_step = client.put("/api/projects/promo-demo/episode", json={"step": 9})
    assert bad_step.status_code == 400 and "step" in bad_step.text

    unknown = client.put("/api/projects/promo-demo/episode", json={"mood": "night"})
    assert unknown.status_code == 400 and "없는 필드" in unknown.text

    missing_profile = client.put("/api/projects/promo-demo/episode", json={"profile": "no_such_profile"})
    assert missing_profile.status_code == 400 and "프로필" in missing_profile.text

    assert client.put("/api/projects/nope/episode", json={"status": "done"}).status_code == 404


def test_project_list_filters_by_status_and_profile(client: TestClient) -> None:
    _create(client, id="one")
    _create(client, id="two", profile="product_promo", status="blocked", blocked_reason="로그인 필요")
    _create(client, id="three", status="done")

    assert {item["id"] for item in client.get("/api/projects").json()["projects"]} == {"one", "two", "three"}
    blocked = client.get("/api/projects", params={"status": "blocked"}).json()
    assert blocked["count"] == 1 and blocked["projects"][0]["blocked_reason"] == "로그인 필요"
    promo = client.get("/api/projects", params={"profile": "product_promo"}).json()
    assert [item["id"] for item in promo["projects"]] == ["two"]
    either = client.get("/api/projects", params={"status": "done,blocked"}).json()
    assert sorted(item["id"] for item in either["projects"]) == ["three", "two"]


def test_legacy_story_without_episode_block_is_read_with_defaults(client: TestClient, store: ProjectStore) -> None:
    _create(client)
    path = store.story_path("promo-demo")
    story = json.loads(path.read_text(encoding="utf-8"))
    story["meta"]["control_room"].pop("episode", None)  # 예전(PR #5 시점) 파일
    path.write_text(json.dumps(story, ensure_ascii=False), encoding="utf-8")

    project = client.get("/api/projects/promo-demo").json()
    assert project["status"] == "in_progress" and project["profile"] == "myth_papercraft"
    updated = client.put("/api/projects/promo-demo/episode", json={"step": 2})
    assert updated.status_code == 200
    assert updated.json()["episode"]["step"] == 2


# ---------------------------------------------------------------------------
# 사용 소재(중복 필터)
# ---------------------------------------------------------------------------
def test_used_assets_register_list_and_dedupe(client: TestClient, store: ProjectStore) -> None:
    _create(client)
    empty = client.get("/api/projects/promo-demo/assets/used").json()
    assert empty["count"] == 0 and empty["assets"] == []

    response = client.post(
        "/api/projects/promo-demo/assets/used",
        json={
            "assets": [
                "https://Example.com/clip-1.mp4#t=3",
                {"asset_hash": "sha256:ABCDEF", "label": "컷 2", "scene_id": "scene_01"},
                {"path": "assets\\cut3.png"},
            ],
            "source": "media_basket",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["count"] == 3
    assert body["added"] == [
        "url:https://example.com/clip-1.mp4",
        "sha256:abcdef",
        "path:assets/cut3.png",
    ]
    assert all(item["used_at"] for item in body["assets"])
    assert body["assets"][2]["source"] == "media_basket"
    assert body["assets"][1]["scene_id"] == "scene_01"

    again = client.post("/api/projects/promo-demo/assets/used", json={"assets": ["https://example.com/clip-1.mp4/"]}).json()
    assert again["added"] == [] and again["skipped"] == ["url:https://example.com/clip-1.mp4"]
    assert again["count"] == 3

    saved = json.loads(store.used_assets_path("promo-demo").read_text(encoding="utf-8"))
    assert saved["version"] == 1 and saved["count"] == 3

    listed = client.get("/api/projects/promo-demo/assets/used").json()
    assert listed["count"] == 3 and listed["updated_at"] == body["updated_at"]


def test_asset_filter_splits_fresh_and_used(client: TestClient) -> None:
    _create(client)
    client.post("/api/projects/promo-demo/assets/used", json={"assets": ["https://a.com/1.jpg"]})

    result = client.post(
        "/api/projects/promo-demo/assets/filter",
        json={"assets": ["https://a.com/1.jpg", "https://a.com/2.jpg", {"asset_hash": "sha256:aa"}]},
    ).json()
    assert result["counts"] == {"candidates": 3, "fresh": 2, "used": 1}
    assert [item["key"] for item in result["fresh"]] == ["url:https://a.com/2.jpg", "sha256:aa"]
    assert result["used"][0]["key"] == "url:https://a.com/1.jpg"
    assert result["used"][0]["used_at"]

    # 필터는 기록을 바꾸지 않는다
    assert client.get("/api/projects/promo-demo/assets/used").json()["count"] == 1


def test_used_assets_validation_and_404(client: TestClient) -> None:
    _create(client)
    assert client.post("/api/projects/promo-demo/assets/used", json={"assets": []}).status_code == 400
    assert client.post("/api/projects/promo-demo/assets/used", json={"assets": [{"label": "식별자 없음"}]}).status_code == 400
    assert client.post("/api/projects/nope/assets/used", json={"assets": ["https://a.com/1.jpg"]}).status_code == 404
    assert client.post("/api/projects/nope/assets/filter", json={"assets": ["https://a.com/1.jpg"]}).status_code == 404


# ---------------------------------------------------------------------------
# 문장 TTS 동기화
# ---------------------------------------------------------------------------
def test_tts_sync_returns_timecodes_and_reuses_cache(client: TestClient, store: ProjectStore) -> None:
    _create(client)
    response = client.post("/api/projects/promo-demo/tts-sync", json={"inner": "silent"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project_id"] == "promo-demo"
    assert body["lang"] == "ko" and body["profile"] == "myth_papercraft"
    assert body["provider"] == "cached_sentence" and body["inner_provider"] == "silent"
    assert body["sentence_count"] == 3
    assert [item["text"] for item in body["sentences"]] == [
        "밤이 내려왔습니다.",
        "공원이 조용합니다.",
        "다음에 또 오겠습니다.",
    ]
    # 문장은 장면 시작 + 프로필 head 패딩에서 시작한다(렌더가 발화 전에 두는 여백).
    assert body["head_padding_s"] == pytest.approx(0.3)  # myth_papercraft
    assert body["tail_padding_s"] == pytest.approx(0.65)
    assert body["scenes"][0]["head_padding_s"] == pytest.approx(0.3)
    assert body["sentences"][0]["start_s"] == pytest.approx(body["head_padding_s"])
    assert body["sentences"][0]["end_s"] == body["sentences"][1]["start_s"]
    assert body["scene_count"] == 2 and body["episode_step"] == 3

    # 장면 길이는 head + 발화 + tail (힌트가 더 길면 힌트) — 렌더와 같은 식이다
    scene_one = body["scenes"][0]
    assert scene_one["render_duration_s"] == pytest.approx(
        round(scene_one["duration_s"] + 0.3 + 0.65, 3), abs=0.002
    )
    assert scene_one["end_s"] == pytest.approx(scene_one["start_s"] + scene_one["render_duration_s"])

    # 둘째 장면의 duration_hint_s(6초)가 장면 길이/전체 길이에 반영된다
    scene_two = body["scenes"][1]
    assert scene_two["hint_duration_s"] == 6 and scene_two["effective_duration_s"] == 6
    assert scene_two["render_duration_s"] == 6
    assert body["total_duration_s"] == pytest.approx(scene_two["end_s"] - body["scenes"][0]["start_s"])

    second = client.post("/api/projects/promo-demo/tts-sync", json={"inner": "silent"}).json()
    assert second["cached_sentences"] == 3 and second["synthesized_sentences"] == 0
    assert second["total_duration_s"] == body["total_duration_s"]

    # 산출물은 프로젝트 폴더 안에 남는다(재생/미리보기용)
    audio = Path(body["sentences"][0]["audio_path"])
    assert audio.is_file() and "promo-demo" in str(store.project_dir("promo-demo"))
    assert (store.project_dir("promo-demo") / "tts_cache" / "index.json").is_file()


def test_tts_sync_partial_regeneration_after_edit(client: TestClient) -> None:
    _create(client)
    client.post("/api/projects/promo-demo/tts-sync", json={"inner": "silent"})
    client.put("/api/projects/promo-demo/scenes/scene_02", json={"narration": "새로 쓴 마지막 문장입니다."})

    body = client.post("/api/projects/promo-demo/tts-sync", json={"inner": "silent"}).json()
    assert body["cached_sentences"] == 2 and body["synthesized_sentences"] == 1
    assert body["sentences"][-1]["text"] == "새로 쓴 마지막 문장입니다."
    assert body["sentences"][-1]["cached"] is False


def test_tts_sync_respects_overrides(client: TestClient) -> None:
    _create(client)
    response = client.post(
        "/api/projects/promo-demo/tts-sync",
        json={
            "inner": "silent",
            "lang": "en",
            "scene_durations": {"scene_01": 1.0},
            "sentences": {"scene_02": ["직접 나눈 첫 문장.", "직접 나눈 둘째 문장."]},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["lang"] == "en"
    assert [item["text"] for item in body["scenes"][1]["sentences"]] == ["직접 나눈 첫 문장.", "직접 나눈 둘째 문장."]
    # 앞 장면의 렌더 길이(패딩 포함)만큼 뒤로 밀린다
    assert body["scenes"][0]["render_duration_s"] == pytest.approx(
        max(1.0, body["scenes"][0]["duration_s"] + body["head_padding_s"] + body["tail_padding_s"]), abs=0.002
    )
    assert body["scenes"][1]["start_s"] == pytest.approx(body["scenes"][0]["end_s"])


def test_tts_sync_warns_about_unknown_scene_ids(client: TestClient) -> None:
    _create(client)
    body = client.post(
        "/api/projects/promo-demo/tts-sync",
        json={"inner": "silent", "scene_durations": {"scene_99": 4}, "sentences": {"scene_99": ["무시"]}},
    ).json()
    assert any("scene_99" in warning for warning in body["warnings"])


def test_tts_sync_errors(client: TestClient) -> None:
    _create(client)
    assert client.post("/api/projects/nope/tts-sync", json={"inner": "silent"}).status_code == 404

    bad_engine = client.post("/api/projects/promo-demo/tts-sync", json={"inner": "no_such_engine"})
    assert bad_engine.status_code == 502
    assert bad_engine.json()["engine"] == "no_such_engine"

    bad_engine_profile = client.post("/api/projects/promo-demo/tts-sync", json={"inner": "silent", "profile": "no_brand"})
    assert bad_engine_profile.status_code == 400

    bad_speed = client.post("/api/projects/promo-demo/tts-sync", json={"inner": "silent", "speed": 3.5})
    assert bad_speed.status_code == 400 and "speed" in bad_speed.text


def _wait_tts_job(client: TestClient, job_id: str, timeout_s: float = 10.0) -> dict:
    """tts-sync 잡이 끝날 때까지 폴링한다(silent inner 는 보통 1초 안)."""
    import time

    deadline = time.time() + timeout_s
    job: dict = {}
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed", "cancelled", "unavailable"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"tts-sync 잡이 {timeout_s}초 안에 끝나지 않았습니다: {job}")


def test_tts_sync_job_returns_timecodes_and_leaves_story(client: TestClient, store: ProjectStore) -> None:
    """P2-5: 긴 대본은 잡으로 돌리고, 결과는 GET /api/jobs/{id} 로 받는다."""
    _create(client)
    before = json.loads(store.story_path("promo-demo").read_text(encoding="utf-8"))

    accepted = client.post("/api/projects/promo-demo/tts-sync/jobs", json={"inner": "silent"})
    assert accepted.status_code == 202, accepted.text
    body = accepted.json()
    assert body["kind"] == "tts_sync" and body["status"] == "queued"
    assert body["poll_url"] == f"/api/jobs/{body['job_id']}"

    job = _wait_tts_job(client, body["job_id"])
    assert job["status"] == "succeeded", job
    assert job["kind"] == "tts_sync"
    assert job["progress"] == 100
    result = job["result"]
    assert len(result["scenes"]) == 2
    assert result["total_duration_s"] > 0
    assert result["inner_provider"] == "silent"
    assert "타임코드" in job["message"]

    # 대본은 그대로다(타임코드는 잡 결과로만).
    after = json.loads(store.story_path("promo-demo").read_text(encoding="utf-8"))
    assert after["scenes"] == before["scenes"]

    # 잡 목록은 kind 로 갈린다(스튜디오 렌더 목록에 tts 잡이 섞이지 않는다).
    tts_jobs = client.get("/api/jobs", params={"project_id": "promo-demo", "kind": "tts_sync"}).json()["jobs"]
    assert [item["job_id"] for item in tts_jobs] == [body["job_id"]]
    assert client.get("/api/jobs", params={"project_id": "promo-demo", "kind": "render"}).json()["count"] == 0
    # 동기 경로도 그대로 동작한다.
    assert client.post("/api/projects/promo-demo/tts-sync", json={"inner": "silent"}).status_code == 200


def test_tts_sync_job_reports_failures_as_job_status(client: TestClient) -> None:
    _create(client)
    assert client.post("/api/projects/nope/tts-sync/jobs", json={}).status_code == 404

    accepted = client.post("/api/projects/promo-demo/tts-sync/jobs", json={"inner": "no_such_engine"})
    assert accepted.status_code == 202
    failed = _wait_tts_job(client, accepted.json()["job_id"])
    assert failed["status"] == "failed"
    assert "no_such_engine" in (failed["error"] or "")
    assert "엔진" in (failed["message"] or "")

    bad_profile = client.post("/api/projects/promo-demo/tts-sync/jobs", json={"inner": "silent", "profile": "no_brand"})
    denied = _wait_tts_job(client, bad_profile.json()["job_id"])
    assert denied["status"] == "failed"
    assert "프로필" in (denied["error"] or "")


def test_tts_sync_uses_episode_profile_speed(client: TestClient) -> None:
    _create(client, profile="product_promo")
    body = client.post("/api/projects/promo-demo/tts-sync", json={"inner": "silent"}).json()
    assert body["profile"] == "product_promo"
    assert body["speed"] == pytest.approx(1.15)  # product_promo 의 tts_default_speed


# ---------------------------------------------------------------------------
# 후킹 첫 문장 칩
# ---------------------------------------------------------------------------
def test_hook_chips_use_project_topic_and_profile_tone(client: TestClient) -> None:
    _create(client, profile="product_promo")
    response = client.post("/api/projects/promo-demo/hook-chips", json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["topic"] == "보라매 야경"
    assert body["tone"] == "hooking_promo"  # 프로필 planner_tone
    assert body["known_tone"] is True and body["source"] == "rule"
    assert len(body["chips"]) == 3
    assert body["profile"] == "product_promo"
    assert all("보라매 야경" in chip["text"] for chip in body["chips"])


def test_hook_chips_accept_agent_injected_candidates(client: TestClient) -> None:
    _create(client)
    response = client.post(
        "/api/projects/promo-demo/hook-chips",
        json={"tone": "epic_story", "candidates": ["에이전트가 쓴 첫 문장 하나.", "둘째 후보"]},
    )
    body = response.json()
    assert body["source"] == "injected"
    assert [chip["source"] for chip in body["chips"]] == ["injected", "injected", "rule"]
    assert body["chips"][0]["text"] == "에이전트가 쓴 첫 문장 하나."
    assert any("규칙 템플릿" in warning for warning in body["warnings"])


def test_hook_chips_topic_override_and_errors(client: TestClient) -> None:
    _create(client)
    body = client.post("/api/projects/promo-demo/hook-chips", json={"topic": "무선 이어폰", "count": 1}).json()
    assert len(body["chips"]) == 1 and "무선 이어폰" in body["chips"][0]["text"]
    assert client.post("/api/projects/nope/hook-chips", json={}).status_code == 404


# ---------------------------------------------------------------------------
# 프로필 목록
# ---------------------------------------------------------------------------
def test_profiles_endpoint_lists_channel_concepts(client: TestClient) -> None:
    response = client.get("/api/profiles")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["default"] == "myth_papercraft"
    ids = [item["id"] for item in body["profiles"]]
    assert {"default", "myth_papercraft", "product_promo"} <= set(ids)
    promo = next(item for item in body["profiles"] if item["id"] == "product_promo")
    assert promo["sourcing_mode"] == "media_basket"
    assert promo["visual_renderer"] == "clip_kenburns"
    assert promo["planner_tone"] == "hooking_promo"
    assert promo["tts_default_speed"] == pytest.approx(1.15)
    layout = promo["layout"]
    assert layout["top_title_lines"] == 2
    assert layout["subtitle_y"] == pytest.approx(0.46)
    assert layout["blur_original_subtitles"] is True
    # 블러 영역은 프로필이 지정한다(화면 비율 0~1). 없으면 기본 영역이 쓰인다.
    assert layout["blur_box"]["y"] == pytest.approx(0.74)
    assert layout["blur_box"]["mode"] == "blur"
    assert "hooking_promo" in body["planner_tones"]
    assert all("error" not in item for item in body["profiles"])


# ---------------------------------------------------------------------------
# 렌더 기본 프로필 — 요청에 profile 이 없으면 프로젝트 편 프로필을 따른다 (P0-3)
# ---------------------------------------------------------------------------
def test_render_without_profile_follows_project_profile(client: TestClient) -> None:
    _create(client, episode={"profile": "product_promo"})

    response = client.post("/api/projects/promo-demo/render", json={"langs": ["ko"], "dry_run": True})
    assert response.status_code == 202, response.text
    job = client.get(f"/api/jobs/{response.json()['job_id']}").json()
    assert job["request"]["profile"] == "product_promo"
    assert job["request"]["profile_source"] == "episode"


def test_render_profile_in_request_wins_over_project_profile(client: TestClient) -> None:
    _create(client, episode={"profile": "product_promo"})

    response = client.post(
        "/api/projects/promo-demo/render",
        json={"profile": "default", "dry_run": True},
    )
    assert response.status_code == 202, response.text
    job = client.get(f"/api/jobs/{response.json()['job_id']}").json()
    assert job["request"]["profile"] == "default"
    assert job["request"]["profile_source"] == "request"


def test_render_without_any_profile_falls_back_to_default(client: TestClient, store: ProjectStore) -> None:
    _create(client)
    path = store.story_path("promo-demo")
    story = json.loads(path.read_text(encoding="utf-8"))
    story["meta"]["control_room"].pop("episode", None)  # 편 프로필이 저장된 적 없는 대본
    path.write_text(json.dumps(story, ensure_ascii=False), encoding="utf-8")

    response = client.post("/api/projects/promo-demo/render", json={"dry_run": True})
    assert response.status_code == 202, response.text
    job = client.get(f"/api/jobs/{response.json()['job_id']}").json()
    assert job["request"]["profile"] == "default"
    assert job["request"]["profile_source"] == "fallback"


def test_render_options_resolve_profile_directly() -> None:
    """API 를 거치지 않는 경로(MCP 로컬 백엔드·테스트)도 같은 규칙을 따른다."""
    from src.server.jobs import RenderOptions

    story = {"meta": {"control_room": {"episode": {"profile": "myth_papercraft"}}}}
    options = RenderOptions.from_payload({"dry_run": True})
    assert options.profile is None  # 생략 = 아직 모름
    assert options.resolve_profile(story) == "myth_papercraft"
    assert options.profile_source == "episode"
    # 이미 정해진 값은 두 번 불러도 그대로다(프로필을 다시 덮어쓰지 않는다).
    assert options.resolve_profile(None) == "myth_papercraft"
    assert RenderOptions.from_payload(None).resolve_profile({"meta": {}}) == "default"


def test_pipeline_render_uses_project_profile(client: TestClient) -> None:
    """실제 파이프라인 경로(_render_with_pipeline)도 편 프로필을 따른다(dry_run·오프라인)."""
    import time

    _create(client, episode={"profile": "product_promo"})
    response = client.post(
        "/api/projects/promo-demo/render",
        json={"mode": "pipeline", "langs": ["ko"], "dry_run": True},
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    job = {}
    for _ in range(60):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in {"succeeded", "failed", "unavailable"}:
            break
        time.sleep(0.1)
    assert job["status"] == "succeeded", job
    assert job["request"]["profile"] == "product_promo"
    assert job["outputs"][0]["lang"] == "ko"
    assert job["outputs"][0]["dry_run"] is True


def test_pipeline_render_loads_the_resolved_profile(client: TestClient, store: ProjectStore) -> None:
    """해석된 프로필 이름이 실제 load_profile 까지 전달되는지(없는 프로필이면 그 이름으로 실패)."""
    import time

    _create(client)
    path = store.story_path("promo-demo")
    story = json.loads(path.read_text(encoding="utf-8"))
    story["meta"]["control_room"]["episode"]["profile"] = "no-such-profile"
    path.write_text(json.dumps(story, ensure_ascii=False), encoding="utf-8")

    response = client.post(
        "/api/projects/promo-demo/render",
        json={"mode": "pipeline", "langs": ["ko"], "dry_run": True},
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    job = {}
    for _ in range(60):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in {"succeeded", "failed", "unavailable"}:
            break
        time.sleep(0.1)
    assert job["status"] == "failed", job
    assert "no-such-profile" in (job["error"] or "")


# ---------------------------------------------------------------------------
# tts-sync 타임라인이 실제 렌더 길이와 같은가 (P0-5)
# ---------------------------------------------------------------------------
def test_tts_sync_total_duration_matches_render(client: TestClient) -> None:
    """같은 편에서 tts-sync 총 길이와 실제 렌더(dry_run) 총 길이가 같아야 한다.

    한 문장으로 된 장면만 쓰면 silent 의 문단/문장 길이가 같아져 **패딩 차이만** 남는다
    (감사 때는 2씬에서 0.75s 짧았다).
    """
    import time

    response = client.post(
        "/api/projects",
        json={
            "id": "padding-parity",
            "title": "패딩 일치",
            "scenes": [
                {"narration": "첫 장면"},
                {"narration": "둘째 장면이 조금 더 길다", "duration_hint_s": 6},
            ],
        },
    )
    assert response.status_code == 201, response.text

    sync = client.post("/api/projects/padding-parity/tts-sync", json={"inner": "silent"})
    assert sync.status_code == 200, sync.text
    timeline = sync.json()

    render = client.post(
        "/api/projects/padding-parity/render",
        json={"mode": "pipeline", "langs": ["ko"], "dry_run": True},
    )
    assert render.status_code == 202, render.text
    job = {}
    for _ in range(80):
        job = client.get(f"/api/jobs/{render.json()['job_id']}").json()
        if job["status"] in {"succeeded", "failed", "unavailable"}:
            break
        time.sleep(0.1)
    assert job["status"] == "succeeded", job

    rendered = job["outputs"][0]["duration_s"]
    assert timeline["total_duration_s"] == pytest.approx(rendered, abs=0.005)
    # 두 번째 장면은 힌트(6초)가 이긴다 — 두 경로 모두.
    assert timeline["scenes"][1]["render_duration_s"] == pytest.approx(6.0)
    # 컷 총 길이(④)도 같은 값이다.
    assert timeline["scenes"][-1]["end_s"] == pytest.approx(timeline["total_duration_s"])


# ---------------------------------------------------------------------------
# ③ 대본 문장 편집 저장 · 렌더 반영 (P0-1)
# ---------------------------------------------------------------------------
#: 실제 렌더를 CI 에서 몇 초에 끝내기 위한 축소 프로필(무음 TTS, 360x640, ultrafast).
TINY_RENDER_PROFILE = """extends: default
name: tiny_test
video:
  width: 360
  height: 640
  fps: 12
  crf: 32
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


def test_scene_narration_save_roundtrip(client: TestClient) -> None:
    """UI 가 쓰는 씬 하나 저장 경로 — 다른 씬·다른 언어를 건드리지 않는다."""
    _create(client)
    before = client.get("/api/projects/promo-demo").json()
    scene_one = next(item for item in before["scenes"] if item["id"] == "scene_01")
    assert scene_one["heading"]["ko"] == "밤"  # 다른 필드가 남아 있는지 비교용

    response = client.put(
        "/api/projects/promo-demo/scenes/scene_01",
        json={"narration": {"ko": "고친 첫 문장. 고친 둘째 문장."}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["scene"]["narration"]["ko"] == "고친 첫 문장. 고친 둘째 문장."

    # 새로고침(= 다시 GET)해도 편집이 남는다
    detail = client.get("/api/projects/promo-demo").json()
    scenes = {item["id"]: item for item in detail["scenes"]}
    assert scenes["scene_01"]["narration"]["ko"] == "고친 첫 문장. 고친 둘째 문장."
    assert scenes["scene_01"]["heading"]["ko"] == "밤"
    assert scenes["scene_02"]["narration"]["ko"] == "다음에 또 오겠습니다."

    # 저장한 대본이 곧 tts-sync 의 입력이다(문장을 다시 보내지 않아도).
    synced = client.post("/api/projects/promo-demo/tts-sync", json={"inner": "silent"}).json()
    assert [item["text"] for item in synced["scenes"][0]["sentences"]] == ["고친 첫 문장.", "고친 둘째 문장."]


def test_render_uses_edited_sentences_end_to_end(client: TestClient, tmp_path: Path) -> None:
    """렌더가 편집한 문장으로 자막·나레이션을 만든다(감사 증상: 영상은 옛 문장)."""
    import time

    profile_path = tmp_path / "tiny_render.yaml"
    profile_path.write_text(TINY_RENDER_PROFILE, encoding="utf-8")
    _create(client)

    response = client.post(
        "/api/projects/promo-demo/render",
        json={
            "mode": "pipeline",
            "profile": str(profile_path),
            "langs": ["ko"],
            "sentences": {
                "scene_01": ["사람이 고친 첫 문장.", "사람이 고친 둘째 문장."],
                "scene_99": ["없는 씬 문장"],
            },
            "sentences_lang": "ko",
        },
    )
    assert response.status_code == 202, response.text
    job = {}
    for _ in range(300):
        job = client.get(f"/api/jobs/{response.json()['job_id']}").json()
        if job["status"] in {"succeeded", "failed", "unavailable"}:
            break
        time.sleep(0.2)
    assert job["status"] == "succeeded", job.get("error") or job
    assert job["request"]["sentences"]["scene_01"] == ["사람이 고친 첫 문장.", "사람이 고친 둘째 문장."]
    assert job["request"]["sentences_lang"] == "ko"

    subtitle = Path(job["outputs"][0]["subtitle_path"]).read_text(encoding="utf-8")
    assert "사람이 고친 첫 문장." in subtitle
    assert "사람이 고친 둘째 문장." in subtitle
    assert "밤이 내려왔습니다" not in subtitle  # 옛 문장은 렌더에 들어가지 않는다
    # 없는 씬 id 는 조용히 버리지 않고 경고로 남긴다
    assert any("scene_99" in warning for warning in job["warnings"])


# ---------------------------------------------------------------------------
# ② 소재 파일 — 업로드·목록·미리보기·씬 asset 연결 (P0-2)
# ---------------------------------------------------------------------------
def test_asset_upload_list_and_serve(client: TestClient) -> None:
    _create(client)
    empty = client.get("/api/projects/promo-demo/assets").json()
    assert empty["count"] == 0 and empty["assets"] == []

    response = client.post(
        "/api/projects/promo-demo/assets/product%20clip.mp4",
        content=b"\x00\x00\x00\x18ftypmp42",
        headers={"Content-Type": "video/mp4"},
    )
    assert response.status_code == 201, response.text
    entry = response.json()["asset"]
    assert entry["name"] == "product-clip.mp4"  # 경로 문자·공백은 정리된다
    assert entry["kind"] == "video"
    assert entry["path"] == "assets/product-clip.mp4"
    assert Path(entry["asset_path"]).is_file()

    listing = client.get("/api/projects/promo-demo/assets").json()
    assert listing["count"] == 1 and listing["assets"][0]["name"] == "product-clip.mp4"

    # 미리보기: 목록의 url 그대로 파일 내용을 받는다
    served = client.get(entry["url"])
    assert served.status_code == 200 and served.content == b"\x00\x00\x00\x18ftypmp42"

    # 같은 이름을 다시 올리면 덮어쓰지 않고 -2 를 붙인다
    again = client.post("/api/projects/promo-demo/assets/product%20clip.mp4", content=b"second")
    assert again.status_code == 201 and again.json()["asset"]["name"] == "product-clip-2.mp4"


def test_asset_upload_rejects_bad_input(client: TestClient) -> None:
    _create(client)
    assert client.post("/api/projects/promo-demo/assets/run.exe", content=b"zz").status_code == 400
    assert client.post("/api/projects/promo-demo/assets/empty.mp4", content=b"").status_code == 400
    assert client.post("/api/projects/nope/assets/x.mp4", content=b"zz").status_code == 404
    # assets/ 밖으로 나가는 경로는 거부한다
    traversal = client.get("/api/projects/promo-demo/assets/file", params={"path": "../../story.json"})
    assert traversal.status_code == 400


def test_scene_asset_is_saved_for_the_renderer(client: TestClient, store: ProjectStore, tmp_path: Path) -> None:
    """②에서 고른 소재가 scenes[].asset 에 저장되고, 렌더러(clip_kenburns)가 그 파일을 찾는다."""
    from src.models import RenderRequest, StoryScript
    from src.profile import load_profile
    from src.providers.renderer.clip_kenburns_provider import ClipKenburnsRenderer

    _create(client)
    upload = client.post(
        "/api/projects/promo-demo/assets/shot.png",
        content=b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
        headers={"Content-Type": "image/png"},
    )
    assert upload.status_code == 201, upload.text
    entry = upload.json()["asset"]
    assert entry["kind"] == "image"

    response = client.put(
        "/api/projects/promo-demo/scenes/scene_01",
        json={"asset": {"ko": entry["asset_path"]}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["scene"]["asset"]["ko"] == entry["asset_path"]

    # 렌더가 읽는 계약(StoryScript)과 렌더러의 소재 탐색까지 이어진다.
    script = StoryScript.from_json(store.story_path("promo-demo"))
    scene = script.scene("scene_01")
    assert scene.asset_for("ko") == entry["asset_path"]
    request = RenderRequest.from_profile(
        scene, "ko", 3.0, tmp_path / "out", load_profile("product_promo")
    )
    renderer = ClipKenburnsRenderer({"fallback": "none"})
    assert renderer.source_for(request) == Path(entry["asset_path"])


# ---------------------------------------------------------------------------
# 실패 -> 편 "막힘" 연동 (P1-3)
# ---------------------------------------------------------------------------
def _make_render_fail(client: TestClient, store: ProjectStore) -> dict:
    """프로필을 없는 이름으로 바꿔 실제 파이프라인 렌더를 실패시킨다(dry_run, 오프라인)."""
    import time

    path = store.story_path("promo-demo")
    story = json.loads(path.read_text(encoding="utf-8"))
    story["meta"]["control_room"]["episode"]["profile"] = "no-such-profile"
    path.write_text(json.dumps(story, ensure_ascii=False), encoding="utf-8")

    response = client.post(
        "/api/projects/promo-demo/render",
        json={"mode": "pipeline", "langs": ["ko"], "dry_run": True},
    )
    assert response.status_code == 202, response.text
    job: dict = {}
    for _ in range(100):
        job = client.get(f"/api/jobs/{response.json()['job_id']}").json()
        if job["status"] in {"succeeded", "failed", "unavailable", "cancelled"}:
            break
        time.sleep(0.1)
    return job


def test_failed_render_blocks_the_episode(client: TestClient, store: ProjectStore) -> None:
    _create(client)

    job = _make_render_fail(client, store)
    assert job["status"] == "failed", job
    assert job["blocked"] is True
    assert job["blocked_reason"].startswith("[설정]")
    assert "no-such-profile" in job["blocked_reason"]
    assert "막힘" in job["message"]

    project = client.get("/api/projects/promo-demo").json()
    assert project["status"] == "blocked" and project["is_blocked"] is True
    assert project["blocked_reason"] == job["blocked_reason"]
    assert project["status_label"] == "막힘"

    # 홈의 "막힌 편" 배너가 쓰는 필터에 잡힌다
    blocked = client.get("/api/projects", params={"status": "blocked"}).json()
    assert [item["id"] for item in blocked["projects"]] == ["promo-demo"]

    # 대본·씬은 건드리지 않는다
    assert project["scene_count"] == 2


def test_auto_block_can_be_disabled(client: TestClient, store: ProjectStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHORTS_AUTO_BLOCK", "0")
    _create(client)

    job = _make_render_fail(client, store)
    assert job["status"] == "failed"
    assert job["blocked"] is False
    assert client.get("/api/projects/promo-demo").json()["status"] == "in_progress"


def test_failed_render_does_not_reopen_a_done_episode(client: TestClient, store: ProjectStore) -> None:
    _create(client)
    assert client.put("/api/projects/promo-demo/episode", json={"status": "done"}).status_code == 200

    job = _make_render_fail(client, store)
    assert job["status"] == "failed"
    assert job["blocked"] is False  # 사용자가 끝낸 편은 건드리지 않는다
    assert client.get("/api/projects/promo-demo").json()["status"] == "done"


# ---------------------------------------------------------------------------
# 대본 기획(P2-2) — POST /api/projects/{id}/plan
# ---------------------------------------------------------------------------
def test_plan_script_applies_rule_plan_to_story(client: TestClient, store: ProjectStore) -> None:
    _create(client)
    assert client.put("/api/projects/promo-demo/episode", json={"profile": "product_promo"}).status_code == 200
    store.save_render_layout("promo-demo", {"subtitle_y": 0.55})  # 대본 기획이 건드리면 안 되는 값

    response = client.post(
        "/api/projects/promo-demo/plan",
        json={"topic": "제우스의 마지막 예언", "palette": "greek_olympus", "scenes": 5, "seed": 7},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["planner"] == "rule" and body["applied"] is True
    assert body["topic"] == "제우스의 마지막 예언"
    assert body["scene_count"] == 5 and body["languages"] == ["ko", "en"]
    assert body["palette"] == "greek_olympus"
    assert body["plan"]["schema"] == "shorts-pipeline/plan@1"

    # 대본이 계획서 씬으로 교체되고, 제목·언어·계획 메타가 저장된다.
    project = client.get("/api/projects/promo-demo").json()
    assert project["scene_count"] == 5
    assert project["scene_ids"][0] == "scene_01"
    assert project["title"]["ko"] == "제우스의 마지막 예언"
    assert project["scenes"][0]["role"] == "hook"
    assert project["scenes"][0]["narration"]["ko"]
    assert all("duration_hint_s" in scene for scene in project["scenes"])
    assert project["meta"]["control_room"]["plan"]["palette"]["name"] == "greek_olympus"
    assert project["meta"]["control_room"]["plan"]["scene_count"] == 5

    # 편 상태·프로필은 그대로다.
    assert project["episode"] == {
        "status": "in_progress",
        "step": 1,
        "blocked_reason": None,
        "profile": "product_promo",
    }
    # 기존 control_room 키(렌더 배치·프로젝트 id)도 남는다(meta shallow merge 회귀).
    assert project["meta"]["control_room"]["render"]["subtitle_y"] == 0.55
    assert project["meta"]["control_room"]["project_id"] == "promo-demo"

    saved = json.loads(store.story_path("promo-demo").read_text(encoding="utf-8"))
    assert len(saved["scenes"]) == 5
    assert saved["meta"]["control_room"]["plan"]["planner"] == "rule"


def test_plan_script_preview_does_not_touch_story(client: TestClient) -> None:
    _create(client)
    before = client.get("/api/projects/promo-demo").json()

    body = client.post("/api/projects/promo-demo/plan", json={"apply": False, "scenes": 6}).json()
    assert body["applied"] is False
    assert body["scene_count"] == 6
    assert len(body["plan"]["scenes"]) == 6
    assert body["project"]["scene_count"] == before["scene_count"]

    after = client.get("/api/projects/promo-demo").json()
    assert after["scenes"] == before["scenes"]
    assert "plan" not in (after["meta"].get("control_room") or {})


def test_plan_script_uses_project_title_and_reports_warnings(client: TestClient) -> None:
    _create(client)  # title.ko = 보라매 야경
    body = client.post("/api/projects/promo-demo/plan", json={}).json()
    assert body["topic"] == "보라매 야경"
    assert body["project"]["title"]["ko"] == "보라매 야경"
    # 규칙 플래너는 영어 문장 한계를 경고로 남긴다(경고가 있으면 API 응답에도 담긴다).
    assert isinstance(body["warnings"], list)


def test_plan_script_validation_and_missing_project(client: TestClient) -> None:
    _create(client)
    assert client.post("/api/projects/promo-demo/plan", json={"planner": "no-such"}).status_code == 400
    assert client.post("/api/projects/promo-demo/plan", json={"scenes": 7}).status_code == 400
    assert client.post("/api/projects/promo-demo/plan", json={"duration_s": 3}).status_code == 400
    assert client.post("/api/projects/promo-demo/plan", json={"palette": "no-such-palette"}).status_code == 400
    assert client.post("/api/projects/does-not-exist/plan", json={}).status_code == 404
    # 키가 필요한 LLM 플래너는 설정이 없으면 503 + 안내(대본은 그대로).
    openai = client.post("/api/projects/promo-demo/plan", json={"planner": "openai"})
    assert openai.status_code == 503, openai.text
    assert "planner" in openai.json()["hint"]
    assert client.get("/api/projects/promo-demo").json()["scene_count"] == 2
