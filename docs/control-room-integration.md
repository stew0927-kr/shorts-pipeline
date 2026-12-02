# 관제실(control-room) 연동 가이드 — 🎬 쇼츠

쇼츠 파이프라인을 웹 UI 와 개인 에이전트 관제실에 붙이는 방법을 정리한다.
이 문서 하나로 (1) API 서버 띄우기, (2) 프로젝트 데이터 규격, (3) MCP 브릿지 등록,
(4) 관제실 사이드바 `🎬 쇼츠` 연결, (5) `결정` 탭 컨펌 플로우까지 따라갈 수 있다.

---

## 0. 구성

```
웹 UI / 관제실(🎬 쇼츠)                에이전트(Hermes)
        │  HTTP                            │  MCP(stdio) 또는 HTTP
        ▼                                  ▼
┌────────────────────────────────────────────────────┐
│ src/server/app.py  (FastAPI, 경량)                  │
│   /api/health · /api/projects · /api/jobs (25개)    │
│   src/server/store.py   projects/{id}/story.json    │
│   src/server/jobs.py    렌더 잡 큐(백그라운드 스레드) │
│   src/mcp_bridge/tools.py  도구 7종 + 백엔드 선택    │
└────────────────────────────────────────────────────┘
        │  import (있으면)
        ▼
src/pipeline.py  StoryScript + Profile + lang -> output_{lang}.mp4
```

핵심 원칙 두 가지.

1. **`projects/{id}/story.json` 이 단일 진실 공급원**이다. 웹 UI 저장, 에이전트 수정, 렌더 입력이
   모두 이 파일 하나를 본다. 파이프라인의 `StoryScript` 규격 그대로라서 손으로 만든 대본도
   `python -m src.cli build --script projects/{id}/story.json` 으로 바로 빌드된다.
2. **파이프라인이 없으면 렌더를 성공한 척하지 않는다.** `src/pipeline.py` 가 없는 브랜치에서는
   렌더 잡이 `unavailable` 로 마감하고 이유를 `message` 에 담는다(영상 파일 없음).

### 이 PR 이 추가하는 파일

| 경로 | 역할 |
| --- | --- |
| `src/server/app.py` | FastAPI 앱(엔드포인트, CORS, 오류 매핑) |
| `src/server/store.py` | 파일 기반 JSON 프로젝트 저장소(원자적 쓰기, 타임스탬프) |
| `src/server/schema.py` | `story.json` 정규화·검증(씬 id 자동 부여, 다국어 통일) |
| `src/server/jobs.py` | 렌더 잡 등록/진행률/상태, 파이프라인 어댑터 |
| `src/server/__init__.py` | 패키지(지연 import 로 FastAPI 없이도 store/jobs 사용) |
| `src/mcp_bridge/tools.py` | MCP 도구 명세 7종 + 로컬/HTTP 백엔드 |
| `src/mcp_bridge/server.py` | stdio MCP 서버(JSON-RPC 2.0) |
| `src/mcp_bridge/__main__.py` | `python -m src.mcp_bridge` |
| `tests/test_server_smoke.py` | 서버·브릿지·stdio 스모크 테스트 14개 |
| `requirements-server.txt` | fastapi·uvicorn·pydantic·httpx·pyyaml·pytest (파이프라인 의존성과 분리) |

기존 파이프라인 파일(`src/pipeline.py`, `src/models.py`, `requirements.txt`)은 건드리지 않는다.

---

## 1. 실행

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-server.txt          # 서버/브릿지
pip install -r requirements.txt                 # (선택) 실제 렌더까지 할 때

uvicorn src.server.app:app --host 127.0.0.1 --port 8000
curl -s http://127.0.0.1:8000/api/health
# {"status":"ok","service":"shorts-pipeline"}
```

* 저장소 **루트에서** 실행한다(`src.server` 가 보이도록). 저장소 밖에서 띄우면 `PYTHONPATH` 를 준다.
* 자동 리로드가 필요하면 `--reload`.
* API 문서(OpenAPI)는 `http://127.0.0.1:8000/docs`.

### 환경변수

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `SHORTS_PROJECTS_DIR` | `<저장소>/projects` | 프로젝트 폴더 위치. 테스트/여러 인스턴스 분리에 사용 |
| `SHORTS_CORS_ALLOW_ORIGINS` | `*` | 쉼표 구분. 웹 UI 개발 서버만 허용하려면 `http://localhost:5173` |
| `SHORTS_RENDER_MODE` | `auto` | `auto`: 파이프라인 있으면 실제 렌더, 없으면 모의 / `pipeline`: 항상 실제(없으면 실패) / `mock`: 항상 모의 |
| `SHORTS_API_BASE_URL` | (없음) | MCP 브릿지가 이 주소의 서버에 HTTP 로 붙는다. 없으면 로컬 저장소 직접 사용 |

---

## 2. 데이터 규격 — `projects/{id}/story.json`

```json
{
  "slug": "myth-zeus-birth-of-athena",
  "title": { "ko": "제우스의 머리에서 태어난 여신", "en": "The Goddess Born from Zeus's Head" },
  "default_lang": "ko",
  "scenes": [
    {
      "id": "scene_01",
      "heading": { "ko": "예언", "en": "The Prophecy" },
      "narration": { "ko": "밤이 올림포스를 덮었다…", "en": "Night fell over Olympus…" },
      "visual": { "ko": "2.5D 종이 디오라마…" },
      "duration_hint_s": 8.0,
      "mood": "night",
      "transition": "fade"
    }
  ],
  "meta": {
    "series": "그리스로마 신화",
    "control_room": {
      "project_id": "myth-zeus-birth-of-athena",
      "created_at": "2026-11-29T03:48:02Z",
      "updated_at": "2026-11-29T04:10:11Z"
    }
  }
}
```

저장할 때 서버가 자동으로 정리하는 것(`src/server/schema.py`).

* 다국어 텍스트는 항상 `{언어: 문장}`. 문자열로 보내면 기본 언어 문장으로 바뀐다.
* `id` 없는 씬은 `scene_01`, `scene_02` … 를 붙인다. 중복 id 는 400.
* 기본 언어 문장이 빠진 씬은 가진 문장 중 첫 번째로 채운다(파이프라인이 거부하지 않게).
* `scenes` 는 최소 1개, `narration` 은 필수. 문장 4,000자 초과는 400.
* 모르는 씬 키(확장 필드)는 지우지 않고 그대로 보존한다.
* `meta.control_room` 은 서버가 관리하는 타임스탬프 자리다. 파이프라인의 `StoryScript` 는 `meta` 를
  그대로 통과시키므로 왕복해도 사라지지 않는다.
* `projects/` 를 git 에 넣을지는 선택이다. 대본을 버전 관리하려면 넣고, 산출물(`build/`, `output/`)은
  `.gitignore` 로 뺀다.

---

## 3. HTTP API

| 메서드 | 경로 | 설명 | 성공 |
| --- | --- | --- | --- |
| GET | `/api/health` | 상태 바용. 본문은 정확히 `{"status":"ok","service":"shorts-pipeline"}` | 200 |
| GET | `/api/meta` | 버전·프로젝트 경로·파이프라인 유무·렌더 모드 | 200 |
| GET | `/api/projects` | 목록(최신 수정순, `status=`·`profile=` 필터) | 200 |
| POST | `/api/projects` | 생성(`episode` 로 편 상태·프로필 지정) | 201 |
| GET | `/api/projects/{id}` | 상세(씬 포함) | 200 |
| PUT | `/api/projects/{id}` | 부분 수정(넘긴 필드만) | 200 |
| DELETE | `/api/projects/{id}` | 폴더째 삭제 | 204 |
| PUT | `/api/projects/{id}/scenes/{scene_id}` | 씬 하나만 수정(언어 단위 병합). 스튜디오 ③ 대본 저장·② 소재 연결이 쓴다 | 200 |
| PUT | `/api/projects/{id}/episode` | 편 상태·단계·프로필만 수정(대본은 그대로) | 200 |
| GET | `/api/projects/{id}/assets/used` | 이미 쓴 소재 목록 | 200 |
| POST | `/api/projects/{id}/assets/used` | 이미 쓴 소재 등록(중복 키는 처음 것만) | 201 |
| POST | `/api/projects/{id}/assets/filter` | 후보 소재를 새것/쓴것으로 나눔(기록 안 함) | 200 |
| GET | `/api/projects/{id}/assets` | 편 `assets/` 폴더의 소재 파일 목록(`dir=` 하위 폴더) | 200 |
| POST | `/api/projects/{id}/assets/{name}` | 소재 파일 업로드(본문 = 파일 바이트) | 201 |
| GET | `/api/projects/{id}/assets/file` | 소재 파일 내용(미리보기, `?path=`) | 200 |
| POST | `/api/projects/{id}/tts-sync` | 문장별 TTS 재합성 + 타임코드(대본은 안 바꿈) | 200 |
| POST | `/api/projects/{id}/tts-sync/jobs` | 같은 계산을 잡으로 등록(즉시 `job_id`, 결과는 `GET /api/jobs/{id}` 의 `result`) | 202 |
| POST | `/api/projects/{id}/plan` | 대본 기획 — 계획서(5~6컷)를 만들고 대본 반영(`apply=false` 면 미리보기) | 200 |
| POST | `/api/projects/{id}/hook-chips` | 첫 문장 후킹 후보 3개 | 200 |
| GET | `/api/profiles` | 프로필 목록(선택 드롭다운) | 200 |
| POST | `/api/projects/{id}/render` | 렌더 잡 등록. `profile` 생략 시 편 프로필. `scene_ids[]` 면 그 컷만(부분 렌더) | 202 |
| GET | `/api/jobs/{job_id}` | 잡 진행률 | 200 |
| DELETE | `/api/jobs/{job_id}` | 렌더 잡 취소(대기 → 즉시 `cancelled`, 실행 중 → 다음 단계에서 중단) | 200 |
| POST | `/api/jobs/{job_id}/cancel` | 위와 같은 취소(DELETE 를 못 쓰는 클라이언트용 별칭) | 200 |
| GET | `/api/jobs?project_id=&limit=&kind=` | 잡 목록(최신순, `kind=render\|tts_sync`. 재시작 후에는 `projects/{id}/jobs/*.json` 이력) | 200 |

렌더 잡이 실패하면(취소는 제외) 서버가 편을 `blocked` 로 바꾸고 `blocked_reason` 에 실패 종류(`[설정]`/`[엔진]`/`[렌더]`)와 사유를 남긴다. 홈의 "막힌 편" 배너는 `GET /api/projects?status=blocked` 로 잡는다. `SHORTS_AUTO_BLOCK=0` 이면 끈다(`done`/`trash` 는 건드리지 않음).

오류: `400` 규격 오류(`detail` 문자열), `404` 없는 프로젝트/씬/잡, `409` 같은 id 생성 시도.

### 예시

```bash
# 생성 — id 를 생략하면 제목에서 만든다(한글 제목이면 ASCII 조각 또는 shorts-xxxxxxxx)
curl -s -X POST http://127.0.0.1:8000/api/projects -H 'content-type: application/json' -d '{
  "id": "athena-birth",
  "title": {"ko": "아테나의 탄생", "en": "The Birth of Athena"},
  "scenes": [
    {"narration": "밤이 올림포스를 덮었다.", "heading": "예언", "duration_hint_s": 8},
    {"narration": "그는 메티스를 삼켰다.", "mood": "dusk"}
  ]
}'

# 씬 하나만 수정(넘긴 언어만 병합)
curl -s -X PUT http://127.0.0.1:8000/api/projects/athena-birth/scenes/scene_02 \
  -H 'content-type: application/json' -d '{"narration": {"en": "He swallowed her whole."}}'

# 렌더 등록 -> job_id
curl -s -X POST http://127.0.0.1:8000/api/projects/athena-birth/render \
  -H 'content-type: application/json' -d '{"profile": "myth_papercraft", "langs": ["ko", "en"]}'
# {"job_id":"job_57673e581ad1","project_id":"athena-birth","status":"queued","mode":"pipeline","poll_url":"/api/jobs/job_57673e581ad1"}

# 진행률
curl -s http://127.0.0.1:8000/api/jobs/job_57673e581ad1
```

### 응답 형태

프로젝트 상세(`GET /api/projects/{id}`)는 대본 + 목록 정보를 합친 형태다.

```json
{
  "id": "athena-birth",
  "slug": "아테나의-탄생",
  "title": {"ko": "아테나의 탄생", "en": "The Birth of Athena"},
  "display_title": "아테나의 탄생",
  "title_text": "아테나의 탄생",
  "default_lang": "ko",
  "languages": ["ko", "en"],
  "scenes": [ ... ],
  "scene_ids": ["scene_01", "scene_02"],
  "scene_count": 2,
  "bgm": null,
  "meta": { "control_room": { "created_at": "...", "updated_at": "..." } },
  "created_at": "2026-11-29T03:48:02Z",
  "updated_at": "2026-11-29T04:10:11Z",
  "story_path": "athena-birth/story.json"
}
```

목록은 같은 항목에서 `scenes`/`meta`/`scene_ids` 를 뺀 요약 + `count`.

### 렌더 잡 상태

| 상태 | 의미 | 관제실 표시 |
| --- | --- | --- |
| `queued` | 대기열 등록 | 회색 "대기" |
| `running` | 진행 중(`progress` 0~100, `message` 는 마지막 로그) | 진행 바 |
| `succeeded` | 산출물 있음. `outputs[]` 에 언어별 경로·길이 | 재생/다운로드 링크 |
| `failed` | 예외. `error`, `traceback` 확인 | 빨간 "실패" + 접기 |
| `unavailable` | 파이프라인 없음(모의). **영상 파일 없음** | 주황 "렌더 불가" + 안내 |

* `mode` 가 `pipeline` 이면 실제 렌더, `mock` 이면 모의다. `unavailable` 은 항상 `mock`.
* 잡은 프로세스 메모리에 있다. 서버를 재시작하면 목록에서 사라진다(산출물 파일은 남는다).
* 진행률 폴링은 1~2초 간격을 권장한다. `progress` 는 파이프라인 로그를 세어 어림한 값이다.
* 동시 렌더 개수 제한은 아직 없다(스레드당 ffmpeg/렌더). 무거우니 UI 에서는 한 번에 1~2개만.
* `dry_run: true` 는 타임라인만 계산한다. 이때 `succeeded` 지만 `outputs[].dry_run` 이 `true` 이고 mp4 는 없다.
* `scene_ids: ["scene_02", ...]` 는 **부분 렌더**다. 고른 컷만 TTS·렌더하고 파일명이
  `output_ko_partial_scene_02.mp4` 처럼 바뀌어 전체 산출물을 덮지 않는다(`outputs[].partial`, `outputs[].scene_ids`).
  없는 씬 id 는 400 이고, 결과 `warnings` 에 `부분 렌더: 2/6컷…` 이 남는다.

---

## 4. MCP 브릿지

에이전트(Hermes/관제실)는 아래 **도구 7개**로 쇼츠를 다룬다. 명세는 `src/mcp_bridge/tools.py` 의 `TOOLS`.

| 도구 | 필수 입력 | 하는 일 |
| --- | --- | --- |
| `shorts_create_project` | `title`, `scenes` | 프로젝트 생성 → `project`(상세) 반환 |
| `shorts_update_scene` | `project_id`, `scene_id` (+바꿀 필드) | 씬 부분 수정 → `scene`, `project` |
| `shorts_render_video` | `project_id` (+`profile`, `langs`, `dry_run`, `stills_only`, `scene_ids`, `mode`) | 잡 등록 → `job`, `poll_url` |
| `shorts_get_status` | `job_id` 또는 `project_id` | 잡 진행률 / 프로젝트 + 최신 잡 |
| `shorts_plan_script` | `project_id` (+`topic`, `palette`, `scenes`, `duration_s`, `languages`, `seed`, `apply`) | 주제로 대본 기획 → 계획서 + (기본) 대본 교체 |
| `shorts_hook_chips` | `project_id` (+`topic`, `tone`, `count`, `candidates`) | ③ 첫 문장 후킹 후보(대본은 안 바꿈) |
| `shorts_tts_sync` | `project_id` (+`lang`, `inner`, `force`, `sentences`, `async`) | 문장별 타임코드(바뀐 문장만 재합성). `async=true` 면 잡 `job_id` |

### 등록(stdio MCP)

```json
{
  "mcpServers": {
    "shorts": {
      "command": "python",
      "args": ["-m", "src.mcp_bridge"],
      "cwd": "/path/to/shorts-pipeline",
      "env": { "SHORTS_PROJECTS_DIR": "/path/to/shorts-pipeline/projects" }
    }
  }
}
```

* `cwd` 는 저장소 루트(또는 `PYTHONPATH` 지정). 도구 목록만 확인하려면 `python -m src.mcp_bridge --list`.
* 지원 메서드: `initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`.
  프로토콜 메시지는 stdout, 로그는 stderr 로만 나간다.
* 이미 API 서버를 띄워 두었다면 `env` 에 `SHORTS_API_BASE_URL=http://127.0.0.1:8000` 만 주면
  브릿지가 HTTP 로 붙는다(같은 저장소를 양쪽에서 동시에 고치지 않도록 한쪽만 쓴다).

### 반환 형식

MCP 표준대로 `content[0].text` 에 사람이 읽을 JSON, `structuredContent` 에 같은 dict, 실패는 `isError: true`.

```json
{
  "ok": true,
  "backend": "local",
  "project": { "id": "athena-birth", "scene_count": 2, "...": "..." },
  "message": "프로젝트 'athena-birth' 를 만들었습니다(2장면)."
}
```

### 에이전트 작업 순서(권장)

1. `shorts_get_status`(`project_id`)로 기존 프로젝트 확인 → 없으면 `shorts_create_project`.
2. 씬 대본을 다듬을 때마다 `shorts_update_scene`.
3. 사용자 승인(§6 결정 탭) 후 `shorts_render_video`.
4. `shorts_get_status`(`job_id`)를 폴링해 `progress`/`message` 를 그대로 보여준다.
5. `unavailable` 이면 "지금 브랜치에는 파이프라인이 없어 영상이 만들어지지 않았다"고 정확히 말한다.

---

## 5. 관제실 사이드바 `🎬 쇼츠` 연결

권장 최소 구성 3화면.

1. **상단 상태 바** — `GET /api/health` 를 5~10초마다 폴링.
   `status == "ok"` 이면 초록 점 + "shorts-pipeline", 연결 실패면 회색. `GET /api/meta` 로
   `pipeline_available` 을 함께 보여주면 "렌더 가능/모의"를 미리 알 수 있다.
2. **프로젝트 목록** — `GET /api/projects`.
   카드: `display_title`, `scene_count`, `languages`, `updated_at`. 정렬은 서버가 최신순으로 준다.
   클릭 → `GET /api/projects/{id}` 로 씬 목록을 열고, 저장은 `PUT /api/projects/{id}` 에
   `{"scenes": [...]}`(또는 씬 단위 `PUT .../scenes/{scene_id}`). `updated_at` 이 응답에 있으니
   "방금 저장됨" 표시에 쓴다.
3. **렌더 패널** — `POST /api/projects/{id}/render` → 받은 `job_id` 로 `GET /api/jobs/{job_id}` 폴링.
   `running` 이면 `progress`/`message` 를 그대로, `succeeded` 면 `outputs[].output_path`,
   `failed` 면 `error`, `unavailable` 이면 "파이프라인 없음" 안내 카드를 띄운다.

---

## 6. `결정` 탭 컨펌 플로우

렌더는 시간과 자원을 쓰고 결과물이 남는 행동이므로, 에이전트가 바로 실행하지 않고
**결정 카드로 올려 사용자가 승인한 뒤에만** `shorts_render_video` 를 호출한다.

### 카드 스키마(제안)

```json
{
  "kind": "shorts.render",
  "title": "아테나의 탄생 · 렌더할까요?",
  "summary": "2장면 · 프로필 myth_papercraft · 언어 ko, en · 예상 17초",
  "details": [
    {"label": "프로젝트", "value": "athena-birth"},
    {"label": "씬", "value": "scene_01 ~ scene_02 (2개)"},
    {"label": "최근 저장", "value": "2026-11-29T04:10:11Z"},
    {"label": "파이프라인", "value": "사용 가능"}
  ],
  "action": {
    "tool": "shorts_render_video",
    "arguments": {"project_id": "athena-birth", "profile": "myth_papercraft", "langs": ["ko", "en"]}
  },
  "risk": "low",
  "expires_at": "2026-11-29T05:00:00Z"
}
```

### 흐름

```
에이전트: 프로젝트/씬 확인 → GET /api/meta 로 pipeline_available 확인
        └─ 결정 카드 생성(위 스키마) → 관제실 '결정' 탭에 올림 (아직 렌더 안 함)
사용자 : 승인 / 수정 요청 / 거절
승인 시: action.tool + action.arguments 그대로 MCP 호출
        → job_id 획득 → 카드 상태 갱신(진행률) → succeeded 면 산출물 링크, unavailable/failed 면 사유
```

승인 후 처리 예시(에이전트 측 의사 코드).

```python
decision = wait_for_decision()          # 관제실 '결정' 탭 응답
if decision.approved:
    result = call_tool(decision.action["tool"], decision.action["arguments"])
    job_id = result["structuredContent"]["job"]["job_id"]
    while True:
        job = call_tool("shorts_get_status", {"job_id": job_id})["structuredContent"]["job"]
        update_card(job)                # progress / message
        if job["status"] in ("succeeded", "failed", "unavailable"):
            break
        sleep(1.5)
```

규칙.

* `pipeline_available == false` 면 결정 카드에 "지금은 모의 상태로만 등록됩니다"를 미리 적는다.
  (`mode: "mock"` 으로 호출하면 렌더 대기 없이 즉시 `unavailable` 로 끝난다.)
* 승인된 인자(`profile`, `langs`)를 임의로 바꾸지 않는다. 바꿔야 하면 새 카드를 올린다.
* `expires_at` 이 지난 결정은 실행하지 않는다.
* 사용자가 거절하면 카드만 닫고 프로젝트는 그대로 둔다(파일 변경 없음).

---

## 7. 보안 · 운영

* **인증이 없다.** `127.0.0.1` 에만 바인딩하고, 외부에 열어야 하면 리버스 프록시 인증을 앞에 둔다.
  공인 IP 에 그대로 띄우면 누구나 프로젝트를 읽고 지울 수 있다.
* `SHORTS_CORS_ALLOW_ORIGINS` 를 실제 웹 UI 주소로 좁힌다(기본 `*` 는 개발용).
* `PROJECTS_DIR` 는 저장소 안이든 밖이든 되지만, 여러 서버/브릿지가 **같은 폴더를 동시에** 쓰면
  마지막 저장이 이긴다(파일 단위 원자적 쓰기만 보장). 서버 하나를 정본으로 두고 나머지는 HTTP 로 붙인다.
* `DELETE /api/projects/{id}` 는 폴더를 통째로 지운다. UI 에서는 확인 단계를 둔다.
* 잡 상태는 `projects/{id}/jobs/{job_id}.json` 에 남는다(재시작 후에도 `GET /api/jobs` 로 완료/실패
  이력 확인). 동시 렌더는 `SHORTS_RENDER_WORKERS`(기본 2)로 제한되고, 작업 폴더는 잡마다
  `projects/{id}/build/{job_id}` 로 분리된다.
* 렌더 산출물 경로: `projects/{id}/build/{job_id}`(중간물), `projects/{id}/output`(mp4).
  빌드가 실패하면 그 잡의 중간물은 정리되고(`BuildOptions.clean_on_failure` 기본 on), 취소된 잡의 작업 폴더도 지운다.
  `SHORTS_KEEP_WORK=0` 이면 성공한 잡도 중간물을 남기지 않는다.

---

## 8. 트러블슈팅

| 증상 | 원인 / 해결 |
| --- | --- |
| `ModuleNotFoundError: No module named 'src.server'` | 저장소 루트가 아닌 곳에서 실행. `cd` 후 실행하거나 `PYTHONPATH=<저장소>` |
| 렌더가 늘 `unavailable` | 이 브랜치/체크아웃에 `src/pipeline.py` 가 없다. 파이프라인 브랜치에서 띄우거나 병합 후 재시작. `GET /api/meta` 의 `pipeline_available` 확인 |
| 렌더가 `failed` — `ffmpeg` | 실제 렌더는 ffmpeg 가 필요하다. 설치하거나 `dry_run: true` 로 타임라인만 확인 |
| `400 scenes 배열이 필요합니다` | 씬 0개. 최소 1개, 각 씬에 `narration` 필요 |
| `409 이미 있는 프로젝트 id` | `id` 를 명시했는데 이미 존재. 다른 id 를 쓰거나 `PUT` 으로 수정 |
| `404 씬을 찾을 수 없습니다` | 응답 `detail.scene_ids` 에 실제 id 목록이 있다 |
| 브릿지가 `API 서버에 연결하지 못했습니다` | `SHORTS_API_BASE_URL` 오타/서버 미기동. 또는 그 변수를 지워 로컬 모드로 |
| MCP 클라이언트가 도구를 못 봄 | `cwd`/`PYTHONPATH` 확인, `python -m src.mcp_bridge --list` 로 7개가 나오는지 확인 |
| 웹 UI 에서 CORS 오류 | `SHORTS_CORS_ALLOW_ORIGINS` 에 UI 주소 추가 후 재시작 |

---

## 9. 다음 단계(로드맵)

* 인증(로컬 토큰) + 감사 로그, 잡 상태 파일 영속화(`projects/{id}/jobs/*.json`).
* 진행률 SSE/WebSocket(`GET /api/jobs/{id}/events`)로 폴링 제거.
* 씬 순서 변경·복제 API, 씬 단위 미리보기 렌더(`stills_only` 부분 렌더).
* 파이프라인과 `projects/` 를 `src.cli` 에서도 직접 다루는 명령(`cli project list`).
