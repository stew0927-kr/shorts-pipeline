# ROADMAP — 전수 감사 후속 수정 계획

2026-12-01 전수 감사에서 나온 **P0 5건 · P1 9건 · P2 8건** 을 우선순위대로 하나씩 고치는
작업 목록입니다. 감사 보고서 전문(증상·재현·근거 라인)은 저장소 밖 워크스페이스의
`shorts-pipeline-전수감사-2026-12-01.md` 에 있고, 이 문서는 **무엇을 어떤 순서로, 무엇을
확인하면 끝인지**만 담습니다.

| 항목 | 값 |
|---|---|
| 감사 기준 커밋 | `26d4552` (main, 2026-12-01) |
| 감사 시점 테스트 | `182 passed` (skip 없음) · 커버리지 79% |
| 감사 시점 미해결 | P0 5 · P1 9 · P2 8 |
| 현재 진행(2026-12-02) | **P0 5/5 · P1 9/9 · P2 8/8** — PR #9~#28 병합 · `252 passed` · GitHub Actions(py3.10/3.12) 통과 |

## 작업 규칙 (모든 항목 공통)

1. 항목마다 `main` 에서 **별도 브랜치**를 만들고, 그 브랜치에서 구현 + 테스트를 같이 쓴다.
2. 아래 **공통 완료 기준**을 모두 통과한 뒤 PR 을 열고, 셀프 리뷰(diff 읽기) 후
   `gh pr merge --squash --delete-branch` 로 병합한다.
3. 병합 직후 `main` 에서 이 문서의 해당 체크박스를 `[x]` 로 바꾸고 **PR 번호와 병합 커밋**을
   옆에 적어 커밋·푸시한 다음, 바로 다음 항목으로 넘어간다.
4. 클로드 코드(`claude`)는 쓰지 않는다 — 코드·테스트는 직접 작성한다(저장소 운영 규칙).

### 공통 완료 기준 (병합된 8개 항목 모두 이 기준을 통과했다)

- [x] `python -m pytest -q` **전체 통과**(기존 182 + 새 테스트, skip 0) — 현재 **207 passed**
- [x] 새/바뀐 동작에 대한 **회귀 테스트**가 실패 → 수정 → 통과를 실제로 거쳤다
- [x] `git diff main` 셀프 리뷰: 비밀키·토큰·개인정보(전화번호·집 주소·실명 계정) **0건**
- [x] 공개 계약(`src/models.py`)을 바꿨으면 `docs/ARCHITECTURE.md` 와 서버 미러
      (`src/server/schema.py`)를 함께 고쳤고 경계 테스트가 통과한다
- [x] 사용자/에이전트가 보는 동작이 바뀌면 `docs/` 또는 `README.md` 에 한 줄 이상 반영

### 검증 명령 모음

```bash
python -m pytest -q                                   # 전체(공통)
python -m pytest tests/test_architecture_boundaries.py -q   # 계약/경계
python -m pytest tests/test_episode_api.py -q          # 편·소재·tts-sync API
python -m pytest tests/test_server_smoke.py -q         # 서버·잡·MCP 로컬 백엔드
python -m pytest tests/test_pipeline_smoke.py -q       # 실제 FFmpeg 렌더
python -m pytest tests/test_cached_sentence_tts.py -q  # 문장 캐시 TTS
python -m pytest tests/test_phase3_offline_render.py -q # 자막 위치·원어 블러·모션
python -m src.cli build --script examples/myth_zeus_sample.json --profile myth_papercraft --dry-run
```

---

## P0 — 실전 투입 전 반드시 (5건)

- [x] **P0-3** 렌더 API 기본 프로필이 프로젝트 프로필(`episode.profile`)을 무시한다 — PR #9 · `58f8211`
  - 대상: `src/server/app.py`의 `RenderIn.profile`, `src/server/jobs.py`의 `RenderOptions`,
        `src/mcp_bridge/tools.py`의 `shorts_render_video` 스키마
  - 증상: `meta.control_room.episode.profile = product_promo` 인 프로젝트에 `profile` 을
          생략하고 `POST /render` 하면 `default` 프로필로 렌더된다(관제실·에이전트 경로).
  - 개선: 요청에 `profile` 이 없으면 `episode.profile` → 없으면 `"default"` 로 해석.
          MCP 스키마의 `"default": "default"` 기본값을 없애고 설명으로 대체.
  - 완료 기준: 생략 시 `job.request.profile` 이 프로젝트 프로필과 같고, 명시하면 그 값이 이기며,
              프로필이 아예 없는 예전 대본은 `"default"` 로 동작한다(테스트 3개).
  - 검증: `python -m pytest tests/test_episode_api.py -q -k profile`
- [x] **P1-5** `requirements-server.txt` 에 `PyYAML` 누락 (`/api/profiles`·`/api/tts-sync` 503) — PR #10 · `3d253b2`
  - 대상: `requirements-server.txt`, `src/profile.py`(`import yaml`)
  - 완료 기준: 서버 요구사항만 설치한 환경을 흉내 내도 `/api/profiles` 가 200 이고,
              Pillow 는 렌더 전용임이 파일 주석으로 드러난다.
  - 검증: `python -m pytest tests/test_server_smoke.py -q -k profile` + `pip install -r requirements-server.txt` 확인
- [x] **P1-7** 렌더러 선택이 프로필 `visual_renderer` 를 무시한다 — PR #10 · `3d253b2`
  - 대상: `src/pipeline.py`(`create_renderer(profile.renderer.name, …)`), `src/profile.py`의 `renderer_name`
  - 완료 기준: `visual_renderer` 가 있으면 그 이름으로 렌더러를 만들고, `renderer.name` 과
              다르면 `warnings` 에 한 줄 남는다(테스트 2개).
  - 검증: `python -m pytest tests/test_pipeline_smoke.py -q -k renderer`
- [x] **P1-8** `bgm` 경로가 없으면 조용히 BGM 없이 렌더된다 — PR #10 · `3d253b2`
  - 대상: `src/pipeline.py`(`_resolve_relative`, 대본 `bgm` 해석), `src/cli.py`(`--bgm`)
  - 완료 기준: 대본·CLI 어느 경로든 없는 BGM 파일은 `warnings` 에
              `"BGM 파일을 찾지 못해 넣지 않았습니다: <경로>"` 를 남기고, CLI 는 렌더 전에 알려 준다(테스트 2개).
  - 검증: `python -m pytest tests/test_pipeline_smoke.py -q -k bgm`
- [x] **P0-5** `tts-sync` 타임라인이 실제 렌더 길이와 다르다(head/tail 패딩 누락) — PR #11 · `c97e6c4`
  - 대상: `src/providers/tts/cached_sentence_tts.py`(`synthesize_timeline`), `src/models.py`(`SceneTiming`),
          `src/server/tts_sync.py`, `ui/studio.js`(③ 타임코드표·④ 컷 길이)
  - 증상: 같은 편(2씬)에서 `tts-sync total_duration_s = 4.453s`, 실제 렌더 `5.203s`.
          장면마다 프로필의 `head_padding_s`/`tail_padding_s` 가 빠져 있다.
  - 완료 기준: `SceneTiming` 이 head/tail 패딩과 렌더 길이를 들고, `total_duration_s` 가
              `pipeline.build_language` 의 `duration = head + 발화 + tail(≥힌트)` 와 같아진다(테스트 2개).
  - 검증: `python -m pytest tests/test_cached_sentence_tts.py tests/test_episode_api.py -q -k "timeline or tts_sync"`
- [x] **P0-1** 스튜디오 ③ 문장 편집이 저장되지도, 렌더에 들어가지도 않는다 — PR #12 · `e54f7c3`
  - 대상: `ui/studio.js`(`#lineList` input 핸들러, `sentencesPayload`, `syncTts`),
          `src/server/app.py`(`RenderIn`), `src/server/jobs.py`, `src/pipeline.py`
  - 증상: 문장을 고치고 새로고침하면 원문으로 돌아가고, 렌더는 옛 `narration` 을 다시 합성한다.
  - 완료 기준: (a) 편집이 디바운스로 `scenes[].narration` 에 저장되고(새로고침 후 유지),
              (b) 렌더 요청이 나눈 문장을 실어 보내면 그 문장으로 합성·자막이 나온다(테스트 3개).
  - 검증: `python -m pytest tests/test_episode_api.py -q -k "narration or sentences"`
- [x] **P0-2** 스튜디오 ② 소재 "쓰기"가 `scenes[].asset` 을 붙이지 않는다 — PR #13 · `02077f5`
  - 대상: `ui/studio.js`(`DEMO_ASSETS`, `markAssetUsed`, ② 클릭 핸들러), `src/server/app.py`
  - 증상: "쓰기"는 사용 기록만 남기고 씬 소재는 그대로다 → 판촉 프로필이 항상 카드로 폴백.
  - 완료 기준: 소재를 쓰면 `scenes[].asset` 이 저장되고, 미리보기가 실제 소재(이미지/영상)를
              보여 주며, 소재 목록을 서버(`GET …/assets?dir=`)에서 받아 올 수 있다(테스트 3개).
  - 검증: `python -m pytest tests/test_episode_api.py -q -k asset`
- [x] **P0-4** 동시 렌더가 같은 작업 폴더를 덮어쓰고, 취소·타임아웃이 없다 — PR #15 · `c244f4a`
  - 대상: `src/server/jobs.py`(무제한 스레드, `build/` 고정), `src/composer/ffmpeg_composer.py`(고정 파일명),
          `src/providers/renderer/papercraft_adapter.py`(timeout 없음)
  - 완료 기준: 동시 렌더가 서로 다른 작업 폴더를 쓰고, `DELETE /api/jobs/{id}` 가 대기/실행 잡을
              취소하며, 외부 실행에 timeout 이 걸린다(테스트 3개).
  - 검증: `python -m pytest tests/test_server_smoke.py -q -k "job or cancel"`

---

## P1 — 품질·안정성·자동화 효율 (9건)

- [x] **P1-1** `cached_sentence` TTS 가 단어 타임스탬프를 버린다 — PR #17 · `631d57e`
  - 대상: `src/providers/tts/cached_sentence_tts.py`, `src/models.py`(`SentenceTiming`)
  - 완료 기준: 캐시 경로에서도 `SentenceTiming.words` 가 채워져 자막이 글자 수 비례로 떨어지지 않는다(테스트 2개).
  - 검증: `python -m pytest tests/test_cached_sentence_tts.py -q -k words`
- [x] **P1-2** 서버 잡의 실제 렌더 실행 경로(`_render_with_pipeline`)가 테스트로 검증되지 않는다 — PR #16 · `10f0e4f`
  - 대상: `src/server/jobs.py`, `tests/`
  - 완료 기준: `tmp_path` 프로젝트 + 축소 프로필 + `silent` TTS 로 잡이 `succeeded` 될 때까지 폴링하는
              테스트가 있다(실측 5초 안팎).
  - 검증: `python -m pytest tests/test_server_smoke.py -q -k pipeline_render`
- [x] **P1-3** 실패가 편 상태("막힘")로 이어지지 않는다 — PR #16 · `10f0e4f`
  - 대상: `src/server/jobs.py`, `src/server/store.py`
  - 완료 기준: 사람이 풀어야 하는 실패(엔진/렌더/설정)면 `episode.status=blocked` +
              `blocked_reason` 요약이 저장되고, 홈의 "막힌 편" 배너에 잡힌다(테스트 2개).
  - 검증: `python -m pytest tests/test_episode_api.py -q -k block`
- [x] **P1-4** 재시도·임시파일 정리·디스크 관리 구멍 — PR #18 · `126edc3`
  - 대상: `src/pipeline.py`, `src/server/jobs.py`, `cached_sentence_tts.py`
  - 완료 기준: TTS 일시 오류에 지수 백오프 재시도, 실패 시 반쪽 산출물 정리, `tts_cache` 상한이
              설정으로 존재한다(테스트 3개).
  - 검증: `python -m pytest tests/test_cached_sentence_tts.py -q -k "retry or cache"`
- [x] **P1-6** 문서 불일치 — MCP 도구 "4종" vs 실제 6종, HTTP 표에 엔드포인트 누락 — PR #14 · `a6c4c6d`
  - 대상: `docs/control-room-integration.md`, `docs/ui-ux-spec.md`
  - 완료 기준: MCP 도구 **6종**으로 표기, HTTP 표가 실제 엔드포인트 전부(당시 18개)를 담는다.
  - 검증: `grep -c "^| \`" docs/control-room-integration.md` + `python -m pytest tests/test_architecture_boundaries.py -q`
- [x] **P1-9** 3줄이 되는 문장이 "2줄 + 고아 1줄"로 갈라진다 — PR #19 · `c99241e`
  - 대상: `src/subtitles.py`(`_split_units`, `wrap_cue_text`)
  - 완료 기준: 줄 수를 균등 배분해 마지막 한 단어만 0.7초 노출되는 큐가 생기지 않는다(순수 함수 테스트 2개).
  - 검증: `python -m pytest tests/test_pipeline_smoke.py -q -k cue`

---

## P2 — 확장·운영·외부 API (8건)

- [x] **P2-1** 외부 영상 생성 API 어댑터 인터페이스가 없다 (`render_still` 전제) — PR #21 · `3dfcbfe`
  - 대상: `src/providers/renderer/base.py`
  - 완료 기준: 장면 프롬프트 → 클립 계약(`VideoProvider`)과 레지스트리 자리가 문서·코드로 존재한다.
  - 검증: `python -m pytest tests/test_architecture_boundaries.py -q`
- [x] **P2-2** 대본 기획(planner)이 API·MCP·UI 에 없다 (CLI 전용) — PR #22 · `78d9ea9`
  - 대상: `src/planner/*`, `src/server/app.py`, `src/mcp_bridge/tools.py`, `ui/studio.js` ①
  - 완료 기준: `POST /api/projects/{id}/plan`(또는 `shorts_plan_script`)과 ①의 "AI로 대본 뽑기"가 동작한다.
  - 검증: `python -m pytest tests/test_planner_smoke.py tests/test_episode_api.py -q -k plan`
- [x] **P2-3** 계획서의 `palette`/`audio` 가 렌더에 반영되지 않는다 — PR #23 · `0871a94`
  - 대상: `src/planner/plan.py`, `src/models.py`
  - 완료 기준: 계획서 팔레트가 프로필로 승격되거나, 무시된다는 경고가 남는다.
  - 검증: `python -m pytest tests/test_planner_smoke.py -q`
- [x] **P2-4** 규칙 플래너 산문 품질(템플릿 접합) — PR #24 · `47f63f4`
  - 대상: `src/planner/templates.py`, `rule_planner.py`
  - 완료 기준: 납품 가능한 문장으로 다듬거나, LLM 플래너 필요성을 문서화한다.
  - 검증: `python -m src.planner "크툴루의 귀환" --out /tmp/plan.json`
- [x] **P2-5** `tts-sync` 동기 호출 (문장 많으면 HTTP 응답이 길어진다) — PR #25 · `492e566`
  - 대상: `src/server/app.py`, `src/server/tts_sync.py`
  - 완료 기준: 잡 큐 이동 또는 문장별 스트리밍(SSE) 중 하나가 있다.
  - 검증: `python -m pytest tests/test_episode_api.py -q -k tts_sync`
- [x] **P2-6** 부분 렌더·씬 단위 재렌더 없음 — PR #26 · `af1de51`
  - 대상: `src/server/jobs.py`, `RenderIn`
  - 완료 기준: `scene_ids[]` 로 일부 씬만 다시 렌더한다.
  - 검증: `python -m pytest tests/test_server_smoke.py -q -k scene_ids`
- [x] **P2-7** 배포·CI 부재 (`Dockerfile`, `.env.example`, `.github/workflows/test.yml`, 라이선스) — PR #27·#28 · `990bef2`·`bfceae7` · 워크플로 `4deffdd`
  - 대상: 저장소 루트
  - 완료 기준: 세 파일이 커밋되고 GitHub Actions 에서 `pytest` 가 돈다.
  - 검증: `gh run list -R stew0927-kr/shorts-pipeline --limit 3` → run 46835026724 **success**(Python 3.10·3.12)
  - 참고: 워크플로 파일은 GitHub App 에 `workflows` 권한이 없어 에이전트가 직접 커밋하지 못했고,
    사용자가 `.github/workflows/test.yml` 을 웹에서 추가했다(내용은 에이전트가 준비한 것과 동일). LICENSE = MIT(2026, stew0927-kr).
- [x] **P2-8** 옛 원격 브랜치·프로토타입 정리 — 2026-12-02 (커밋 없음 · 원격 ref 삭제)
  - 대상: 원격 4개(`feat/api-server`·`feat/script-planner`·`feat/studio-ui-foundation`·`feat/initial-pipeline`)
  - 완료 기준: main 에 병합 완료된 원격 브랜치만 지운다(`ui/prototype/` 은 디자인 출처로 유지).
  - 검증: `git ls-remote --heads origin` → `refs/heads/main` 만 남음
  - 확인: 4개 모두 `compare main...<branch>` = `ahead 0`(완전 병합, behind 60~61), 보호 브랜치 아님, 열린 PR 없음.
    사용자 삭제 승인 후 `gh api -X DELETE .../git/refs/heads/<branch>` 로 지웠다(`ui/prototype/` 유지).

---

## 그 밖에 작은 것 (기회 될 때)

- `subtitle_y = 1.0` 허용 → 자막 블록이 프레임 맨 아래에 붙는다(0.98 클램프 권장).
- MCP `shorts_render_video` 스키마에 `subtitle_y`/`blur_*`/`layout` 없음, `shorts_create_project` 에 `episode` 없음.
- `papercraft` 전제조건(Node·Playwright Chromium)이 README 5-2절에 없다.
- `requirements.txt` 의 `edge-tts>=6.1.12` 하한 — 7.x 로 올리는 편이 안전(6.x 미검증).

---

## 진행 기록

| 항목 | PR | 병합 커밋 | 날짜 | 메모 |
|---|---|---|---|---|
| (문서 등록) | — | `83275a4` | 2026-12-01 | 이 문서 최초 작성 |
| P0-3 렌더 기본 프로필 | #9 | `58f8211` | 2026-12-01 | 188 passed |
| P1-5·P1-7·P1-8 요구사항·렌더러·BGM | #10 | `3d253b2` | 2026-12-01 | 197 passed |
| P0-5 tts-sync 패딩 일치 | #11 | `c97e6c4` | 2026-12-01 | 201 passed |
| P0-1 ③ 문장 편집 저장·렌더 반영 | #12 | `e54f7c3` | 2026-12-01 | 203 passed |
| P0-2 ② 소재 → 씬 asset·업로드 | #13 | `02077f5` | 2026-12-01 | 206 passed |
| P1-6 문서 정정(도구 6종·엔드포인트 21개) | #14 | `a6c4c6d` | 2026-12-01 | 207 passed |
| P0-4 동시 렌더 격리·취소·타임아웃·잡 영속화 | #15 | `c244f4a` | 2026-12-02 | 212 passed |
| P1-2·P1-3 실제 렌더 경로 테스트 · 실패→막힘 | #16 | `10f0e4f` | 2026-12-02 | 216 passed |
| P1-1 cached_sentence 단어 타임스탬프 유지 | #17 | `631d57e` | 2026-12-02 | 219 passed |
| P1-4 TTS 재시도·실패 정리·tts_cache 상한 | #18 | `126edc3` | 2026-12-02 | 225 passed |
| P1-9 자막 '2줄 + 고아 1줄' 균등 재분배 | #19 | `c99241e` | 2026-12-02 | 227 passed |
| 스튜디오 '취소됨' 잡 상태 표시(P0-4 후속) | #20 | `39ddba0` | 2026-12-02 | 227 passed |
| P2-1 외부 영상 생성 계약·레지스트리 자리 | #21 | `3dfcbfe` | 2026-12-02 | 233 passed |
| P2-2 대본 기획 API·MCP·① UI | #22 | `78d9ea9` | 2026-12-02 | 238 passed · 계획서는 meta.control_room.plan |
| P2-3 계획서 팔레트 렌더 반영·audio 경고 | #23 | `0871a94` | 2026-12-02 | 243 passed · 계획서>프로필>기본 |
| P2-4 규칙 플래너 조사·CTA 다듬기 + LLM 범위 문서 | #24 | `47f63f4` | 2026-12-02 | 247 passed · josa·{motif_ga} |
| P2-5 tts-sync 잡 큐(비동기)·kind 분리 | #25 | `492e566` | 2026-12-02 | 250 passed · MCP async |
| P2-6 scene_ids 부분 렌더(_partial_ 파일) | #26 | `af1de51` | 2026-12-02 | 252 passed |
| P2-7 Dockerfile·.env.example·MIT·Actions | #27·#28 | `990bef2`·`bfceae7`·`4deffdd` | 2026-12-02 | Actions success (3.10/3.12) |
| P2-8 옛 원격 브랜치 4개 삭제 | — | (원격 ref 삭제) | 2026-12-02 | `ls-remote` = main 만 |
