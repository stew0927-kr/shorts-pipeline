"""파일 기반 JSON 프로젝트 저장소.

관제실·웹 UI·MCP 브릿지가 모두 같은 곳을 본다. 프로젝트 하나는 폴더 하나이고,
그 안의 ``story.json`` 이 **단일 진실 공급원**이다(파이프라인 ``StoryScript`` 규격).

    projects/
      myth-zeus-birth-of-athena/
        story.json        # 대본 + 설정 (여기만 고치면 된다)
        build/ output/    # 렌더 산출물(파이프라인이 만든다)

쓰기는 임시 파일 -> ``os.replace`` 로 원자적으로 바꾼다. 여러 요청이 동시에 들어와도
파일이 반쯤 쓰인 상태로 남지 않게 하려는 것이고, 프로세스 안 동시성은 ``RLock`` 으로 막는다.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

from .schema import (
    CONTROL_ROOM_NAMESPACE,
    DEFAULT_LANG,
    EPISODE_META_FIELDS,
    EPISODE_META_KEY,
    EPISODE_STATUS_LABELS,
    EPISODE_STEP_LABELS,
    RENDER_LAYOUT_KEY,
    StoryValidationError,
    display_title,
    episode_meta,
    is_valid_project_id,
    normalize_asset_ref,
    normalize_asset_refs,
    normalize_episode_meta,
    normalize_episode_status,
    normalize_lang,
    normalize_render_layout,
    normalize_story,
    project_id_from,
    resolve_text,
    story_languages,
    story_render_layout,
)

log = logging.getLogger(__name__)

STORY_FILENAME = "story.json"
USED_ASSETS_FILENAME = "used_assets.json"
USED_ASSETS_VERSION = 1
META_NAMESPACE = CONTROL_ROOM_NAMESPACE

#: 프로젝트별 소재(찍은 영상·사진) 폴더 이름. ``story.json`` 의 씬 ``asset`` 이 가리킨다.
ASSETS_DIRNAME = "assets"

#: 소재 업로드로 받을 수 있는 확장자(이미지·영상). 렌더러가 읽을 수 있는 것만 받는다.
ASSET_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
ASSET_VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
ASSET_AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".aac"}
ASSET_SUFFIXES = ASSET_IMAGE_SUFFIXES | ASSET_VIDEO_SUFFIXES | ASSET_AUDIO_SUFFIXES

#: 소재 하나의 최대 크기(256MB). 숏폼 클립이면 충분하고, 실수로 큰 파일을 올리는 것을 막는다.
ASSET_MAX_BYTES = 256 * 1024 * 1024


def utc_now() -> str:
    """``2026-11-29T03:48:02Z`` 형태의 UTC 시각."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class ProjectNotFound(KeyError):
    """프로젝트 폴더/story.json 이 없을 때(404)."""

    def __init__(self, project_id: str) -> None:
        super().__init__(project_id)
        self.project_id = project_id

    def __str__(self) -> str:
        return f"프로젝트를 찾을 수 없습니다: {self.project_id}"


class ProjectExists(ValueError):
    """같은 id 의 프로젝트가 이미 있을 때(409)."""

    def __init__(self, project_id: str) -> None:
        super().__init__(project_id)
        self.project_id = project_id

    def __str__(self) -> str:
        return f"이미 있는 프로젝트 id 입니다: {self.project_id}"


def default_projects_dir() -> Path:
    """기본 저장 위치: 저장소 루트의 ``projects/`` (환경변수로 덮어쓸 수 있다)."""
    env = os.environ.get("SHORTS_PROJECTS_DIR")
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parents[2] / "projects"


class ProjectStore:
    """``projects/`` 폴더를 다루는 JSON 저장소."""

    def __init__(self, root: str | Path | None = None) -> None:
        self._root = Path(root) if root is not None else default_projects_dir()
        self._lock = threading.RLock()

    # -- 경로 ---------------------------------------------------------------
    @property
    def root(self) -> Path:
        return self._root

    def ensure_root(self) -> Path:
        self._root.mkdir(parents=True, exist_ok=True)
        return self._root

    def project_dir(self, project_id: str) -> Path:
        if not is_valid_project_id(project_id):
            raise ProjectNotFound(str(project_id))
        return self._root / project_id

    def story_path(self, project_id: str) -> Path:
        return self.project_dir(project_id) / STORY_FILENAME

    def used_assets_path(self, project_id: str) -> Path:
        return self.project_dir(project_id) / USED_ASSETS_FILENAME

    def assets_dir(self, project_id: str) -> Path:
        """프로젝트 소재 폴더(``projects/{id}/assets``). 없으면 만들지 않고 경로만 돌려준다."""
        return self.project_dir(project_id) / ASSETS_DIRNAME

    # -- 조회 ---------------------------------------------------------------
    def list_projects(self, *, status: str | None = None, profile: str | None = None) -> list[dict[str, Any]]:
        """요약 목록. ``updated_at`` 최신순.

        ``status``(``in_progress`` 등, 쉼표 구분 다중) · ``profile`` 로 걸러 쓴다.
        걸러진 결과는 바로 UI 목록/배너에 쓰기 좋게 편 상태 필드가 붙어 있다.
        """
        if not self._root.exists():
            return []
        wanted_status: set[str] | None = None
        if status:
            text = str(status).strip().lower()
            if text not in ("", "all", "any"):
                wanted_status = {normalize_episode_status(item) for item in text.split(",") if item.strip()}
        wanted_profile = str(profile).strip() if profile else ""
        summaries: list[dict[str, Any]] = []
        for path in sorted(self._root.iterdir()):
            if not path.is_dir() or not is_valid_project_id(path.name):
                continue
            story_file = path / STORY_FILENAME
            if not story_file.is_file():
                continue
            try:
                story = self._read_story(story_file)
            except (OSError, ValueError) as exc:
                log.warning("story.json 을 읽지 못해 목록에서 건너뜁니다: %s (%s)", story_file, exc)
                continue
            summary = self._summary(path.name, story)
            if wanted_status is not None and summary["status"] not in wanted_status:
                continue
            if wanted_profile and summary["profile"] != wanted_profile:
                continue
            summaries.append(summary)
        summaries.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
        return summaries

    def get_project(self, project_id: str) -> dict[str, Any]:
        """프로젝트 상세(대본 필드 + id/타임스탬프/씬 수)."""
        with self._lock:
            story = self._read_story(self.story_path(project_id))
        return self._detail(project_id, story)

    def get_story(self, project_id: str) -> dict[str, Any]:
        """파이프라인에 그대로 넘길 수 있는 순수 대본 JSON."""
        with self._lock:
            return self._read_story(self.story_path(project_id))

    def exists(self, project_id: str) -> bool:
        try:
            return self.story_path(project_id).is_file()
        except ProjectNotFound:
            return False

    # -- 쓰기 ---------------------------------------------------------------
    def create_project(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """새 프로젝트 생성. ``id`` 를 주지 않으면 제목에서 만든다."""
        if not isinstance(payload, Mapping):
            raise StoryValidationError("프로젝트 본문은 객체여야 합니다.")
        requested_id = payload.get("id") or payload.get("project_id")
        with self._lock:
            self.ensure_root()

            story_hint = payload.get("title") or payload.get("slug")
            project_id = (
                str(requested_id).strip()
                if requested_id
                else project_id_from(story_hint or payload.get("slug"), payload.get("default_lang") or DEFAULT_LANG)
            )
            if not is_valid_project_id(project_id):
                raise StoryValidationError(
                    f"프로젝트 id 는 소문자/숫자/._- 만 쓸 수 있습니다(최대 64자): {project_id!r}"
                )
            if self.story_path(project_id).exists():
                if requested_id:
                    raise ProjectExists(project_id)
                project_id = self._free_id(project_id)

            story = normalize_story(payload, project_id=project_id)
            now = utc_now()
            meta = dict(story.get("meta") or {})
            meta[META_NAMESPACE] = {
                **(meta.get(META_NAMESPACE) or {}),
                "project_id": project_id,
                "created_at": now,
                "updated_at": now,
                "episode": normalize_episode_meta(episode_patch_from(payload), strict=True),
            }
            story["meta"] = meta
            self._write_story(project_id, story)
            return self._detail(project_id, story)

    def update_project(self, project_id: str, patch: Mapping[str, Any]) -> dict[str, Any]:
        """부분 수정(PUT). 넘어온 필드만 바꾸고 나머지는 유지한다.

        * ``scenes`` 를 주면 씬 목록 전체를 교체한다(웹 UI 의 씬 편집 저장).
        * ``title`` / ``meta`` 는 기존 값에 언어·키 단위로 병합한다.
        * ``status`` / ``step`` / ``blocked_reason`` / ``profile`` 또는 ``episode: {...}`` 를 주면
          편 메타만 부분 수정한다(대본은 그대로).
        """
        if not isinstance(patch, Mapping):
            raise StoryValidationError("수정 본문은 객체여야 합니다.")
        with self._lock:
            current = self._read_story(self.story_path(project_id))
            merged: dict[str, Any] = dict(current)

            if "title" in patch:
                merged["title"] = _merge_localized(current.get("title"), patch.get("title"))
            if "meta" in patch:
                merged["meta"] = _merge_dict(current.get("meta"), patch.get("meta"))
            for key, value in patch.items():
                if key in ("title", "meta", "id", "project_id"):
                    continue
                merged[key] = value

            story = normalize_story(merged, project_id=project_id)
            now = utc_now()
            meta = dict(story.get("meta") or {})
            previous = dict(meta.get(META_NAMESPACE) or {})
            previous.setdefault("created_at", now)
            previous["project_id"] = project_id
            previous["updated_at"] = now
            episode_patch = episode_patch_from(patch)
            if episode_patch is not None or EPISODE_META_KEY in previous:
                previous[EPISODE_META_KEY] = normalize_episode_meta(
                    episode_patch,
                    base=episode_meta(merged),
                    strict=True,
                )
            else:
                previous[EPISODE_META_KEY] = normalize_episode_meta(strict=True)
            meta[META_NAMESPACE] = previous
            story["meta"] = meta
            self._write_story(project_id, story)
            return self._detail(project_id, story)

    def update_episode(self, project_id: str, patch: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """편 메타만 부분 수정한다(대본·씬은 건드리지 않는다)."""
        if patch is not None and not isinstance(patch, Mapping):
            raise StoryValidationError("편 메타 수정 본문은 객체여야 합니다.")
        detail = self.update_project(project_id, {EPISODE_META_KEY: dict(patch or {})})
        return {"episode": detail["episode"], "project": detail}

    # -- 렌더 배치(자막 위치·원어 자막 블러) --------------------------------
    def get_render_layout(self, project_id: str) -> dict[str, Any] | None:
        """저장된 렌더 배치(``meta.control_room.render``). 없으면 ``None``."""
        with self._lock:
            story = self._read_story(self.story_path(project_id))
        return story_render_layout(story)

    def save_render_layout(self, project_id: str, patch: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """렌더 배치를 저장한다(넘어온 필드만 저장값 위에 덮어쓴다).

        렌더 요청에 실린 ``subtitle_y``/블러 토글이 다음 렌더에서도 쓰이도록
        ``story.json`` 의 ``meta.control_room.render`` 에 남긴다(대본·씬·편 메타는 그대로).
        """
        if patch is not None and not isinstance(patch, Mapping):
            raise StoryValidationError("렌더 배치 수정 본문은 객체여야 합니다.")
        with self._lock:
            story = self._read_story(self.story_path(project_id))
            meta = dict(story.get("meta") or {})
            control = dict(meta.get(META_NAMESPACE) or {})
            layout = normalize_render_layout(patch, base=control.get(RENDER_LAYOUT_KEY), strict=True)
            control[RENDER_LAYOUT_KEY] = layout
            now = utc_now()
            control.setdefault("created_at", now)
            control["project_id"] = project_id
            control["updated_at"] = now
            meta[META_NAMESPACE] = control
            story = normalize_story({**story, "meta": meta}, project_id=project_id)
            self._write_story(project_id, story)
            return layout

    # -- 사용 소재(중복 필터) ----------------------------------------------
    def get_used_assets(self, project_id: str) -> dict[str, Any]:
        """``used_assets.json`` 내용(없으면 빈 목록)."""
        with self._lock:
            self.get_story(project_id)
            return self._read_used_assets(self.project_dir(project_id))

    def record_used_assets(
        self,
        project_id: str,
        assets: Any,
        *,
        source: str = "",
        scene_id: str = "",
    ) -> dict[str, Any]:
        """이미 쓴 소재를 기록한다(같은 키는 처음 것만 남기고 건너뛴다)."""
        entries = normalize_asset_refs(assets, source=source, scene_id=scene_id)
        if not entries:
            raise StoryValidationError("등록할 소재가 없습니다(assets 가 비어 있습니다).")
        with self._lock:
            self.get_story(project_id)
            project_dir = self.project_dir(project_id)
            current = self._read_used_assets(project_dir)
            by_key = {str(item.get("key")): item for item in current.get("assets") or []}
            now = utc_now()
            added: list[str] = []
            skipped: list[str] = []
            for entry in entries:
                key = str(entry["key"])
                if key in by_key:
                    skipped.append(key)
                    continue
                by_key[key] = {**entry, "used_at": now}
                added.append(key)
            payload = {
                "version": USED_ASSETS_VERSION,
                "updated_at": now if added else current.get("updated_at"),
                "count": len(by_key),
                "assets": list(by_key.values()),
            }
            if added:
                self._write_json(project_dir / USED_ASSETS_FILENAME, payload)
            return {"added": added, "skipped": skipped, **payload}

    def filter_assets(self, project_id: str, assets: Any) -> dict[str, Any]:
        """후보 소재를 이미 쓴 것/안 쓴 것으로 나눈다(기록은 바꾸지 않는다)."""
        candidates = normalize_asset_refs(assets)
        with self._lock:
            self.get_story(project_id)
            current = self._read_used_assets(self.project_dir(project_id))
        used = {str(item.get("key")): item for item in current.get("assets") or []}
        fresh = [item for item in candidates if item["key"] not in used]
        taken = [
            {**item, "used_at": used[item["key"]].get("used_at")}
            for item in candidates
            if item["key"] in used
        ]
        return {
            "fresh": fresh,
            "used": taken,
            "counts": {"candidates": len(candidates), "fresh": len(fresh), "used": len(taken)},
        }

    # -- 소재 파일(프로젝트 assets/ 폴더) ----------------------------------
    def list_assets(self, project_id: str, subdir: str = "") -> dict[str, Any]:
        """``projects/{id}/assets`` 안의 소재 파일 목록(이미지/영상/오디오).

        ``subdir`` 은 assets 폴더 기준 하위 폴더(예: ``2026-12``)다. 프로젝트 밖으로 나가는
        경로는 거절한다. 각 항목은 ``story.json`` 의 씬 ``asset`` 에 그대로 넣을 수 있는
        ``asset_path``(절대 경로)와 미리보기용 ``url`` 을 함께 준다.
        """
        with self._lock:
            self.get_story(project_id)  # 없는 프로젝트면 ProjectNotFound
        base = self.assets_dir(project_id)
        root = _safe_asset_path(base, subdir, must_exist=False) if subdir else base
        if root is None or not root.is_dir():
            return {"project_id": project_id, "dir": subdir or "", "assets": [], "count": 0}
        items: list[dict[str, Any]] = []
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            entry = _asset_entry(project_id, base, path)
            if entry:
                items.append(entry)
        items.sort(key=lambda item: item.get("modified_at") or "", reverse=True)
        return {"project_id": project_id, "dir": subdir or "", "assets": items, "count": len(items)}

    def save_asset(self, project_id: str, filename: str, data: bytes) -> dict[str, Any]:
        """소재 파일을 ``assets/`` 에 저장한다(이미 있으면 ``-2`` 를 붙인다).

        파일 이름은 경로 문자가 없는 것만 받고, 확장자는 렌더러가 읽는 것만 허용한다.
        """
        name = _safe_asset_filename(filename)
        suffix = Path(name).suffix.lower()
        if suffix not in ASSET_SUFFIXES:
            raise StoryValidationError(
                f"소재로 쓸 수 없는 확장자입니다: {suffix or '(없음)'} "
                f"(가능: {', '.join(sorted(ASSET_SUFFIXES))})"
            )
        if not data:
            raise StoryValidationError("빈 파일은 소재로 저장할 수 없습니다.")
        if len(data) > ASSET_MAX_BYTES:
            raise StoryValidationError(
                f"소재 파일이 너무 큽니다({len(data) // (1024 * 1024)}MB, 최대 {ASSET_MAX_BYTES // (1024 * 1024)}MB)."
            )
        with self._lock:
            self.get_story(project_id)
            folder = self.assets_dir(project_id)
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / name
            index = 2
            while target.exists():
                target = folder / f"{Path(name).stem}-{index}{suffix}"
                index += 1
            tmp = target.with_suffix(target.suffix + ".part")
            tmp.write_bytes(data)
            os.replace(tmp, target)
        entry = _asset_entry(project_id, folder, target)
        if entry is None:
            raise StoryValidationError(f"소재 파일을 저장하지 못했습니다: {name}")
        return entry

    def asset_file(self, project_id: str, rel_path: str) -> Path:
        """``assets/`` 안의 실제 파일 경로(미리보기/서빙용). 경로 탈출은 ``StoryValidationError``."""
        with self._lock:
            self.get_story(project_id)
        base = self.assets_dir(project_id)
        path = _safe_asset_path(base, rel_path, must_exist=True)
        if path is None or not path.is_file():
            raise StoryValidationError(f"소재 파일을 찾을 수 없습니다: {rel_path}")
        return path

    def update_scene(self, project_id: str, scene_id: str, patch: Mapping[str, Any]) -> dict[str, Any]:
        """씬 하나만 부분 수정. ``scene_id`` 가 없으면 ``KeyError`` 를 올린다."""
        if not isinstance(patch, Mapping):
            raise StoryValidationError("씬 수정 본문은 객체여야 합니다.")
        with self._lock:
            story = self._read_story(self.story_path(project_id))
            scenes = list(story.get("scenes") or [])
            for index, scene in enumerate(scenes):
                if str(scene.get("id")) == str(scene_id):
                    merged = dict(scene)
                    for key, value in patch.items():
                        if key in ("id", "scene_id"):
                            continue
                        if key in ("narration", "heading", "visual", "asset") and isinstance(value, Mapping):
                            merged[key] = _merge_localized(scene.get(key), value)
                        else:
                            merged[key] = value
                    scenes[index] = merged
                    break
            else:
                raise KeyError(str(scene_id))
            return self.update_project(project_id, {"scenes": scenes})

    def delete_project(self, project_id: str) -> None:
        """프로젝트 폴더를 통째로 지운다."""
        with self._lock:
            path = self.project_dir(project_id)
            if not (path / STORY_FILENAME).is_file():
                raise ProjectNotFound(project_id)
            shutil.rmtree(path)

    # -- 내부 ---------------------------------------------------------------
    def _free_id(self, base: str) -> str:
        for suffix in range(2, 1000):
            candidate = f"{base}-{suffix}"
            if is_valid_project_id(candidate) and not self.story_path(candidate).exists():
                return candidate
        raise ProjectExists(base)

    def _read_story(self, path: Path) -> dict[str, Any]:
        if not path.is_file():
            raise ProjectNotFound(path.parent.name)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise StoryValidationError(f"story.json 문법 오류 ({path}): {exc}") from exc
        if not isinstance(raw, dict):
            raise StoryValidationError(f"story.json 최상위는 객체여야 합니다: {path}")
        # 저장된 파일도 한 번 정규화해 규격을 보장한다(외부에서 손으로 고친 경우 대비).
        return normalize_story(raw, project_id=path.parent.name)

    def _write_story(self, project_id: str, story: Mapping[str, Any]) -> None:
        self._write_json(self.story_path(project_id), story)

    def _write_json(self, path: Path, payload: Mapping[str, Any]) -> None:
        """임시 파일 -> ``os.replace`` 로 원자적으로 쓴다(반쯤 쓰인 JSON 방지)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def _read_used_assets(self, project_dir: Path) -> dict[str, Any]:
        """``used_assets.json`` 을 읽는다. 깨진 항목은 건너뜁니다(편 전체를 막지 않게)."""
        path = project_dir / USED_ASSETS_FILENAME
        empty = {"version": USED_ASSETS_VERSION, "updated_at": None, "count": 0, "assets": []}
        if not path.is_file():
            return empty
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("used_assets.json 을 읽지 못해 빈 목록으로 봅니다: %s (%s)", path, exc)
            return empty
        raw_assets = raw.get("assets") if isinstance(raw, Mapping) else raw
        if not isinstance(raw_assets, list):
            log.warning("used_assets.json 의 assets 가 배열이 아닙니다: %s", path)
            return empty
        assets: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in raw_assets:
            try:
                entry = normalize_asset_ref(item)
            except StoryValidationError as exc:
                log.warning("사용 소재 항목을 건너뜁니다: %s (%s)", path, exc)
                continue
            if entry["key"] in seen:
                continue
            seen.add(entry["key"])
            assets.append(entry)
        return {
            "version": int(raw.get("version", USED_ASSETS_VERSION)) if isinstance(raw, Mapping) else USED_ASSETS_VERSION,
            "updated_at": raw.get("updated_at") if isinstance(raw, Mapping) else None,
            "count": len(assets),
            "assets": assets,
        }

    def _summary(self, project_id: str, story: Mapping[str, Any]) -> dict[str, Any]:
        control = (story.get("meta") or {}).get(META_NAMESPACE) or {}
        default_lang = normalize_lang(story.get("default_lang")) or DEFAULT_LANG
        episode = episode_meta(story)
        return {
            "id": project_id,
            "slug": story.get("slug"),
            "title": story.get("title"),
            "display_title": display_title(story, project_id),
            "default_lang": default_lang,
            "languages": story_languages(story),
            "scene_count": len(story.get("scenes") or []),
            "created_at": control.get("created_at"),
            "updated_at": control.get("updated_at"),
            "story_path": f"{project_id}/{STORY_FILENAME}",
            "used_assets_path": f"{project_id}/{USED_ASSETS_FILENAME}",
            **{key: episode[key] for key in EPISODE_META_FIELDS},
            "status_label": EPISODE_STATUS_LABELS.get(episode["status"], episode["status"]),
            "step_label": EPISODE_STEP_LABELS.get(episode["step"], ""),
            "is_blocked": episode["status"] == "blocked",
        }

    def _detail(self, project_id: str, story: Mapping[str, Any]) -> dict[str, Any]:
        detail = self._summary(project_id, story)
        detail.update(
            {
                "scenes": list(story.get("scenes") or []),
                "bgm": story.get("bgm"),
                "meta": story.get("meta") or {},
                "episode": episode_meta(story),
                "scene_ids": [scene.get("id") for scene in story.get("scenes") or []],
                "title_text": resolve_text(story.get("title"), detail["default_lang"], project_id),
                "render_layout": story_render_layout(story),
            }
        )
        return detail


def episode_patch_from(payload: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """본문에서 편 메타 수정 값만 뽑는다(최상위 필드가 ``episode`` 객체보다 우선).

    웹 UI 가 프로젝트 전체를 PUT 하면서 ``status``/``step`` 을 같이 보내는 경우와
    ``{"episode": {...}}`` 로 보내는 경우를 모두 같은 규칙으로 받기 위해 쓴다.
    """
    if not isinstance(payload, Mapping):
        return None
    flat = {key: payload[key] for key in EPISODE_META_FIELDS if key in payload}
    nested = payload.get(EPISODE_META_KEY)
    if isinstance(nested, Mapping):
        return {**nested, **flat}
    return flat or None


def _merge_localized(base: Any, patch: Any) -> dict[str, str]:
    """기존 다국어 텍스트에 새 문장을 언어 단위로 덮어쓴다."""
    merged: dict[str, str] = {}
    if isinstance(base, Mapping):
        merged.update({normalize_lang(k): str(v) for k, v in base.items() if v is not None})
    elif isinstance(base, str) and base.strip():
        merged[""] = base.strip()
    if isinstance(patch, Mapping):
        for key, value in patch.items():
            if value is None:
                continue
            merged[normalize_lang(key)] = str(value)
    elif isinstance(patch, str) and patch.strip():
        merged[""] = patch.strip()
    return merged


def _merge_dict(base: Any, patch: Any) -> dict[str, Any]:
    merged: dict[str, Any] = dict(base) if isinstance(base, Mapping) else {}
    if isinstance(patch, Mapping):
        merged.update(patch)
    return merged


# ---------------------------------------------------------------------------
# 소재 파일 경로·항목 (assets/ 폴더)
# ---------------------------------------------------------------------------
_ASSET_NAME_RE = re.compile(r"[^A-Za-z0-9._\-가-힣]+")


def _safe_asset_filename(raw: str) -> str:
    """업로드 파일 이름을 안전하게 만든다(경로 문자·제어문자 제거, 최대 120자)."""
    name = Path(str(raw or "")).name.strip().replace("\\", "-").replace("/", "-")
    name = _ASSET_NAME_RE.sub("-", name)
    name = re.sub(r"-{2,}", "-", name).strip("-_.")
    if not name:
        raise StoryValidationError("소재 파일 이름이 비어 있습니다.")
    stem, suffix = Path(name).stem, Path(name).suffix
    if not suffix:
        raise StoryValidationError("소재 파일에는 확장자가 필요합니다(예: .mp4/.jpg).")
    stem = stem[: max(1, 120 - len(suffix))]
    return f"{stem}{suffix.lower()}"


def _safe_asset_path(base: Path, relative: str, *, must_exist: bool = True) -> Path | None:
    """``base`` 안으로 한정한 경로. 밖으로 나가거나 없으면 ``None``(없으면 거부)."""
    text = str(relative or "").strip().replace("\\", "/")
    if not text:
        return None
    candidate = Path(text)
    if candidate.is_absolute():
        candidate = Path(candidate.name)  # 절대 경로는 파일 이름만 받는다
    resolved = (base / candidate).resolve()
    try:
        resolved.relative_to(base.resolve())
    except ValueError:
        return None
    if must_exist and not resolved.exists():
        return None
    return resolved


def _asset_kind(suffix: str) -> str:
    if suffix in ASSET_IMAGE_SUFFIXES:
        return "image"
    if suffix in ASSET_VIDEO_SUFFIXES:
        return "video"
    if suffix in ASSET_AUDIO_SUFFIXES:
        return "audio"
    return "file"


def _asset_entry(project_id: str, base: Path, path: Path) -> dict[str, Any] | None:
    """소재 파일 하나를 UI·씬 ``asset`` 이 쓸 수 있는 항목으로 만든다.

    ``asset_path`` 는 렌더러(``clip_kenburns`` 등)가 바로 읽는 **절대 경로**이고,
    ``path`` 는 프로젝트 기준 상대 경로(``assets/x.mp4``), ``url`` 은 미리보기용 API 경로다.
    """
    suffix = path.suffix.lower()
    kind = _asset_kind(suffix)
    if kind == "file":
        return None
    try:
        stat = path.stat()
        relative = path.relative_to(base).as_posix()
    except (OSError, ValueError):
        return None
    return {
        "name": path.name,
        "kind": kind,
        "path": f"{ASSETS_DIRNAME}/{relative}",
        "asset_path": str(path.resolve()),
        "url": f"/api/projects/{project_id}/assets/file?path={quote(relative)}",
        "bytes": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
    }
