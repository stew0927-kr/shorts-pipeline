"""tts-sync 비동기 잡 (``POST /api/projects/{id}/tts-sync/jobs``).

문장 수가 많은 대본에서 tts-sync 동기 호출은 HTTP 응답이 길어진다(문장 수 × 합성/캐시 시간).
이 모듈은 같은 계산을 **백그라운드 잡**으로 옮겨 즉시 ``job_id`` 만 돌려준다.

    POST /api/projects/{id}/tts-sync/jobs  -> 202 {"job_id": ...}
    GET  /api/jobs/{job_id}                -> kind="tts_sync", status, progress, result

* 렌더 잡과 같은 ``JobRegistry`` 를 쓴다(``GET /api/jobs`` 한 곳에서 조회, ``kind`` 로 구분).
* 작업 폴더·영상 산출물이 없으므로 렌더 잡의 모드(mock/pipeline)와 무관하게 항상 실제로 계산한다.
* 실패는 잡 상태로 남긴다(설정/엔진 오류 -> ``failed`` + ``error``, HTTP 500 아님).
* 취소: 대기 중이면 즉시 ``cancelled``, 실행 중이면 계산을 마친 뒤 결과를 버리고 ``cancelled``.
  (문장 합성 중간에 끊는 훅은 TTS 공급자에 아직 없다 — 실패가 아니라 정직하게 취소로 마감한다.)
"""

from __future__ import annotations

import logging
import os
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Mapping

from .jobs import (
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    JobRegistry,
    utc_now,
)
from .schema import StoryValidationError
from .store import ProjectStore
from .tts_sync import EngineUnavailable, PipelineFeatureUnavailable, sync_project

log = logging.getLogger(__name__)

#: 이 러너가 만드는 잡 종류(``JobRegistry`` 의 ``kind``).
JOB_KIND = "tts_sync"
WORKERS_ENV = "SHORTS_TTS_WORKERS"
DEFAULT_WORKERS = 2


class TtsSyncRunner:
    """tts-sync 요청을 백그라운드로 실행하는 러너(렌더 잡과 같은 레지스트리 공유)."""

    def __init__(
        self,
        store: ProjectStore,
        *,
        registry: JobRegistry | None = None,
        max_workers: int | None = None,
    ) -> None:
        self.store = store
        self.registry = registry or JobRegistry(store=store)
        self.max_workers = self._resolve_workers(max_workers)
        self._executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="tts-sync")

    # -- API ---------------------------------------------------------------
    def submit(self, project_id: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """잡을 등록하고 즉시 상태를 돌려준다. 없는 프로젝트면 ``ProjectNotFound``."""
        self.store.get_story(project_id)  # 존재/형식 확인(없으면 ProjectNotFound)
        body = dict(payload or {})
        job = self.registry.create(project_id, body, mode="tts", kind=JOB_KIND)
        self._executor.submit(self._run, job["job_id"], project_id, body)
        return job

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        return self.registry.cancel(job_id)

    def shutdown(self, wait: bool = False) -> None:
        self._executor.shutdown(wait=wait, cancel_futures=True)

    # -- 내부 ---------------------------------------------------------------
    @staticmethod
    def _resolve_workers(raw: int | None) -> int:
        if raw is not None:
            return max(1, int(raw))
        try:
            return max(1, int(os.environ.get(WORKERS_ENV, DEFAULT_WORKERS)))
        except (TypeError, ValueError):
            return DEFAULT_WORKERS

    def _finish_cancelled(self, job_id: str, message: str = "사용자 요청으로 취소되었습니다.") -> None:
        self.registry.update(job_id, status=STATUS_CANCELLED, message=message, finished_at=utc_now())

    def _run(self, job_id: str, project_id: str, body: Mapping[str, Any]) -> None:
        if self.registry.cancel_requested(job_id):
            self._finish_cancelled(job_id, "취소되었습니다. (시작 전에 취소 요청을 받았습니다)")
            return
        self.registry.update(
            job_id,
            status=STATUS_RUNNING,
            progress=10,
            started_at=utc_now(),
            message="문장 TTS 타임코드를 계산하는 중입니다.",
        )
        try:
            result = sync_project(
                self.store,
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
        except (PipelineFeatureUnavailable, EngineUnavailable, StoryValidationError) as exc:
            self.registry.update(
                job_id,
                status=STATUS_FAILED,
                progress=0,
                error=str(exc),
                message=f"tts-sync 를 실행할 수 없습니다: {exc}",
                finished_at=utc_now(),
            )
            return
        except Exception as exc:  # noqa: BLE001 - 잡 실패는 상태로 남긴다
            log.exception("tts-sync 잡 실패: %s", job_id)
            self.registry.update(
                job_id,
                status=STATUS_FAILED,
                progress=0,
                error=f"{type(exc).__name__}: {exc}",
                message=f"tts-sync 에 실패했습니다: {exc}",
                traceback=traceback.format_exc()[-4000:],
                finished_at=utc_now(),
            )
            return

        if self.registry.cancel_requested(job_id):
            self._finish_cancelled(job_id, "취소되었습니다. (계산은 끝났지만 결과를 버렸습니다)")
            return
        scenes = len(result.get("scenes") or [])
        total = float(result.get("total_duration_s") or 0.0)
        self.registry.update(
            job_id,
            status=STATUS_SUCCEEDED,
            progress=100,
            result=result,
            warnings=list(result.get("warnings") or []),
            message=f"{scenes}장면 문장 타임코드를 만들었습니다(총 {total:.1f}s).",
            finished_at=utc_now(),
        )


__all__ = ["DEFAULT_WORKERS", "JOB_KIND", "TtsSyncRunner", "WORKERS_ENV"]
