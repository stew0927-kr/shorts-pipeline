# shorts-pipeline 구조 지도

이 문서는 **코드를 고치기 전에 어디를 봐야 하는지**를 5분 안에 알려 주는 지도입니다.
구조 리뷰·아키텍처 변경 때 이 문서 → `src/models.py` → `src/pipeline.py` 순으로 읽으면
전체 데이터 흐름이 잡힙니다. 규격(대본 JSON, 계획서)의 필드 표는 `README.md` 와
`src/planner/README.md` 에 있고, 이 문서는 "누가 무엇을 만들고 누가 소비하는가"에 집중합니다.

- 마지막 갱신: 2026-12-02 (P2: 외부 영상 생성 계약 · 대본 기획 API/MCP/UI · MCP 도구 7종)
- 테스트: `python -m pytest -q` → 182 passed (ffmpeg/Pillow 없으면 해당 테스트만 skip)

---

## 1. 한눈에 보는 데이터 흐름

```
아이디어 한 줄 (선택)
      │  src/planner  (rule | openai)
      ▼
plan(dict, schema="shorts-pipeline/plan@1")            ← camera/lighting/papercraft_elements 포함
      │  StoryScript.from_dict(plan)   (모르는 키는 SceneSpec.extras 로 보존)
      ▼
StoryScript  ── 대본 JSON 한 장이 단일 진실 공급원
      │
      │  언어(lang) 하나를 고른다
      ▼
SceneSpec[] ──장면 텍스트──> TTSProvider.synthesize ──> NarrationTrack (+ WordTiming[])
      │                                                       │
      │  장면 길이 = head_padding + 나레이션 + tail_padding     │
      │             (duration_hint_s 보다 짧으면 hint 로)       │
      ▼                                                       ▼
subtitles.split_cues(text, narration_s, words) ───────> SubtitleCue[]  (전체 타임라인 기준)
      │
      ▼
SubtitleLayout.resolve(프로필 layout, 대분 meta.control_room.render, 요청 override)
      │  subtitle_y(0~1) · blur_original_subtitles · blur_box(x/y/width/height/mode/strength)
      ▼
RenderRequest.from_profile(..., layout=layout)   ← 렌더러도 같은 배치를 본다
      │  VisualRenderer.render  (스틸 → 옵션으로 켄번즈 클립)
      ▼
SceneRender[]  (still_path / clip_path, 폴백 시 requested_renderer+fallback_reason)
      │
      ▼
Composer.compose(renders, tracks, cues, out_path, bgm, title, layout=layout)
      │  FFmpegComposer: 장면 정규화(+원어 자막 crop+boxblur/drawbox) → concat
      │                  → 자막(.ass, \an5\pos + MarginV) → 나레이션+BGM ducking → mux
      ▼
ComposeArtifacts(output_path, subtitle_path, narration_path, mix_path)
      │
      ▼
BuildResult  ──> CLI 출력 / --json / 서버 잡 상태(job)
```

두 입구는 같은 코어를 씁니다.

- **CLI**: `python -m src.cli build|inspect|voices|profiles` → `pipeline.build_language`
- **플래너 CLI**: `python -m src.planner "아이디어" --out plan.json` → 대본 JSON 생성
- **API/MCP**: `src.server`(FastAPI) + `src.mcp_bridge` → `projects/{id}/story.json` → `pipeline.build_language`
- **API/MCP 기획**: `POST /api/projects/{id}/plan` / MCP `shorts_plan_script` → `src.planner` 계획서 → `story.json`

### 편(Episode) 운영 흐름 — 대본을 만들기 전/도중에 쓰는 세 가지

```
projects/{id}/story.json
  └ meta.control_room.episode = {status, step, blocked_reason, profile}   ← models.EpisodeMeta
        │
        ├─ POST /api/projects/{id}/hook-chips   planner.hooks
        │     규칙 템플릿(톤별) + 사람/에이전트가 준 후보 → HookChipResult (항상 3개)
        │
        ├─ POST /api/projects/{id}/tts-sync[/jobs]  providers/tts/cached_sentence_tts
        │     문장별 sha256 캐시 → SentenceTiming[] / SceneTiming[] → TTSSyncResult
        │     (장면 duration_hint_s 가 있으면 컷 길이를 그만큼 늘린다)
        │
        └─ projects/{id}/used_assets.json       models.AssetRef
              이미 쓴 소재 키(url:/sha256:/path:) → 후보 목록에서 "fresh / used" 분리
```

이 세 가지는 대본·렌더를 건드리지 않는 **부수 경로**입니다. 실패해도 `story.json` 은 그대로이고,
외부 API 키가 없어도 동작합니다(TTS inner `silent`, 후킹 규칙 템플릿).

---

## 2. 레이어와 의존 규칙

| 레이어 | 모듈 | import 해도 되는 것 | 하면 안 되는 것 |
|---|---|---|---|
| ① 계약 | `src/models.py` | 표준 라이브러리만 | 프로젝트 내부 모듈 전부(`TYPE_CHECKING` 타입 힌트 제외) |
| ② 순수 유틸 | `src/subtitles.py`, `src/media.py` | ①, 표준/외부(ffmpeg 실행) | 엔진 구현체, 오케스트레이션 |
| ③ 설정·콘텐츠 | `src/profile.py`, `src/planner/hooks.py` | ①, PyYAML | 엔진 구현체, 서버 |
| ④ 인터페이스 | `providers/tts/base.py`, `providers/renderer/base.py`, `composer/base.py`, `planner/contract.py` | ①~③ | 구체 엔진 구현체 |
| ⑤ 엔진 구현 | `providers/tts/*_provider.py`·`cached_sentence_tts.py`, `providers/renderer/*_renderer.py`·`*_adapter.py`, `composer/ffmpeg_composer.py`, `planner/rule_planner.py`·`openai_compatible_planner.py` | ①~④ | `src/pipeline.py`, `src/cli.py` |
| ⑥ 오케스트레이션 | `src/pipeline.py` | ①~④ + 레지스트리(`create_*`) | 구체 엔진 모듈 직접 import |
| ⑦ 입구 | `src/cli.py`, `src/planner/__main__.py`, `src/server/*`, `src/mcp_bridge/*` | 모든 레이어(서버는 **함수 안에서만** 파이프라인) | — |

지키고 싶은 규칙 네 가지입니다.

1. **계약은 한곳**: 단계 사이에 오가는 값은 `src/models.py` 에만 있다. 새 단계를 추가해도
   "무엇을 주고받는가"는 이 파일 하나로 답할 수 있어야 한다.
2. **오케스트레이션은 이름만 안다**: `pipeline.py` 는 `create_tts(...)`, `create_renderer(...)`,
   `create_composer(...)` 로 엔진을 만들고 인터페이스 타입으로만 호출한다.
3. **서버는 파이프라인 없이도 뜬다**: `src/server`·`src/mcp_bridge` 는 `src.pipeline` 을
   함수 안에서 지연 import 한다. 서버만 있는 브랜치에서도 API 가 살아 있어야 하기 때문이다.
   같은 이유로 `src/server/schema.py` 는 편 상태·소재 키 같은 규칙을 `models.py` 와 **따로** 갖고
   있다(규칙 불일치는 테스트가 잡는다).
4. **새 엔진은 감싸도 계약 그대로**: `cached_sentence` TTS 처럼 기존 엔진을 감싸는 구현도
   `TTSProvider` 를 상속해 `name`/`available()`/`synthesize()` 를 지키고, 안쪽 엔진은
   레지스트리(`create_tts`)로만 얻는다(구체 모듈 import 금지).

이 규칙은 `tests/test_architecture_boundaries.py` 가 AST 로 검사합니다(문서가 낡지 않게).

---

## 3. 디렉토리 / 파일별 단일 책임

최상위 폴더는 역할로만 나뉩니다.

```
src/        실행 코드(아래 표)
profiles/   채널 스타일 YAML
presets/    팔레트 프리셋 YAML
examples/   샘플 대본·계획서 JSON
tests/      pytest 테스트
docs/       구조·연동·UI 문서
ui/         스튜디오 6단계 편 작업 화면(정적 HTML/CSS/JS) + 프로토타입(ui/prototype)
```

`src/` 아래 파일 하나하나의 책임입니다(숫자는 2절의 레이어).

| 경로 | 레이어 | 책임 |
|---|---|---|
| `src/__init__.py` | — | 패키지 버전(`__version__`) |
| `src/__main__.py` | ⑦ | `python -m src` → `cli.main()` |
| `src/models.py` | ① | 모든 단계가 공유하는 데이터 계약(4절) |
| `src/subtitles.py` | ② | 자막 큐 분할, 자막 폭/타임코드(순수 함수, ffmpeg 불필요) |
| `src/media.py` | ② | ffmpeg/ffprobe 탐색, 길이 측정, 스틸→켄번즈 클립, 클립→스틸(첫 프레임), 무음 WAV |
| `src/profile.py` | ③ | `profiles/*.yaml` 로딩(`extends` 병합), 채널 컨셉 필드(`sourcing_mode`·`visual_renderer`·`planner_tone`·`tts_default_speed`·`layout`), 색 유틸(hex↔ASS), 프로필 요약 목록 |
| `src/pipeline.py` | ⑥ | 빌드 순서만: TTS → 길이 → 자막 큐 → 렌더 → 합성 → `BuildResult`. `BuildOptions.scene_ids` 면 고른 컷만(부분 렌더) |
| `src/cli.py` | ⑦ | `build` / `inspect` / `voices` / `profiles` 명령 |
| `src/composer/__init__.py` | ④⑤ | 합성기 레지스트리(`create_composer`, `composer_names`) |
| `src/composer/base.py` | ④ | `Composer` 인터페이스(`compose` → `ComposeArtifacts`) |
| `src/composer/ffmpeg_composer.py` | ⑤ | FFmpeg 합성기: `.ass` 생성, 클립 정규화, 나레이션 패딩, BGM ducking, mux |
| `src/providers/__init__.py` | — | 공급자 패키지 표시 |
| `src/providers/tts/__init__.py` | ④⑤ | TTS 레지스트리(`create_tts`, `provider_names`) |
| `src/providers/tts/base.py` | ④ | `TTSProvider` 인터페이스(`synthesize` 하나만 구현) |
| `src/providers/tts/edge_tts_provider.py` | ⑤ | 무료 다국어 음성 + 단어 타임스탬프 |
| `src/providers/tts/silent_provider.py` | ⑤ | 오프라인 무음(테스트/CI/드라이런) |
| `src/providers/tts/cached_sentence_tts.py` | ⑤ | 문장별 `sha256(text+voice+speed)` 오디오 캐시, 부분 재생성, 타임코드(`TTSSyncResult`) — 안쪽 엔진은 레지스트리로 감싼다 |
| `src/providers/renderer/__init__.py` | ④⑤ | 렌더러 레지스트리(`create_renderer`, `renderer_names`) |
| `src/providers/renderer/base.py` | ④ | `VisualRenderer` 인터페이스 + 스틸→클립 기본 구현, 외부 영상 생성 계약(`VideoProvider`·`VideoPrompt`·`VideoClip`·`build_video_prompt`) |
| `src/providers/renderer/video_provider_renderer.py` | ⑤ | `VideoProvider`(프롬프트→클립)를 파이프라인 렌더러로 감싸는 어댑터 — 클립 첫 프레임을 스틸로 뽑아 `SceneRender` 로 |
| `src/providers/renderer/simple_card_renderer.py` | ⑤ | Pillow 종이 카드 테스트 컷 |
| `src/providers/renderer/clip_kenburns_provider.py` | ⑤ | 키 없이 FFmpeg 만으로 움직이는 컷: 정지 이미지 줌·패닝(zoompan), 찍힌 클립 자르기+9:16, 소재 없으면 카드 그림 위에 같은 움직임 |
| `src/providers/renderer/papercraft_adapter.py` | ⑤ | xikhar/papercraft `capture.py` 연동, 카메라 패닝·레이어 흔들림(`motion`) 전달, 폴백/실패 계약과 `contract()` 상태 요약 |
| `src/planner/__init__.py` | ④⑤ | 플래너 레지스트리(`create_planner`, `PLANNERS`) |
| `src/planner/__main__.py` | ⑦ | `python -m src.planner "아이디어"` CLI |
| `src/planner/contract.py` | ④ | 계획서 스키마 상수·오류·`PlannerProvider` 인터페이스 |
| `src/planner/text.py` | ② | 언어/slug/발화 길이/제목 등 순수 텍스트 유틸 |
| `src/planner/hooks.py` | ③ | 후킹 첫 문장 칩: 톤별 규칙 템플릿(ko/en) + 직접 주입 후보 정규화(`HookChipResult`) |
| `src/planner/direction.py` | ④ | 카메라·조명·종이 레이어 합성(팔레트 기본값 채우기) |
| `src/planner/plan.py` | ④ | `finalize_plan` / `validate_plan`(계획서 완성·검증) |
| `src/planner/base.py` | ③④ | 위 네 모듈을 모은 하위 호환 창구(facade) |
| `src/planner/palette.py` | ③ | `presets/myth_palettes.yaml` 로더(`Palette`, `resolve_palette`) |
| `src/planner/templates.py` | ③ | 대본 문장·카메라 어휘·고유명사 표(편집 가능한 콘텐츠) |
| `src/planner/prompts.py` | ④ | LLM 프롬프트 조립(시스템 규칙 + 계획서 스키마 안내) |
| `src/planner/rule_planner.py` | ⑤ | 규칙 기반 플래너(무료·오프라인·결정적) |
| `src/planner/openai_compatible_planner.py` | ⑤ | OpenAI/Gemini/Ollama 호환 어댑터 |
| `src/planner/README.md` | — | 플래너 규격·팔레트·한계 |
| `src/server/__init__.py` | ⑦ | 지연 import 로 FastAPI 없이도 `store`/`jobs` 사용 가능 |
| `src/server/app.py` | ⑦ | FastAPI 앱 팩토리(프로젝트 CRUD·편 상태·소재 필터·tts-sync·후킹 칩·프로필 목록·렌더 잡) |
| `src/server/schema.py` | ⑦ | `story.json` 정규화·검증 + 편 상태/소재 키 규칙(models 와 같은 규칙을 따로 보관) |
| `src/server/store.py` | ⑦ | `projects/` JSON 저장소(원자적 쓰기, `story.json` 단일 진실, `used_assets.json` 기록) |
| `src/server/jobs.py` | ⑦ | 백그라운드 렌더 잡 큐(`JobRegistry` — `kind` 로 render/tts_sync 구분, `RenderRunner`) |
| `src/server/tts_sync.py` | ⑦ | 대본 → `SceneText` → 문장 타임코드 어댑터(파이프라인은 함수 안에서만 import) |
| `src/server/tts_jobs.py` | ⑦ | tts-sync 비동기 잡 러너(`kind="tts_sync"`) — 렌더 잡과 같은 `JobRegistry` 공유, 결과는 잡 `result` |
| `src/server/planning.py` | ⑦ | 대본 기획 어댑터 — 편 주제 → `src.planner` 계획서 → (기본) `story.json` 교체·`meta.control_room.plan` 기록(플래너는 함수 안에서만 import) |
| `src/mcp_bridge/__init__.py` | ⑦ | MCP 브릿지 공개 API |
| `src/mcp_bridge/__main__.py` | ⑦ | stdio MCP 서버 진입점 |
| `src/mcp_bridge/server.py` | ⑦ | MCP 프로토콜 처리(`initialize` / `tools.list` / `tools.call`) |
| `src/mcp_bridge/tools.py` | ⑦ | 도구 7종 명세(만들기·씬 수정·렌더·상태·대본 기획·후킹 칩·문장 TTS) + Local/Http 백엔드 |
| `tests/test_pipeline_smoke.py` | — | 모델·프로필·자막·렌더·합성·CLI 스모크(ffmpeg 있으면 실제 mp4) |
| `tests/test_planner_smoke.py` | — | 팔레트·비트·검증기·LLM 어댑터·플래너 CLI |
| `tests/test_server_smoke.py` | — | API CRUD·잡 상태·MCP 브릿지·스텁 파이프라인 경로 |
| `tests/test_cached_sentence_tts.py` | — | 문장 분리·캐시 키·부분 재생성·타임코드·배속·단일 합성 경로(오프라인) |
| `tests/test_episode_api.py` | — | 편 상태 기본/수정/검증·목록 필터·하위 호환·사용 소재 등록/필터·tts-sync·후킹 칩·프로필 목록 |
| `tests/test_hook_chips.py` | — | 톤별 템플릿(ko/en)·모르는 톤 폴백·주입 후보 정규화/중복·프로필↔톤 연결 |
| `tests/test_phase3_offline_render.py` | — | 자막 좌표 변환·`.ass` \pos/MarginV·블러 필터 문자열·배치 우선순위·clip_kenburns 실제 mp4 모션(해상도/길이/프레임 차이)·블러가 실제 영상 띠 대비를 줄이는지·API 저장/400·MCP 후킹 칩/tts-sync |
| `tests/test_architecture_boundaries.py` | — | 레이어 경계(계약 위치·구체 엔진 import·규칙 중복·서버 지연 import·문서 최신성) 가드 |
| `tests/test_video_provider.py` | — | 외부 영상 생성 계약(`VideoProvider`)·프롬프트 조립·가짜 공급자→`SceneRender`·레지스트리 등록 규칙 |

`ui/` 는 파이썬 코드가 아니라 정적 파일이지만, 화면 하나가 API 한 묶음을 그대로 씁니다.

| 경로 | 책임 |
|---|---|
| `ui/index.html` | 3단 레이아웃 껍데기 — 좌 190px(편 작업 홈·6단계·도구), 중앙 작업 영역, 우 340px 9:16 프리뷰 |
| `ui/studio.js` | 화면 상태·API 호출·6단계 폼·자막 드래그·문장 프리롤 재생·오프라인 데모 폴백 |
| `ui/art.js` | 렌더러 산출물 자리를 대신하는 종이 디오라마/상품 스튜디오 인라인 SVG |
| `ui/studio.css` | 3단 그리드·위자드·편 카드·타임코드표·프리뷰 레일·반응형 |
| `ui/tokens.css` | 디자인 토큰 + 테마 3종(`dark` / `midnight` / `light`) |
| `ui/components.css` | 버튼·칩·세그먼트·스위치·필드 등 공통 컴포넌트(프로토타입과 공유) |
| `ui/prototype/` | Phase 1 이전에 만든 씬 카드 데모(디자인 출처). `../tokens.css`·`../components.css` 를 그대로 쓴다 |

## 4. 핵심 데이터 계약 (`src/models.py`)

`models.py` 는 "이 파이프라인이 주고받는 모든 값"입니다. 리뷰에서 데이터 계약을 바꾸려면
이 표를 먼저 고치고, 소비처(아래 "쓰는 곳")를 확인하세요.

| 객체 | 만드는 곳 | 쓰는 곳 | 핵심 필드 |
|---|---|---|---|
| `LocalizedText` | 대본/계획서 JSON, 플래너 | 전 단계 | `{lang: 문장}`, `resolve(lang)` 폴백 규칙 |
| `SceneSpec` | `StoryScript.from_dict` | pipeline, renderer, server | `id`, `narration`, `heading`, `visual`, `asset`, `duration_hint_s`, `mood`, `transition`, `extras` |
| `StoryScript` | 대본 JSON / 플래너 plan | pipeline, cli, server, mcp | `slug`, `title`, `default_lang`, `scenes[]`, `bgm`, `meta` |
| `RenderRequest` | `pipeline` (`from_profile`) | `VisualRenderer` 구현체 | `scene`, `lang`, `duration_s`, `size`, `fps`, `palette`(계획서>프로필), `options`, `subtitle_y`, `blur_original_subtitles`, `blur_box` |
| `WordTiming` | TTS 공급자 | `subtitles` | `word`, `start_s`, `end_s` |
| `NarrationTrack` | TTS 공급자 | pipeline, composer | `duration_s`, `audio_path`, `words`, `voice`, `provider` |
| `SubtitleCue` | `subtitles.split_cues` | composer(.ass), `BuildResult` | `start_s`, `end_s`, `text` |
| `SubtitleLayout` | `pipeline`(`resolve`: 프로필 → 저장값 → override) | `RenderRequest`, `Composer`, UI | `subtitle_y`(0~1, 블록 가운데), `blur_original_subtitles`, `blur_box` |
| `BlurBox` | 프로필 `layout.blur_box` / 저장값 / 기본 영역 | 합성기(FFmpeg) | `x`,`y`,`width`,`height`(화면 비율), `mode`(`blur`/`band`), `strength`(blur=반경 px, band=불투명도 %) |
| `SceneRender` | `VisualRenderer.render` | composer, `BuildResult`, server | `still_path`, `clip_path`, `renderer`, `requested_renderer`, `fallback_reason`, `meta` |
| `ComposeArtifacts` | `Composer.compose` | pipeline | `output_path`, `subtitle_path`, `narration_path`, `mix_path`, `warnings[]`(블러 미적용 등) |
| `BuildResult` | `pipeline.build_language` | cli, server.jobs | `output_path`, `duration_s`, `scenes[]`, `cues[]`, `warnings[]`, `work_dir` |
| `EpisodeMeta` | `server.store`(`meta.control_room.episode`) | server.app 목록/배너, tts-sync | `status`(`in_progress\|done\|blocked\|trash`), `step`(1~6), `blocked_reason`, `profile` |
| `SceneText` | `server.tts_sync`(대본 + 선택 주입) | `cached_sentence` TTS | `scene_id`, `text`, `hint_duration_s`, `sentences[]`(직접 나눈 문장) |
| `SentenceTiming` | `cached_sentence` TTS | tts-sync 응답, 3단계 타임코드표 | `index`, `text`, `start_s`, `end_s`, `duration_s`, `cached`, `scene_id`, `audio_path`, `words`(TTS 단어 타임, 캐시에도 저장) |
| `SceneTiming` | `cached_sentence` TTS | tts-sync 응답, 4단계 컷 길이 | `scene_id`, `start_s`/`end_s`, `duration_s`(문장 합), `head_padding_s`/`tail_padding_s`, `render_duration_s`(= `effective_duration_s`, 렌더와 같은 식), `hint_duration_s`, `sentences[]` |
| `TTSSyncResult` | `cached_sentence.synthesize_timeline` | `server.tts_sync`, UI | `lang`, `scenes[]`, `total_duration_s`, `head_padding_s`/`tail_padding_s`, `provider`, `inner_provider`, `voice`, `speed`, `cache_dir`, `warnings[]` |
| `AssetRef` | `server.store` / API | `used_assets.json`, 중복 소재 필터 | `key`(`url:`/`sha256:`/`path:`), `url`, `asset_hash`, `path`, `label`, `source`, `scene_id`, `used_at` |
| `HookChip` | `planner.hooks` | 3단계 후킹 칩 | `index`, `text`, `tone`, `pattern`, `reason`, `source`(`rule`/`injected`) |
| `HookChipResult` | `planner.hooks` | server.app, UI | `topic`, `tone`, `profile`, `known_tone`, `source`, `chips[]`, `warnings[]` |

두 가지 요청/출력 규격도 함께 기억하면 됩니다.

- **대본 JSON(`StoryScript`)**: `slug` · `title{lang}` · `default_lang` · `scenes[{id, narration, heading?, visual?, asset?, duration_hint_s?, mood?, transition?}]` · `bgm?` · `meta?`.
  모르는 씬 키는 `SceneSpec.extras` 로 보존되어 렌더러/서버가 확장 필드를 쓸 수 있습니다.
- **계획서(`plan@1`)**: 위 대본의 상위 호환이며 `palette` · `audio` · `scenes[].camera/lighting/papercraft_elements/role/time_range_s` · `warnings[]` 가 추가됩니다.
  `StoryScript.from_dict(plan)` 이 그대로 받습니다.

폴백 계약: 렌더러가 다른 렌더러로 대신 그리면 `SceneRender.requested_renderer`(원래 요청)와
`fallback_reason`(사유)을 채웁니다. 파이프라인은 **이 두 필드만** 보고 경고를 남기므로,
`meta` 안의 어댑터별 키(`papercraft_error` 등)에 오케스트레이션이 결합되지 않습니다.

### 외부 영상 생성 API 계약 (P2-1)

지금 렌더러는 "스틸 → 켄번즈 클립"이 기본 전제입니다. 텍스트→영상 API(Runway·Pika·Veo 등)처럼
**클립만 돌려주는 엔진**을 붙일 자리를 `src/providers/renderer/base.py` 에 계약으로 두었습니다.
실제 유료 API 는 키·결제가 필요하므로 어댑터는 넣지 않고 계약·레지스트리·테스트만 둡니다.

```
RenderRequest ──build_video_prompt──> VideoPrompt (장면 visual + mood + 길이·화면·fps·옵션)
                                        │  VideoProvider.generate_clip(prompt, out_path)
                                        ▼
                                     VideoClip(path, provider, model, duration_s, meta)
                                        │  VideoProviderRenderer.render
                                        ▼
                     SceneRender(clip_path, still_path=첫 프레임, renderer="video_api:<공급자>")
```

| 이름 | 위치 | 역할 |
|---|---|---|
| `VideoPrompt` | `providers/renderer/base.py` | 장면 프롬프트 규격(`prompt`, `negative_prompt`, `duration_s`, `size`, `fps`, `lang`, `seed`, `options`). 공급자와 무관 |
| `VideoClip` | 같음 | 공급자 응답 규격(`path`, `provider`, `model`, `duration_s`, `meta`) |
| `VideoProvider` | 같음 | 어댑터 인터페이스 — `name` / `available()` / `generate_clip()` 하나만 구현 |
| `build_video_prompt` | 같음 | `RenderRequest` → `VideoPrompt`. `visual` → `heading` → `narration` 순, `mood` 는 촬영 지시로, 길이는 1~60초로 자름 |
| `VIDEO_PROVIDERS` | `providers/renderer/__init__.py` | **레지스트리 자리**: 이름 → `VideoProvider` 클래스. 비어 있어도 정상 |
| `create_video_renderer` | 같음 | 공급자를 `VideoProviderRenderer`(=`VisualRenderer`)로 감싼다 |
| `VideoProviderRenderer` | `providers/renderer/video_provider_renderer.py` | `render()` 만 구현(스틸 전용 `render_still()` 은 명시적 오류). ffmpeg 가 있으면 클립 첫 프레임을 `.png` 로 뽑아 `still_path` 에 넣는다 |

새 공급자를 붙이는 방법(키·결제 없이 테스트까지):

```python
# src/providers/renderer/my_video_api.py
from .base import VideoClip, VideoPrompt, VideoProvider

class MyVideoProvider(VideoProvider):
    name = "my_video_api"
    def generate_clip(self, prompt: VideoPrompt, out_path): ...  # 자기 API 호출

# 등록
from src.providers.renderer import register_video_provider
register_video_provider(MyVideoProvider)

# 사용(파이프라인 코드 수정 없음)
from src.providers.renderer import create_video_renderer
renderer = create_video_renderer('my_video_api', {'api_key': '...', 'provider_options': {'model': '...'}})
```

`python -m pytest tests/test_video_provider.py tests/test_architecture_boundaries.py -q` 로
프롬프트 조립·계약 오류 매핑·레지스트리 규칙이 검증됩니다(가짜 공급자 사용, API 키 불필요).

### 계획서 팔레트·오디오 (P2-3)

`POST /api/projects/{id}/plan` 이 저장한 계획서 요약은 `story.json` 의
`meta.control_room.plan` 에 있다(`models.plan_from_meta`). 렌더는 이 값을 이렇게 쓴다.

| 계획서 필드 | 렌더에서 하는 일 | 근거 |
|---|---|---|
| `palette.colors` | **프로필 palette 보다 우선**해 `RenderRequest.palette` 로 전달 | `models.resolve_render_palette` (서버 미러 `schema.resolve_render_palette`) |
| `audio` (BGM 설명·BPM·SFX 큐) | 파일이 없어 렌더에 넣지 않고 `BuildResult.warnings` 에 한 줄 | `models.plan_audio_note` |
| `warnings` | 계획서를 적용할 때 `POST /plan` 응답에 그대로 | `src/server/planning.py` |

우선순위: **계획서 팔레트 > 프로필 `palette` > `DEFAULT_PALETTE`**. 계획서 팔레트가 프로필 색을
실제로 바꿨을 때만 경고를 남기고(같은 색이면 조용히), 바뀐 역할 수를 적는다.

계획서 JSON(`plan@1`)을 대본으로 그대로 읽어도 팔레트를 잃지 않는다 — `StoryScript.from_dict` 가
최상위 `palette`/`audio`(매핑일 때)를 `meta.control_room.plan` 으로 옮기고, 서버 `normalize_story` 도
같은 규칙을 따른다(경계 테스트가 둘을 비교). 그래서 `python -m src.cli build --script plan.json` 도
계획서 팔레트를 쓴다.
실제 BGM 은 대본 `bgm`(파일 경로) 또는 `--bgm` 으로 지정한다 — 계획서 `audio` 는 연출 지시문이다.
계획서가 없는 예전 `story.json` 은 이전과 똑같이 프로필 팔레트로 렌더된다.

### 화면 배치 계약 (Phase 3에서 추가)

프리뷰에서 끌어 옮긴 자막 위치와 원어 자막 블러는 **추측값이 아니라 렌더 입력**입니다.

| 값 | 의미 | 어디에 저장되나 | 렌더에 어떻게 들어가나 |
|---|---|---|---|
| `subtitle_y` | 0(맨 위)~1(맨 아래). **자막 블록의 가운데** | `story.json` → `meta.control_room.render` | `.ass` 각 줄 `\an5\pos(cx, y*height)` + Style `MarginV` |
| `blur_original_subtitles` | 원어 자막을 가릴지 | 같음 | 켜져 있고 소재가 영상이면 FFmpeg 필터 적용 |
| `blur_box.x/y/width/height` | 화면 비율(0~1) 영역 | 프로필 `layout.blur_box` → 저장값 | 픽셀 crop 좌표(짝수·프레임 안으로 보정) |
| `blur_box.mode` | `blur`(박스 블러) / `band`(반투명 가림) | 같음 | `crop+boxblur+overlay` / `drawbox` |
| `blur_box.strength` | blur=반경(px), band=불투명도(%) | 같음 | 필터 인자 |

우선순위는 `models.SubtitleLayout.resolve` 한곳에서 정합니다.
**요청 override > 프로젝트 저장값 > 프로필 `layout` 기본값**(필드 단위로 겹침).
렌더 요청이 값을 보내면 `ProjectStore.save_render_layout` 이 그것을 저장값으로 남기므로,
다음 렌더는 같은 자리에서 시작합니다. 저장값이 손으로 잘못 고쳐져 있으면 그 겹만 건너뜁니다.

### 편 운영 API (Phase 1에서 추가)

| 요청 | 본문 | 응답 | 메모 |
|---|---|---|---|
| `GET /api/projects?status=&profile=` | — | `{projects[], count}` | 목록에 `status`/`step`/`profile`/`status_label`/`is_blocked` 포함 |
| `PUT /api/projects/{id}/episode` | `{status?, step?, blocked_reason?, profile?}` | `{episode, project}` | 대본은 그대로, 편 메타만 부분 수정. 프로필 id 오타는 400 |
| `GET /api/projects/{id}/assets/used` | — | `{version, updated_at, count, assets[]}` | `used_assets.json` 그대로 |
| `POST /api/projects/{id}/assets/used` | `{assets: [url \| {url\|asset_hash\|path, label?, scene_id?}], source?}` | `{added[], skipped[], count, assets[]}` | 같은 키는 처음 것만, 201 |
| `POST /api/projects/{id}/assets/filter` | `{assets: [...]}` | `{fresh[], used[], counts}` | 기록은 바꾸지 않음 |
| `POST /api/projects/{id}/plan` | `{topic?, planner?, palette?, scenes?, duration_s?, languages?, apply?}` | `{plan, project, scene_count, warnings}` | 규칙 플래너는 키 없이 5~6컷 생성. `apply=false` 면 대본 유지 |
| `POST /api/projects/{id}/tts-sync` | `{lang?, profile?, inner?, speed?, voice?, force?, scene_durations?, sentences?}` | `TTSSyncResult.to_dict()` + `project_id` | 대본은 바꾸지 않음. `inner="silent"` 면 오프라인. 장면 길이는 렌더와 같은 식 `max(head+발화+tail, 힌트)` 이라 `total_duration_s` 가 mp4 길이와 같다 |
| `POST /api/projects/{id}/hook-chips` | `{topic?, tone?, profile?, lang?, count?, candidates?}` | `HookChipResult.to_dict()` + `project_id` | `candidates` 가 있으면 그것을 앞에 쓰고 모자라면 규칙으로 채움 |
| `GET /api/projects/{id}/assets` | `dir?=` | `{assets[], count}` | 편의 `assets/` 폴더를 훑는다. 항목마다 `asset_path`(렌더용 절대 경로)·`path`(프로젝트 상대)·`url`(미리보기)·`kind` |
| `POST /api/projects/{id}/assets/{name}` | 본문 = 파일 바이트 | `{asset}` (201) | 이미지/영상/오디오만(최대 256MB), 이름은 정리하고 중복이면 `-2` |
| `GET /api/projects/{id}/assets/file` | `path=` | 파일 내용 | 미리보기 서빙. `assets/` 밖 경로는 400 |
| `GET /api/profiles` | — | `{profiles[], count, default, planner_tones[]}` | 프로필 YAML 만 읽음(키·네트워크 없음) |
| `POST /api/projects/{id}/render` | `{profile?, langs?, dry_run?, stills_only?, bgm?, mode?, subtitle_y?, blur_original_subtitles?, blur_box?, layout?, sentences?, sentences_lang?}` | `{job_id, status, poll_url}` (202) | `profile` 생략 시 편 프로필(`episode.profile`) → 없으면 `default`. `sentences`(씬 id → 문장들)는 `sentences_lang`(기본: 대본 기본 언어)의 대본 문장 대신 그 문장으로 합성·자막한다. 자막 위치·블러는 `meta.control_room.render` 에 저장됨. 잘못된 값은 400 |
| `DELETE /api/jobs/{job_id}` · `POST /api/jobs/{job_id}/cancel` | — | `{job_id, status, cancelled, cancel_requested, message, job}` | 대기 중이면 즉시 `cancelled`, 실행 중이면 `cancel_requested` 를 세우고 다음 장면 경계에서 `cancelled`. 끝난 잡은 그대로 돌려준다 |
| `GET /api/jobs/{job_id}` · `GET /api/jobs?project_id=&limit=` | — | 잡 상태 / `{jobs[], count}` | 잡 상태는 `projects/{id}/jobs/{job_id}.json` 에도 남는다(재시작 후 이력 조회). 동시 렌더는 `SHORTS_RENDER_WORKERS`(기본 2)로 제한, 작업 폴더는 잡마다 `projects/{id}/build/{job_id}` |

공통 규칙: 이 엔드포인트들은 **대본/소재를 저장하는 것 외에 부수 효과가 없다**. `tts-sync` 와
`hook-chips` 는 계산만 하고, 실패해도 `story.json` 은 바뀌지 않는다. 파이프라인 패키지가 없는
배포에서는 503, 엔진을 못 쓰면 502 로 이유를 돌려준다.

---

## 5. 확장 포인트 — 무엇만 고치면 되나

| 하고 싶은 것 | 새로 쓰는 파일 | 등록 | 건드리지 않아도 되는 것 |
|---|---|---|---|
| 새 대본 플래너(예: 다른 LLM) | `src/planner/my_planner.py` (`PlannerProvider` 상속, `generate_plan` 구현) | `src/planner/__init__.py` 의 `PLANNERS` 에 한 줄 | 파이프라인·렌더러·합성기·CLI(`--planner` 로 선택) |
| 새 TTS 엔진(유료 포함) | `src/providers/tts/my_tts.py` (`TTSProvider` 상속, `synthesize` 구현) | `src/providers/tts/__init__.py` 의 `PROVIDERS` 에 한 줄 | 자막·렌더·합성. 프로필의 `tts.provider` 값만 바꾼다 |
| 문장 캐시를 다른 엔진에 쓵기 | 없음 — 프로필에 `tts.provider: cached_sentence` + `tts.inner: <엔진>` | 없음(이미 등록됨) | 캐시·타임코드 로직. 안쪽 엔진만 교체된다 |
| 새 후킹 톤/언어 | `src/planner/hooks.py` 의 `TONES` 에 `"<tone>": {"ko": (...), "en": (...)}` 추가 | 없음 | 서버·UI. 프로필의 `planner_tone` 만 바꾸면 선택된다 |
| 새 비주얼 렌더러(이미지 API 등) | `src/providers/renderer/my_renderer.py` (`render_still` 만 구현해도 동작) | `src/providers/renderer/__init__.py` 의 `RENDERERS` 에 한 줄 | TTS·자막·합성. `--renderer` 또는 프로필 `visual_renderer`/`renderer.name` |
| 키 없이 움직이는 컷 | 없음 — 이미 있는 `clip_kenburns` | 프로필 `renderer.name: clip_kenburns` | TTS·자막·합성. 움직임은 `renderer.options.motion/zoom/video_zoom` |
| 새 합성기(외부 영상 서비스 등) | `src/composer/my_composer.py` (`Composer` 상속, `compose → ComposeArtifacts`) | `src/composer/__init__.py` 의 `COMPOSERS` 에 한 줄 | 렌더·TTS·자막. `build_language(..., composer=...)` 로 주입 |
| 새 채널 컨셉(색·자막·음성) | `profiles/my_channel.yaml` (`extends: default.yaml`) | 없음(이름으로 로딩) | 코드 전체. `--profile my_channel` |
| 새 팔레트(색 역할·조명·BGM·소품) | `presets/myth_palettes.yaml` 에 항목 추가 | 없음 | 코드 전체. 플래너가 이름/키워드로 자동 선택 |
| 새 장르 문장 템플릿 | `src/planner/templates.py` 에 `TEMPLATES` 항목 추가 | 없음 | 플래너 로직(`rule_planner.py`) |
| 새 언어 지원 | 프로필 `tts.voice_by_lang` + 대본/계획서에 문장 추가 | 없음 | 코드 전체(문장이 없으면 기본 언어로 폴백 + 경고) |
| 새 API 엔드포인트/도구 | `src/server/app.py`, `src/mcp_bridge/tools.py` | — | 파이프라인 코어 |

엔진을 새로 붙일 때의 공통 규칙: ① 인터페이스(ABC)를 상속하고 `name` 클래스 속성을 준다.
② 레지스트리에 `이름: 클래스` 한 줄을 추가한다. ③ "사용 가능한가"는 `available()` 로
`(bool, 사람이 읽을 사유)` 를 돌려준다(설치/키 문제를 조용히 넘기지 않기 위해서).

편(Episode) 쪽 확장 포인트:

| 하고 싶은 것 | 고칠 곳 | 계약(바뀌면 함께 고칠 곳) |
|---|---|---|
| 새 편 상태/단계 이름 | `models.EPISODE_STATUSES`·`EPISODE_STEP_LABELS` + `server/schema.py` 의 같은 상수 | `tests/test_architecture_boundaries.py` 가 둘이 같은지 검사 |
| 소재 식별 방식 추가(예: pHash) | `models.asset_key` + `server/schema.asset_key` | 같은 경계 테스트(`test_server_mirrors_asset_key_rules`) |
| 문장 나누기 규칙 바꾸기 | `cached_sentence_tts.split_sentences` | 타임코드 계약은 그대로(`SentenceTiming`) |
| 타임코드에 필드 추가 | `models.SentenceTiming` | `to_dict` 소비처: tts-sync 응답·UI (단어 타임 `words` 는 P1-1 에서 추가됨) |

---

## 6. 설정 지도 — 값이 어디에 있나

| 종류 | 위치 | 예 |
|---|---|---|
| 채널 스타일(해상도·자막·음성·렌더러·팔레트) | `profiles/*.yaml` | `profiles/myth_papercraft.yaml` |
| 채널 컨셉(소재 방식·렌더러·톤·배속·배치) | `profiles/*.yaml` 최상위 | `sourcing_mode`, `visual_renderer`, `planner_tone`, `tts_default_speed`, `layout` |
| 편 상태 기본값(상태·단계·기본 프로필) | `src/models.py` ↔ `src/server/schema.py` | `EPISODE_STATUS_DEFAULT`, `EPISODE_STEP_DEFAULT`, `DEFAULT_PROFILE` |
| 후킹 문장 템플릿(톤별·언어별) | `src/planner/hooks.py` | `TONES`, `HOOK_TEXT_MAX_CHARS` |
| 렌더 배치 기본값(자막 위치·블러 영역) | `profiles/*.yaml` 의 `layout` | `subtitle_y`, `blur_original_subtitles`, `blur_box` |
| 렌더 배치 규칙(범위·기본 영역·필드 이름) | `src/models.py` ↔ `src/server/schema.py` | `DEFAULT_SUBTITLE_Y`, `DEFAULT_BLUR_BOX`, `RENDER_LAYOUT_FIELDS` |
| 문장 캐시 위치 | `SHORTS_TTS_CACHE_DIR` 또는 `projects/{id}/tts_cache` | `index.json` + 오디오 조각. 상한(`max_entries`)을 넘으면 LRU 로 정리, `provider.prune()` 로 수동 정리 |
| 이야기 톤(색 역할·조명·BGM·소품·모티프) | `presets/myth_palettes.yaml` | `palette: greek_olympus` |
| 대본 문장·카메라 어휘·고유명사 | `src/planner/templates.py` | `TEMPLATES`, `CAMERA_MOVES`, `GLOSSARY` |
| 플래너 기본값(5~6컷, 32/38초, 비트 가중치) | `src/planner/contract.py` | `DEFAULT_SCENE_COUNT`, `DEFAULT_DURATION_S`, `ROLE_WEIGHT` |
| 발화 속도 추정(자막 길이 예산) | `src/planner/text.py` | `KO_CHARS_PER_SEC`, `EN_WORDS_PER_SEC` |
| 자막 최소 표시 시간 | `src/subtitles.py` | `MIN_CUE_S` |
| 자막 큐 균형(고아 줄 방지) | `src/subtitles.py` | `_balance_groups` — "2줄 + 한 단어" 처럼 마지막이 짧은 한 줄이면 마지막 두 묶음을 어절 단위로 균등 재분배 |

환경변수(전부 선택):

| 변수 | 쓰는 곳 | 기본값 |
|---|---|---|
| `SHORTS_PROFILE_DIR` | `src/profile.py` | `<repo>/profiles` |
| `SHORTS_PALETTES` | `src/planner/palette.py` | `<repo>/presets/myth_palettes.yaml` |
| `SHORTS_FFMPEG` / `FFMPEG_BIN`, `SHORTS_FFPROBE` | `src/media.py` | PATH → imageio-ffmpeg 번들 |
| `SHORTS_FONT_DIR` | `simple_card_renderer.py` | 시스템 폰트 폴더 |
| `PAPERCRAFT_HOME` | `papercraft_adapter.py` | 프로필 `renderer.options.papercraft_home` |
| `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `SHORTS_PLANNER_MODEL` | `openai_compatible_planner.py` | 없음 / `https://api.openai.com/v1` / `gpt-4o-mini` |
| `SHORTS_PROJECTS_DIR` | `src/server/store.py` | `<repo>/projects` |
| `SHORTS_TTS_CACHE_DIR` | `cached_sentence_tts.py` | 프로젝트 폴더(`projects/{id}/tts_cache`) — 프로필 단독 렌더일 때만 이 값을 본다 |
| `SHORTS_TTS_CACHE_MAX_ENTRIES` | `cached_sentence_tts.py` | `2000` (넘으면 오래 안 쓴 문장부터 파일까지 삭제, 0 이하면 무제한) |
| `SHORTS_TTS_RETRIES` / `SHORTS_TTS_RETRY_DELAY` | `cached_sentence_tts.py` | `2` / `0.5`초 (일시 오류 지수 백오프 재시도, 총 3회) |
| `SHORTS_RENDER_MODE` | `src/server/jobs.py` | `auto` (`pipeline` / `mock` 로 고정 가능) |
| `SHORTS_RENDER_WORKERS` | `src/server/jobs.py` | `2` (동시 렌더 수, 1~16) |
| `SHORTS_KEEP_WORK` | `src/server/jobs.py` | `1` (0 이면 렌더 뒤 `build/{job_id}` 중간물 삭제) |
| `SHORTS_AUTO_BLOCK` | `src/server/jobs.py` | `1` (렌더 실패 시 편 상태를 `blocked` 로 — P1-3) |
| `SHORTS_PAPERCRAFT_TIMEOUT` | `papercraft_adapter.py` | `900`초(프로필 `renderer.options.capture_timeout_s` 가 우선) |
| `SHORTS_API_BASE_URL` | `src/mcp_bridge/tools.py` | 없으면 로컬 저장소 직접 사용 |
| `SHORTS_CORS_ALLOW_ORIGINS` | `src/server/app.py` | `*`(로컬 전용) |

`src/subtitles.py` 의 `MIN_CUE_S` 처럼 코드 상수로 남긴 값은 "프로필로 열면 오히려
규격이 흔들리는" 자막 표시 규칙입니다. 프로필로 옮길 후보 목록은 8절 참고.

---

## 7. 테스트

```bash
pip install -r requirements-dev.txt      # pytest (+ requirements.txt)
python -m pytest -q                      # 전체(182)
python -m pytest tests/test_architecture_boundaries.py -q   # 구조 가드만
python -m unittest discover -s tests -v  # unittest 로도 동작
```

| 파일 | 지키는 것 |
|---|---|
| `tests/test_pipeline_smoke.py` | 모델 파싱·검증, 프로필 extends, 자막 큐(단어 타임스탬프 유/무), `.ass`, `simple_card` 스틸, papercraft 장면 계약·폴백, CLI, (ffmpeg 있으면) 실제 mp4 합성 |
| `tests/test_planner_smoke.py` | 팔레트 3종, 5~6컷 구조, ko/en 문장, camera/lighting/papercraft_elements, 결정성, 검증기, LLM 어댑터(주입 transport), 플래너 CLI |
| `tests/test_server_smoke.py` | 프로젝트 CRUD, 씬 수정, 잡 상태 전이, MCP 도구 6종, 파이프라인 없는 스텁 환경 경로 |
| `tests/test_cached_sentence_tts.py` | 문장 분리, 캐시 키(sha256), 부분 재생성(스텁으로 합성 횟수 확인), 장면 힌트 타임코드, 배속/음성별 캐시 분리, `synthesize` 단일 경로, 레지스트리 연결 |
| `tests/test_episode_api.py` | 편 상태 기본/부분 수정/검증, 목록 필터, 예전 story.json 하위 호환, 사용 소재 등록/필터/중복, tts-sync 타임코드·부분 재생성·오프라인(`silent`)·오류(400/404/502), 후킹 칩, 프로필 목록 |
| `tests/test_hook_chips.py` | 톤별 ko/en 템플릿, 결정성, 모르는 톤/언어 폴백 경고, 주입 후보 정규화·중복 제거·길이 제한, 프로필↔톤 연결 |
| `tests/test_architecture_boundaries.py` | `models.py` 표준 라이브러리 전용, `pipeline.py` 가 구체 엔진을 import 하지 않음, 렌더 계약 단일 출처, 서버/모델 규칙 일치(편 상태·소재 키 포함), `src/server/*` 의 import 시점 파이프라인 의존 금지, 이 문서의 모듈 목록 최신성 |

ffmpeg/Pillow 가 없는 환경에서는 실제 합성·스틸 테스트가 skip 되고 나머지는 그대로 돕니다.

---

## 8. 리뷰할 때 보는 순서와 남겨 둔 것

리뷰 순서(권장):

1. `src/models.py` — 계약이 충분한가(필드 누락/의미 중복).
2. `src/pipeline.py` — 순서·경고·실패 처리. 여기서 보이는 구체 엔진 의존은 냄새.
3. `src/composer/base.py` · `providers/*/base.py` · `planner/contract.py` — 인터페이스가 얇고 일관적인가.
4. `src/providers/tts/cached_sentence_tts.py` — 캐시 키·타임코드 규칙이 문장/장면 계약과 맞는가.
5. `src/server/schema.py` · `src/server/store.py` · `src/server/jobs.py` — API 입력과 파이프라인 규격의 간극,
   편 메타·소재 기록이 `story.json` 을 망가짐 없이 저장되는가.
6. `docs/ARCHITECTURE.md`(이 문서) — 실제 코드와 어긋난 서술.

의도적으로 남겨 둔 것(알려진 부채):

- `src/planner/plan.py`(약 520줄)는 `finalize_plan`·`validate_plan` 이 커서 아직 한 파일이다.
  검증 규칙을 별도 `validation.py` 로 더 쪼갤 수 있다.
- `src/server/schema.py` 는 언어 정규화·slug·씬 예약 키·편 상태·소재 키를 `models.py` 와 **따로** 갖고 있다.
  서버가 파이프라인 패키지 없이 떠야 해서 import 결합을 피했고, 대신 규칙 불일치를
  `tests/test_architecture_boundaries.py` 가 검사한다.
- 합성기는 이름 선택이 프로필에 없다(기본 `ffmpeg` 고정, 코드로 주입 가능). 두 번째 합성기가
  생길 때 `profiles` 에 `composer: {name: ...}` 를 추가하는 편이 좋다.
- `src/planner/templates.py`(약 830줄)는 코드가 아니라 콘텐츠다. YAML 로 빼면 편집자는
  좋아지지만, 지금은 타입·기본값이 파이썬에 있어 그대로 둔다.
- 서버 렌더 잡은 프로세스 메모리에 있다(재시작하면 사라진다). 산출물은 `projects/{id}/` 에 남는다.
- `POST /projects/{id}/tts-sync` 는 동기 호출이다. 문장이 많고 엔진이 느리면 응답이 길어지므로,
  실제 제작이 붙으면 렌더처럼 잡 큐(``jobs.py``)로 옮기는 편이 좋다.
- `layout` 은 Phase 3 부터 **프리뷰와 렌더가 같은 값**을 쓴다. 흐름은
  `profiles/*.yaml layout` → (요청 override·저장값) → `models.SubtitleLayout` → `.ass` 의 `\an5\pos` +
  `MarginV`, FFmpeg 의 원어 자막 crop+boxblur/drawbox. `top_title_lines` 는 아직 5단계 썸네일/프리뷰
  전용이다(상단 제목은 렌더에 굽지 않는다).
- `subtitle_y` 의 기준은 **자막 블록의 가운데**다(프리뷰가 `top: y; translateY(-50%)` 로 놓는 것과 같다).
  `\pos` 를 쓸 수 없는 소비자를 위해 `subtitles.subtitle_margin_v` 가 같은 자리의 `MarginV` 를 계산한다.
- 원어 자막 블러는 **소재가 영상 클립인 장면**(`SceneRender.meta.source_kind == "video"`)에만 적용된다.
  카드/이미지로 그린 컷을 검게 가리지 않으려는 것이고, 강제로 모두 덮으려면 프로필
  `renderer.options.blur_scope: all` 을 쓴다. 건너뛴 장면은 `BuildResult.warnings` 에 남는다.
- 렌더러는 `profile.renderer_name` 으로 정한다 — `visual_renderer` 가 있으면 그 이름, 없으면
  `renderer.name` 이다. 둘이 다르면 `BuildResult.warnings` 에 어느 이름으로 렌더했는지 한 줄 남는다.
  Phase 3 에서 `product_promo` 의 둘을 `clip_kenburns` 로 맞춰 두었다(엔진이 생겼다).
- 프로필에는 `id` 와 `name` 이 둘 다 있다(기존 파일은 `name` 만, 새 파일은 `id`+`name`).
  선택 값은 `id` 이고 출력 이름은 `name` 이다. 파일 이름이 바뀌면 함께 맞춰야 한다.
