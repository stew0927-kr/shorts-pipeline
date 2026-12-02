"""관제실·Hermes 에이전트가 호출하는 쇼츠 도구 명세와 핸들러.

도구 7종
    shorts_create_project  대본(씬 목록)으로 새 프로젝트 만들기
    shorts_update_scene    씬 하나의 나레이션/비주얼/설정 수정
    shorts_render_video    렌더 잡 등록 (즉시 job_id 반환)
    shorts_get_status      잡 진행률 또는 프로젝트 최신 상태 조회
    shorts_plan_script     주제로 대본 기획(플래너) → 계획서 반환·대본 반영
    shorts_hook_chips      첫 문장 후킹 후보 3개(톤별 규칙 + 직접 주입)
    shorts_tts_sync        문장별 TTS 재합성 + 타임코드(부분 재생성)

연결 방식 두 가지
    * ``SHORTS_API_BASE_URL`` 이 있으면 FastAPI 서버에 HTTP 로 붙는다(관제실이 이미 서버를 띄운 경우).
    * 없으면 같은 저장소(``projects/``)를 직접 읽고 쓴다(서버 없이 CLI/MCP 로 쓰는 경우).

두 방식 모두 같은 ``src.server.store`` / ``src.server.jobs`` 를 쓰므로 결과 해석이 같다.
마지막 세 도구(대본 기획·후킹 칩·문장 TTS)는 파이프라인 모듈을 함수 안에서만 불러온다(서버 단독 배치 보호).
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Mapping

from src.server import __version__
from src.server.jobs import RenderRunner
from src.server.tts_jobs import TtsSyncRunner
from src.server.schema import StoryValidationError
from src.server.store import ProjectExists, ProjectNotFound, ProjectStore

API_BASE_URL_ENV = "SHORTS_API_BASE_URL"
RENDER_MODE_ENV = "SHORTS_RENDER_MODE"


class BridgeError(RuntimeError):
    """브릿지가 도구를 실행하지 못했을 때(에이전트에게 그대로 보여줄 메시지)."""


# ---------------------------------------------------------------------------
# 도구 명세 (MCP tools/list 형식)
# ---------------------------------------------------------------------------
TOOLS: list[dict[str, Any]] = [
    {
        "name": "shorts_create_project",
        "description": (
            "쇼츠/릴스 프로젝트를 만든다. 제목과 씬 목록(나레이션 필수)을 받아 "
            "projects/{id}/story.json 을 저장하고 프로젝트 정보를 돌려준다."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": ["string", "object"],
                    "description": "제목. 문자열이면 기본 언어 문장으로 저장된다. 예: '제우스의 머리에서 태어난 여신'",
                },
                "scenes": {
                    "type": "array",
                    "description": "씬 배열. 각 씬은 narration(필수), heading/visual/asset, duration_hint_s, mood, transition, notes 를 가질 수 있다.",
                    "items": {"type": "object"},
                },
                "default_lang": {"type": "string", "default": "ko"},
                "slug": {"type": "string", "description": "파일/출력 이름에 쓰는 슬러그(생략 시 제목에서 생성)"},
                "project_id": {"type": "string", "description": "폴더 id(소문자/숫자/._-, 생략 시 제목에서 생성)"},
                "meta": {"type": "object", "description": "시리즈/스타일 같은 부가 정보"},
            },
            "required": ["title", "scenes"],
        },
    },
    {
        "name": "shorts_update_scene",
        "description": (
            "프로젝트의 씬 하나를 수정한다. 넘긴 필드만 바뀌고, 나레이션/비주얼은 언어 단위로 병합된다."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "scene_id": {"type": "string", "description": "예: scene_02"},
                "narration": {"type": ["string", "object"], "description": "문자열 또는 {언어: 문장}"},
                "heading": {"type": ["string", "object"]},
                "visual": {"type": ["string", "object"]},
                "asset": {"type": ["string", "object"]},
                "duration_hint_s": {"type": "number", "description": "목표 길이(초)"},
                "mood": {"type": "string"},
                "transition": {"type": "string"},
                "notes": {"type": "string"},
            },
            "required": ["project_id", "scene_id"],
        },
    },
    {
        "name": "shorts_render_video",
        "description": (
            "프로젝트를 영상으로 렌더한다. 즉시 job_id 를 돌려주고 실제 렌더는 백그라운드에서 돈다. "
            "진행률은 shorts_get_status 로 확인한다. 파이프라인이 설치되지 않은 환경에서는 "
            "상태가 unavailable 로 마감되며 영상 파일이 생기지 않는다."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "profile": {
                    "type": "string",
                    "description": (
                        "profiles/*.yaml 이름. 생략하면 프로젝트 편 프로필(episode.profile), "
                        "그것도 없으면 default 로 렌더한다."
                    ),
                },
                "langs": {"type": "array", "items": {"type": "string"}, "description": "출력 언어(생략 시 대본의 모든 언어)"},
                "dry_run": {"type": "boolean", "default": False, "description": "합성 없이 타임라인만 계산"},
                "stills_only": {"type": "boolean", "default": False, "description": "장면 클립 대신 스틸만"},
                "scene_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "고른 씬만 다시 렌더(부분 렌더). 예: [\"scene_02\", \"scene_03\"]. 생략하면 전체",
                },
                "mode": {"type": "string", "enum": ["auto", "pipeline", "mock"]},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "shorts_get_status",
        "description": (
            "렌더 잡 진행률(job_id) 또는 프로젝트의 최신 상태(project_id)를 본다. "
            "둘 다 주면 잡을 우선한다."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "project_id": {"type": "string"},
            },
        },
    },
    {
        "name": "shorts_plan_script",
        "description": (
            "주제 한 줄로 대본을 기획한다(규칙 플래너 기본, 키 불필요). 계획서(씬·카메라·조명·팔레트)를 "
            "돌려주고, apply=true(기본)면 그 씬으로 편 대본(story.json)을 교체한다. "
            "미리보기만 하려면 apply=false. 편 상태·프로필은 그대로 둔다."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "topic": {"type": "string", "description": "주제(생략 시 편 제목·meta.studio.topic)"},
                "planner": {"type": "string", "enum": ["rule", "openai"], "description": "rule=오프라인 규칙, openai=LLM(서버 환경변수 키 필요)"},
                "palette": {"type": "string", "description": "팔레트 프리셋 이름(생략 시 주제 키워드로 자동)"},
                "scenes": {"type": "integer", "enum": [5, 6], "description": "컷 수(5 또는 6)"},
                "duration_s": {"type": "number", "description": "목표 길이(초, 8~180)"},
                "languages": {"type": "array", "items": {"type": "string"}, "description": "대본 언어(기본: 편 기본 언어 + en)"},
                "lang": {"type": "string", "description": "languages 대신 한 언어만"},
                "seed": {"type": "integer", "description": "문장 변형 시드(규칙 플래너)"},
                "apply": {"type": "boolean", "default": True, "description": "false 면 대본을 바꾸지 않고 계획서만"},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "shorts_hook_chips",
        "description": (
            "3단계 첫 문장 후킹 후보를 만든다. 주제(topic)를 주면 그 주제로, 생략하면 프로젝트 제목으로 "
            "톤별 규칙 문장 3개를 돌려준다. candidates 를 주면 그 문장을 먼저 쓰고 모자라면 규칙으로 채운다. "
            "대본은 바꾸지 않는다(교체는 shorts_update_scene 으로)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "topic": {"type": "string", "description": "주제(생략 시 프로젝트 제목)"},
                "tone": {"type": "string", "description": "후킹 톤(생략 시 프로필 planner_tone)"},
                "profile": {"type": "string", "description": "톤을 고를 프로필(생략 시 프로젝트 프로필)"},
                "lang": {"type": "string", "description": "문장 언어(ko/en)"},
                "count": {"type": "integer", "default": 3},
                "candidates": {
                    "type": "array",
                    "items": {"type": ["string", "object"]},
                    "description": "사람/에이전트가 직접 고른 후보 문장",
                },
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "shorts_tts_sync",
        "description": (
            "대본을 문장 단위로 TTS 합성해 시작/끝 타임코드를 돌려준다(바뀐 문장만 다시 합성). "
            "inner=silent 면 키·네트워크 없이 길이만 어림한다. 대본은 바꾸지 않는다."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "lang": {"type": "string"},
                "profile": {"type": "string"},
                "inner": {"type": "string", "description": "실제 합성 엔진(silent=오프라인)"},
                "speed": {"type": "number"},
                "voice": {"type": "string"},
                "force": {"type": "boolean", "default": False, "description": "캐시를 무시하고 다시 합성"},
                "scene_durations": {"type": "object", "description": "{scene_id: 컷 길이(초)}"},
                "sentences": {"type": "object", "description": "{scene_id: [문장, ...]} 직접 나눈 문장"},
                "async": {
                    "type": "boolean",
                    "default": False,
                    "description": "true 면 잡으로 등록하고 job_id 를 돌려준다(긴 대본). 결과는 shorts_get_status 로.",
                },
            },
            "required": ["project_id"],
        },
    },
]

TOOL_NAMES = [tool["name"] for tool in TOOLS]


# ---------------------------------------------------------------------------
# 백엔드
# ---------------------------------------------------------------------------
class LocalBackend:
    """FastAPI 없이 저장소/잡 큐를 직접 쓰는 백엔드."""

    kind = "local"

    def __init__(self, projects_dir: str | Path | None = None, mode: str | None = None) -> None:
        self.store = ProjectStore(projects_dir)
        self.runner = RenderRunner(self.store, mode=mode)
        self.tts_runner = TtsSyncRunner(self.store, registry=self.runner.registry)
        self._lock = threading.Lock()

    def call(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        handler = getattr(self, f"_{name}", None)
        if handler is None:
            raise BridgeError(f"알 수 없는 도구입니다: {name}")
        try:
            return handler(dict(arguments or {}))
        except (ProjectNotFound, StoryValidationError, ProjectExists) as exc:
            raise BridgeError(str(exc)) from exc
        except KeyError as exc:
            raise BridgeError(f"씬을 찾을 수 없습니다: {exc}") from exc

    # -- 도구 --------------------------------------------------------------
    def _shorts_create_project(self, args: dict[str, Any]) -> dict[str, Any]:
        if not args.get("title"):
            raise BridgeError("title 이 필요합니다.")
        if not args.get("scenes"):
            raise BridgeError("scenes 배열이 필요합니다(최소 1개).")
        if args.get("project_id") and not args.get("id"):
            args["id"] = args.pop("project_id")
        project = self.store.create_project(args)
        return {
            "ok": True,
            "backend": self.kind,
            "project": project,
            "message": f"프로젝트 '{project['id']}' 를 만들었습니다({project['scene_count']}장면).",
        }

    def _shorts_update_scene(self, args: dict[str, Any]) -> dict[str, Any]:
        project_id = args.get("project_id")
        scene_id = args.get("scene_id")
        if not project_id or not scene_id:
            raise BridgeError("project_id 와 scene_id 가 필요합니다.")
        patch = {key: value for key, value in args.items() if key not in ("project_id", "scene_id")}
        if not patch:
            raise BridgeError("수정할 필드를 하나 이상 주세요.")
        project = self.store.update_scene(str(project_id), str(scene_id), patch)
        scene = next((item for item in project["scenes"] if item.get("id") == scene_id), None)
        return {
            "ok": True,
            "backend": self.kind,
            "project_id": project_id,
            "scene": scene,
            "project": project,
            "message": f"씬 '{scene_id}' 를 수정했습니다.",
        }

    def _shorts_render_video(self, args: dict[str, Any]) -> dict[str, Any]:
        project_id = args.get("project_id")
        if not project_id:
            raise BridgeError("project_id 가 필요합니다.")
        job = self.runner.submit(str(project_id), args)
        return {
            "ok": True,
            "backend": self.kind,
            "job": job,
            "poll_url": f"/api/jobs/{job['job_id']}",
            "message": _render_message(job),
        }

    def _shorts_get_status(self, args: dict[str, Any]) -> dict[str, Any]:
        job_id = args.get("job_id")
        project_id = args.get("project_id")
        if job_id:
            job = self.runner.registry.get(str(job_id))
            if job is None:
                raise BridgeError(f"잡을 찾을 수 없습니다: {job_id}")
            return {"ok": True, "backend": self.kind, "job": job}
        if project_id:
            project = self.store.get_project(str(project_id))
            latest = self.runner.registry.latest_for(str(project_id))
            return {
                "ok": True,
                "backend": self.kind,
                "project": project,
                "latest_job": latest,
                "message": _status_message(project, latest),
            }
        raise BridgeError("job_id 또는 project_id 중 하나가 필요합니다.")

    def _shorts_plan_script(self, args: dict[str, Any]) -> dict[str, Any]:
        project_id = str(args.get("project_id") or "")
        if not project_id:
            raise BridgeError("project_id 가 필요합니다.")
        return {"ok": True, "backend": self.kind, **_plan_script(self.store, project_id, args)}

    def _shorts_hook_chips(self, args: dict[str, Any]) -> dict[str, Any]:
        project_id = str(args.get("project_id") or "")
        if not project_id:
            raise BridgeError("project_id 가 필요합니다.")
        return {"ok": True, "backend": self.kind, **_hook_chips(self.store, project_id, args)}

    def _shorts_tts_sync(self, args: dict[str, Any]) -> dict[str, Any]:
        project_id = str(args.get("project_id") or "")
        if not project_id:
            raise BridgeError("project_id 가 필요합니다.")
        if args.get("async"):
            job = self.tts_runner.submit(project_id, {k: v for k, v in args.items() if k != "async"})
            return {
                "ok": True,
                "backend": self.kind,
                "job": job,
                "poll_url": f"/api/jobs/{job['job_id']}",
                "message": f"tts-sync 잡 {job['job_id']} 을(를) 등록했습니다. shorts_get_status 로 확인하세요.",
            }
        return {"ok": True, "backend": self.kind, **_tts_sync(self.store, project_id, args)}


class HttpBackend:
    """이미 떠 있는 FastAPI 서버(``SHORTS_API_BASE_URL``)에 붙는 백엔드."""

    kind = "http"

    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def call(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        handler = getattr(self, f"_{name}", None)
        if handler is None:
            raise BridgeError(f"알 수 없는 도구입니다: {name}")
        return handler(dict(arguments or {}))

    # -- HTTP --------------------------------------------------------------
    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover
            raise BridgeError("HTTP 브릿지를 쓰려면 httpx 가 필요합니다(requirements-server.txt).") from exc
        try:
            response = httpx.request(method, f"{self.base_url}{path}", timeout=self.timeout, **kwargs)
        except Exception as exc:  # noqa: BLE001 - 연결 실패는 그대로 안내
            raise BridgeError(f"API 서버에 연결하지 못했습니다({self.base_url}): {exc}") from exc
        if response.status_code >= 400:
            raise BridgeError(f"{method} {path} -> {response.status_code}: {response.text[:400]}")
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()

    # -- 도구 --------------------------------------------------------------
    def _shorts_create_project(self, args: dict[str, Any]) -> dict[str, Any]:
        if not args.get("title"):
            raise BridgeError("title 이 필요합니다.")
        body = dict(args)
        if body.get("project_id") and not body.get("id"):
            body["id"] = body.pop("project_id")
        project = self._request("POST", "/api/projects", json=body)
        return {
            "ok": True,
            "backend": self.kind,
            "project": project,
            "message": f"프로젝트 '{project['id']}' 를 만들었습니다({project['scene_count']}장면).",
        }

    def _shorts_update_scene(self, args: dict[str, Any]) -> dict[str, Any]:
        project_id = args.get("project_id")
        scene_id = args.get("scene_id")
        if not project_id or not scene_id:
            raise BridgeError("project_id 와 scene_id 가 필요합니다.")
        patch = {key: value for key, value in args.items() if key not in ("project_id", "scene_id")}
        if not patch:
            raise BridgeError("수정할 필드를 하나 이상 주세요.")
        payload = self._request(
            "PUT",
            f"/api/projects/{project_id}/scenes/{scene_id}",
            json=patch,
        )
        return {
            "ok": True,
            "backend": self.kind,
            "project_id": project_id,
            "scene": payload.get("scene"),
            "project": payload.get("project"),
            "message": f"씬 '{scene_id}' 를 수정했습니다.",
        }

    def _shorts_render_video(self, args: dict[str, Any]) -> dict[str, Any]:
        project_id = args.get("project_id")
        if not project_id:
            raise BridgeError("project_id 가 필요합니다.")
        body = {key: value for key, value in args.items() if key != "project_id"}
        accepted = self._request("POST", f"/api/projects/{project_id}/render", json=body)
        job = self._request("GET", f"/api/jobs/{accepted['job_id']}")
        return {
            "ok": True,
            "backend": self.kind,
            "job": job,
            "poll_url": accepted.get("poll_url") or f"/api/jobs/{job['job_id']}",
            "message": _render_message(job),
        }

    def _shorts_get_status(self, args: dict[str, Any]) -> dict[str, Any]:
        job_id = args.get("job_id")
        project_id = args.get("project_id")
        if job_id:
            return {"ok": True, "backend": self.kind, "job": self._request("GET", f"/api/jobs/{job_id}")}
        if project_id:
            project = self._request("GET", f"/api/projects/{project_id}")
            jobs = self._request(
                "GET", "/api/jobs", params={"project_id": project_id, "limit": 1, "kind": "render"}
            ).get("jobs") or []
            latest = jobs[0] if jobs else None
            return {
                "ok": True,
                "backend": self.kind,
                "project": project,
                "latest_job": latest,
                "message": _status_message(project, latest),
            }
        raise BridgeError("job_id 또는 project_id 중 하나가 필요합니다.")

    def _shorts_plan_script(self, args: dict[str, Any]) -> dict[str, Any]:
        project_id = str(args.get("project_id") or "")
        if not project_id:
            raise BridgeError("project_id 가 필요합니다.")
        body = {key: value for key, value in args.items() if key != "project_id"}
        payload = self._request("POST", f"/api/projects/{project_id}/plan", json=body)
        return {"ok": True, "backend": self.kind, **payload}

    def _shorts_hook_chips(self, args: dict[str, Any]) -> dict[str, Any]:
        project_id = str(args.get("project_id") or "")
        if not project_id:
            raise BridgeError("project_id 가 필요합니다.")
        body = {key: value for key, value in args.items() if key != "project_id"}
        payload = self._request("POST", f"/api/projects/{project_id}/hook-chips", json=body)
        return {"ok": True, "backend": self.kind, **payload}

    def _shorts_tts_sync(self, args: dict[str, Any]) -> dict[str, Any]:
        project_id = str(args.get("project_id") or "")
        if not project_id:
            raise BridgeError("project_id 가 필요합니다.")
        body = {key: value for key, value in args.items() if key != "project_id"}
        path = f"/api/projects/{project_id}/tts-sync"
        if body.pop("async", False):
            path += "/jobs"
            accepted = self._request("POST", path, json=body)
            job = self._request("GET", f"/api/jobs/{accepted['job_id']}")
            return {
                "ok": True,
                "backend": self.kind,
                "job": job,
                "poll_url": accepted.get("poll_url") or f"/api/jobs/{job['job_id']}",
                "message": f"tts-sync 잡 {job['job_id']} 을(를) 등록했습니다. shorts_get_status 로 확인하세요.",
            }
        payload = self._request("POST", path, json=body)
        return {"ok": True, "backend": self.kind, **payload}


# ---------------------------------------------------------------------------
# 공개 API
# ---------------------------------------------------------------------------
_backend: LocalBackend | HttpBackend | None = None
_backend_lock = threading.Lock()


def get_backend() -> LocalBackend | HttpBackend:
    """환경변수에 따라 HTTP/로컬 백엔드를 고른다(한 번 만든 뒤 재사용)."""
    global _backend
    with _backend_lock:
        if _backend is None:
            base_url = os.environ.get(API_BASE_URL_ENV)
            if base_url:
                _backend = HttpBackend(base_url)
            else:
                _backend = LocalBackend(mode=os.environ.get(RENDER_MODE_ENV))
        return _backend


def set_backend(backend: LocalBackend | HttpBackend | None) -> None:
    """백엔드를 바꾸거나 초기화한다(테스트용)."""
    global _backend
    with _backend_lock:
        _backend = backend


def list_tools() -> list[dict[str, Any]]:
    """MCP ``tools/list`` 응답용 명세."""
    return json.loads(json.dumps(TOOLS))  # 호출자가 고쳐도 원본이 안 바뀌게


def call_tool(
    name: str,
    arguments: Mapping[str, Any] | None = None,
    backend: LocalBackend | HttpBackend | None = None,
) -> dict[str, Any]:
    """도구를 실행하고 MCP ``tools/call`` 결과 형식으로 돌려준다."""
    backend = backend or get_backend()
    try:
        result = backend.call(name, arguments or {})
    except BridgeError as exc:
        return _tool_result({"ok": False, "error": str(exc)}, is_error=True)
    except Exception as exc:  # noqa: BLE001 - 도구 하나가 죽어도 프로세스는 살린다
        return _tool_result({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, is_error=True)
    return _tool_result(result)


def invoke(
    name: str,
    arguments: Mapping[str, Any] | None = None,
    backend: LocalBackend | HttpBackend | None = None,
) -> dict[str, Any]:
    """MCP 봉투 없이 결과 dict 만 받는 편의 함수(스크립트/테스트용)."""
    envelope = call_tool(name, arguments, backend=backend)
    if envelope.get("isError"):
        raise BridgeError(envelope["content"][0]["text"])
    return envelope["structuredContent"]


def _tool_result(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
        "structuredContent": payload,
        "isError": is_error,
    }


def _profile_tone(profile_ref: str) -> str | None:
    """프로필의 ``planner_tone`` (프로필 패키지를 쓸 수 없으면 None)."""
    if not profile_ref:
        return None
    try:
        from src.profile import ProfileError, load_profile
    except Exception:  # noqa: BLE001 - 톤은 힌트일 뿐
        return None
    try:
        return load_profile(profile_ref).planner_tone
    except (ProfileError, OSError):
        return None


def _plan_script(store: ProjectStore, project_id: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """대본 기획(서버 API 와 같은 규칙: 플래너·팔레트·컷 수·언어·apply)."""
    try:
        from src.server.planning import PlannerUnavailable, plan_project
        from src.server.tts_sync import PipelineFeatureUnavailable
    except Exception as exc:  # noqa: BLE001 - 서버 패키지는 항상 같이 있지만 방어
        raise BridgeError(f"대본 기획 모듈을 불러올 수 없습니다: {exc}") from exc
    try:
        return plan_project(
            store,
            project_id,
            topic=args.get("topic"),
            planner=args.get("planner"),
            palette=args.get("palette"),
            scenes=args.get("scenes"),
            duration_s=args.get("duration_s"),
            languages=args.get("languages"),
            lang=args.get("lang"),
            seed=args.get("seed"),
            apply=bool(args.get("apply", True)),
        )
    except (PipelineFeatureUnavailable, PlannerUnavailable) as exc:
        raise BridgeError(str(exc)) from exc


def _hook_chips(store: ProjectStore, project_id: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """후킹 첫 문장 후보(서버 API 와 같은 규칙: 주제 생략 시 프로젝트 제목)."""
    detail = store.get_project(project_id)
    topic = str(args.get("topic") or "").strip() or str(detail.get("title_text") or project_id)
    profile_ref = str(args.get("profile") or detail.get("profile") or "").strip()
    tone = args.get("tone") or _profile_tone(profile_ref)
    try:
        from src.planner.hooks import build_hook_chips  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001 - 파이프라인 없는 배치
        raise BridgeError(f"후킹 칩 모듈(src.planner.hooks)을 불러올 수 없습니다: {exc}") from exc
    result = build_hook_chips(
        topic,
        tone=str(tone or "epic_story"),
        profile=profile_ref,
        count=args.get("count", 3),
        lang=str(args.get("lang") or detail.get("default_lang") or "ko"),
        candidates=args.get("candidates"),
    )
    return {"project_id": project_id, **result.to_dict()}


def _tts_sync(store: ProjectStore, project_id: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """문장별 TTS 타임코드(대본은 바꾸지 않는다). 엔진을 못 쓰면 그 이유를 BridgeError 로."""
    try:
        from src.server.tts_sync import EngineUnavailable, PipelineFeatureUnavailable, sync_project
    except Exception as exc:  # noqa: BLE001 - 서버 패키지는 항상 같이 있지만 방어
        raise BridgeError(f"tts-sync 모듈을 불러올 수 없습니다: {exc}") from exc
    try:
        return sync_project(
            store,
            project_id,
            lang=args.get("lang"),
            profile=args.get("profile"),
            inner=args.get("inner"),
            speed=args.get("speed"),
            voice=args.get("voice"),
            force=bool(args.get("force")),
            scene_durations=args.get("scene_durations"),
            sentences=args.get("sentences"),
        )
    except (PipelineFeatureUnavailable, EngineUnavailable) as exc:
        raise BridgeError(str(exc)) from exc


def _render_message(job: Mapping[str, Any]) -> str:
    status = job.get("status")
    if status == "unavailable":
        return f"렌더 잡 {job.get('job_id')}: {job.get('message', '')}".strip()
    if status == "failed":
        return f"렌더 잡 {job.get('job_id')} 이(가) 실패했습니다: {job.get('error') or job.get('message')}"
    return f"렌더 잡 {job.get('job_id')} 을(를) 등록했습니다(상태: {status}). 진행률은 shorts_get_status 로 확인하세요."


def _status_message(project: Mapping[str, Any], job: Mapping[str, Any] | None) -> str:
    base = f"프로젝트 '{project.get('id')}' · {project.get('scene_count')}장면"
    if not job:
        return base + " · 렌더 기록 없음"
    return base + f" · 최근 잡 {job.get('job_id')} {job.get('status')} ({job.get('progress')}%)"


__all__ = [
    "TOOLS",
    "TOOL_NAMES",
    "BridgeError",
    "LocalBackend",
    "HttpBackend",
    "call_tool",
    "get_backend",
    "invoke",
    "list_tools",
    "set_backend",
    "__version__",
]