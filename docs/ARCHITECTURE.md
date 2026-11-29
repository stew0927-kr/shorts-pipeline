# shorts-pipeline 구조 지도

이 문서는 **코드를 고치기 전에 어디를 봐야 하는지**를 5분 안에 알려 주는 지도입니다.
구조 리뷰·아키텍처 변경 때 이 문서 → `src/models.py` → `src/pipeline.py` 순으로 읽으면
전체 데이터 흐름이 잡힙니다. 규격(대본 JSON, 계획서)의 필드 표는 `README.md` 와
`src/planner/README.md` 에 있고, 이 문서는 "누가 무엇을 만들고 누가 소비하는가"에 집중합니다.

- 마지막 갱신: 2026-11-29 (구조 정리 PR)
- 테스트: `python -m pytest -q` → 91 passed (ffmpeg/Pillow 없으면 해당 테스트만 skip)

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
RenderRequest.from_profile(scene, lang, duration, out_dir, profile)
      │  VisualRenderer.render  (스틸 → 옵션으로 켄번즈 클립)
      ▼
SceneRender[]  (still_path / clip_path, 폴백 시 requested_renderer+fallback_reason)
      │
      ▼
Composer.compose(renders, tracks, cues, out_path, bgm, title)
      │  FFmpegComposer: 장면 정규화 → concat → 자막(.ass burn-in) → 나레이션+BGM ducking → mux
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

---

## 2. 레이어와 의존 규칙

| 레이어 | 모듈 | import 해도 되는 것 | 하면 안 되는 것 |
|---|---|---|---|
| ① 계약 | `src/models.py` | 표준 라이브러리만 | 프로젝트 내부 모듈 전부(`TYPE_CHECKING` 타입 힌트 제외) |
| ② 순수 유틸 | `src/subtitles.py`, `src/media.py` | ①, 표준/외부(ffmpeg 실행) | 엔진 구현체, 오케스트레이션 |
| ③ 설정 | `src/profile.py` | ①, PyYAML | 엔진 구현체 |
| ④ 인터페이스 | `providers/tts/base.py`, `providers/renderer/base.py`, `composer/base.py`, `planner/contract.py` | ①~③ | 구체 엔진 구현체 |
| ⑤ 엔진 구현 | `providers/tts/*_provider.py`, `providers/renderer/*_renderer.py`·`*_adapter.py`, `composer/ffmpeg_composer.py`, `planner/rule_planner.py`·`openai_compatible_planner.py` | ①~④ | `src/pipeline.py`, `src/cli.py` |
| ⑥ 오케스트레이션 | `src/pipeline.py` | ①~④ + 레지스트리(`create_*`) | 구체 엔진 모듈 직접 import |
| ⑦ 입구 | `src/cli.py`, `src/planner/__main__.py`, `src/server/*`, `src/mcp_bridge/*` | 모든 레이어 | — |

지키고 싶은 규칙 세 가지입니다.

1. **계약은 한곳**: 단계 사이에 오가는 값은 `src/models.py` 에만 있다. 새 단계를 추가해도
   "무엇을 주고받는가"는 이 파일 하나로 답할 수 있어야 한다.
2. **오케스트레이션은 이름만 안다**: `pipeline.py` 는 `create_tts(...)`, `create_renderer(...)`,
   `create_composer(...)` 로 엔진을 만들고 인터페이스 타입으로만 호출한다.
3. **서버는 파이프라인 없이도 뜬다**: `src/server`·`src/mcp_bridge` 는 `src.pipeline` 을
   함수 안에서 지연 import 한다. 서버만 있는 브랜치에서도 API 가 살아 있어야 하기 때문이다.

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
ui/         스튜디오 프로토타입(정적 HTML/CSS/JS)
```

`src/` 아래 파일 하나하나의 책임입니다(숫자는 2절의 레이어).

| 경로 | 레이어 | 책임 |
|---|---|---|
| `src/__init__.py` | — | 패키지 버전(`__version__`) |
| `src/__main__.py` | ⑦ | `python -m src` → `cli.main()` |
| `src/models.py` | ① | 모든 단계가 공유하는 데이터 계약(4절) |
| `src/subtitles.py` | ② | 자막 큐 분할, 자막 폭/타임코드(순수 함수, ffmpeg 불필요) |
| `src/media.py` | ② | ffmpeg/ffprobe 탐색, 길이 측정, 스틸→켄번즈 클립, 무음 WAV |
| `src/profile.py` | ③ | `profiles/*.yaml` 로딩(`extends` 병합), 색 유틸(hex↔ASS) |
| `src/pipeline.py` | ⑥ | 빌드 순서만: TTS → 길이 → 자막 큐 → 렌더 → 합성 → `BuildResult` |
| `src/cli.py` | ⑦ | `build` / `inspect` / `voices` / `profiles` 명령 |
| `src/composer/__init__.py` | ④⑤ | 합성기 레지스트리(`create_composer`, `composer_names`) |
| `src/composer/base.py` | ④ | `Composer` 인터페이스(`compose` → `ComposeArtifacts`) |
| `src/composer/ffmpeg_composer.py` | ⑤ | FFmpeg 합성기: `.ass` 생성, 클립 정규화, 나레이션 패딩, BGM ducking, mux |
| `src/providers/__init__.py` | — | 공급자 패키지 표시 |
| `src/providers/tts/__init__.py` | ④⑤ | TTS 레지스트리(`create_tts`, `provider_names`) |
| `src/providers/tts/base.py` | ④ | `TTSProvider` 인터페이스(`synthesize` 하나만 구현) |
| `src/providers/tts/edge_tts_provider.py` | ⑤ | 무료 다국어 음성 + 단어 타임스탬프 |
| `src/providers/tts/silent_provider.py` | ⑤ | 오프라인 무음(테스트/CI/드라이런) |
| `src/providers/renderer/__init__.py` | ④⑤ | 렌더러 레지스트리(`create_renderer`, `renderer_names`) |
| `src/providers/renderer/base.py` | ④ | `VisualRenderer` 인터페이스 + 스틸→클립 기본 구현 |
| `src/providers/renderer/simple_card_renderer.py` | ⑤ | Pillow 종이 카드 테스트 컷 |
| `src/providers/renderer/papercraft_adapter.py` | ⑤ | xikhar/papercraft `capture.py` 연동, 폴백 사실 보고 |
| `src/planner/__init__.py` | ④⑤ | 플래너 레지스트리(`create_planner`, `PLANNERS`) |
| `src/planner/__main__.py` | ⑦ | `python -m src.planner "아이디어"` CLI |
| `src/planner/contract.py` | ④ | 계획서 스키마 상수·오류·`PlannerProvider` 인터페이스 |
| `src/planner/text.py` | ② | 언어/slug/발화 길이/제목 등 순수 텍스트 유틸 |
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
| `src/server/app.py` | ⑦ | FastAPI 앱 팩토리(프로젝트 CRUD·렌더 잡·메타) |
| `src/server/schema.py` | ⑦ | `story.json` 정규화·검증(API 입력 → 파이프라인 규격) |
| `src/server/store.py` | ⑦ | `projects/` JSON 저장소(원자적 쓰기, `story.json` 단일 진실) |
| `src/server/jobs.py` | ⑦ | 백그라운드 렌더 잡 큐(`JobRegistry`, `RenderRunner`) |
| `src/mcp_bridge/__init__.py` | ⑦ | MCP 브릿지 공개 API |
| `src/mcp_bridge/__main__.py` | ⑦ | stdio MCP 서버 진입점 |
| `src/mcp_bridge/server.py` | ⑦ | MCP 프로토콜 처리(`initialize` / `tools.list` / `tools.call`) |
| `src/mcp_bridge/tools.py` | ⑦ | 도구 4종 명세 + Local/Http 백엔드 |
| `tests/test_pipeline_smoke.py` | — | 모델·프로필·자막·렌더·합성·CLI 스모크(ffmpeg 있으면 실제 mp4) |
| `tests/test_planner_smoke.py` | — | 팔레트·비트·검증기·LLM 어댑터·플래너 CLI |
| `tests/test_server_smoke.py` | — | API CRUD·잡 상태·MCP 브릿지·스텁 파이프라인 경로 |
| `tests/test_architecture_boundaries.py` | — | 레이어 경계(계약 위치·구체 엔진 import·규칙 중복·문서 최신성) 가드 |

## 4. 핵심 데이터 계약 (`src/models.py`)

`models.py` 는 "이 파이프라인이 주고받는 모든 값"입니다. 리뷰에서 데이터 계약을 바꾸려면
이 표를 먼저 고치고, 소비처(아래 "쓰는 곳")를 확인하세요.

| 객체 | 만드는 곳 | 쓰는 곳 | 핵심 필드 |
|---|---|---|---|
| `LocalizedText` | 대본/계획서 JSON, 플래너 | 전 단계 | `{lang: 문장}`, `resolve(lang)` 폴백 규칙 |
| `SceneSpec` | `StoryScript.from_dict` | pipeline, renderer, server | `id`, `narration`, `heading`, `visual`, `asset`, `duration_hint_s`, `mood`, `transition`, `extras` |
| `StoryScript` | 대본 JSON / 플래너 plan | pipeline, cli, server, mcp | `slug`, `title`, `default_lang`, `scenes[]`, `bgm`, `meta` |
| `RenderRequest` | `pipeline` (`from_profile`) | `VisualRenderer` 구현체 | `scene`, `lang`, `duration_s`, `size`, `fps`, `palette`, `options` |
| `WordTiming` | TTS 공급자 | `subtitles` | `word`, `start_s`, `end_s` |
| `NarrationTrack` | TTS 공급자 | pipeline, composer | `duration_s`, `audio_path`, `words`, `voice`, `provider` |
| `SubtitleCue` | `subtitles.split_cues` | composer(.ass), `BuildResult` | `start_s`, `end_s`, `text` |
| `SceneRender` | `VisualRenderer.render` | composer, `BuildResult`, server | `still_path`, `clip_path`, `renderer`, `requested_renderer`, `fallback_reason`, `meta` |
| `ComposeArtifacts` | `Composer.compose` | pipeline | `output_path`, `subtitle_path`, `narration_path`, `mix_path` |
| `BuildResult` | `pipeline.build_language` | cli, server.jobs | `output_path`, `duration_s`, `scenes[]`, `cues[]`, `warnings[]`, `work_dir` |

두 가지 요청/출력 규격도 함께 기억하면 됩니다.

- **대본 JSON(`StoryScript`)**: `slug` · `title{lang}` · `default_lang` · `scenes[{id, narration, heading?, visual?, asset?, duration_hint_s?, mood?, transition?}]` · `bgm?` · `meta?`.
  모르는 씬 키는 `SceneSpec.extras` 로 보존되어 렌더러/서버가 확장 필드를 쓸 수 있습니다.
- **계획서(`plan@1`)**: 위 대본의 상위 호환이며 `palette` · `audio` · `scenes[].camera/lighting/papercraft_elements/role/time_range_s` · `warnings[]` 가 추가됩니다.
  `StoryScript.from_dict(plan)` 이 그대로 받습니다.

폴백 계약: 렌더러가 다른 렌더러로 대신 그리면 `SceneRender.requested_renderer`(원래 요청)와
`fallback_reason`(사유)을 채웁니다. 파이프라인은 **이 두 필드만** 보고 경고를 남기므로,
`meta` 안의 어댑터별 키(`papercraft_error` 등)에 오케스트레이션이 결합되지 않습니다.

---

## 5. 확장 포인트 — 무엇만 고치면 되나

| 하고 싶은 것 | 새로 쓰는 파일 | 등록 | 건드리지 않아도 되는 것 |
|---|---|---|---|
| 새 대본 플래너(예: 다른 LLM) | `src/planner/my_planner.py` (`PlannerProvider` 상속, `generate_plan` 구현) | `src/planner/__init__.py` 의 `PLANNERS` 에 한 줄 | 파이프라인·렌더러·합성기·CLI(`--planner` 로 선택) |
| 새 TTS 엔진(유료 포함) | `src/providers/tts/my_tts.py` (`TTSProvider` 상속, `synthesize` 구현) | `src/providers/tts/__init__.py` 의 `PROVIDERS` 에 한 줄 | 자막·렌더·합성. 프로필의 `tts.provider` 값만 바꾼다 |
| 새 비주얼 렌더러(이미지 API 등) | `src/providers/renderer/my_renderer.py` (`render_still` 만 구현해도 동작) | `src/providers/renderer/__init__.py` 의 `RENDERERS` 에 한 줄 | TTS·자막·합성. `--renderer` 또는 프로필 `renderer.name` |
| 새 합성기(외부 영상 서비스 등) | `src/composer/my_composer.py` (`Composer` 상속, `compose → ComposeArtifacts`) | `src/composer/__init__.py` 의 `COMPOSERS` 에 한 줄 | 렌더·TTS·자막. `build_language(..., composer=...)` 로 주입 |
| 새 채널 컨셉(색·자막·음성) | `profiles/my_channel.yaml` (`extends: default.yaml`) | 없음(이름으로 로딩) | 코드 전체. `--profile my_channel` |
| 새 팔레트(색 역할·조명·BGM·소품) | `presets/myth_palettes.yaml` 에 항목 추가 | 없음 | 코드 전체. 플래너가 이름/키워드로 자동 선택 |
| 새 장르 문장 템플릿 | `src/planner/templates.py` 에 `TEMPLATES` 항목 추가 | 없음 | 플래너 로직(`rule_planner.py`) |
| 새 언어 지원 | 프로필 `tts.voice_by_lang` + 대본/계획서에 문장 추가 | 없음 | 코드 전체(문장이 없으면 기본 언어로 폴백 + 경고) |
| 새 API 엔드포인트/도구 | `src/server/app.py`, `src/mcp_bridge/tools.py` | — | 파이프라인 코어 |

엔진을 새로 붙일 때의 공통 규칙: ① 인터페이스(ABC)를 상속하고 `name` 클래스 속성을 준다.
② 레지스트리에 `이름: 클래스` 한 줄을 추가한다. ③ "사용 가능한가"는 `available()` 로
`(bool, 사람이 읽을 사유)` 를 돌려준다(설치/키 문제를 조용히 넘기지 않기 위해서).

---

## 6. 설정 지도 — 값이 어디에 있나

| 종류 | 위치 | 예 |
|---|---|---|
| 채널 스타일(해상도·자막·음성·렌더러·팔레트) | `profiles/*.yaml` | `profiles/myth_papercraft.yaml` |
| 이야기 톤(색 역할·조명·BGM·소품·모티프) | `presets/myth_palettes.yaml` | `palette: greek_olympus` |
| 대본 문장·카메라 어휘·고유명사 | `src/planner/templates.py` | `TEMPLATES`, `CAMERA_MOVES`, `GLOSSARY` |
| 플래너 기본값(5~6컷, 32/38초, 비트 가중치) | `src/planner/contract.py` | `DEFAULT_SCENE_COUNT`, `DEFAULT_DURATION_S`, `ROLE_WEIGHT` |
| 발화 속도 추정(자막 길이 예산) | `src/planner/text.py` | `KO_CHARS_PER_SEC`, `EN_WORDS_PER_SEC` |
| 자막 최소 표시 시간 | `src/subtitles.py` | `MIN_CUE_S` |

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
| `SHORTS_RENDER_MODE` | `src/server/jobs.py` | `auto` (`pipeline` / `mock` 로 고정 가능) |
| `SHORTS_API_BASE_URL` | `src/mcp_bridge/tools.py` | 없으면 로컬 저장소 직접 사용 |
| `SHORTS_CORS_ALLOW_ORIGINS` | `src/server/app.py` | `*`(로컬 전용) |

`src/subtitles.py` 의 `MIN_CUE_S` 처럼 코드 상수로 남긴 값은 "프로필로 열면 오히려
규격이 흔들리는" 자막 표시 규칙입니다. 프로필로 옮길 후보 목록은 8절 참고.

---

## 7. 테스트

```bash
pip install -r requirements-dev.txt      # pytest (+ requirements.txt)
python -m pytest -q                      # 전체(91)
python -m pytest tests/test_architecture_boundaries.py -q   # 구조 가드만
python -m unittest discover -s tests -v  # unittest 로도 동작
```

| 파일 | 지키는 것 |
|---|---|
| `tests/test_pipeline_smoke.py` | 모델 파싱·검증, 프로필 extends, 자막 큐(단어 타임스탬프 유/무), `.ass`, `simple_card` 스틸, papercraft 장면 계약·폴백, CLI, (ffmpeg 있으면) 실제 mp4 합성 |
| `tests/test_planner_smoke.py` | 팔레트 3종, 5~6컷 구조, ko/en 문장, camera/lighting/papercraft_elements, 결정성, 검증기, LLM 어댑터(주입 transport), 플래너 CLI |
| `tests/test_server_smoke.py` | 프로젝트 CRUD, 씬 수정, 잡 상태 전이, MCP 도구 4종, 파이프라인 없는 스텁 환경 경로 |
| `tests/test_architecture_boundaries.py` | `models.py` 표준 라이브러리 전용, `pipeline.py` 가 구체 엔진을 import 하지 않음, 렌더 계약 단일 출처, 서버/모델 규칙 일치, 이 문서의 모듈 목록 최신성 |

ffmpeg/Pillow 가 없는 환경에서는 실제 합성·스틸 테스트가 skip 되고 나머지는 그대로 돕니다.

---

## 8. 리뷰할 때 보는 순서와 남겨 둔 것

리뷰 순서(권장):

1. `src/models.py` — 계약이 충분한가(필드 누락/의미 중복).
2. `src/pipeline.py` — 순서·경고·실패 처리. 여기서 보이는 구체 엔진 의존은 냄새.
3. `src/composer/base.py` · `providers/*/base.py` · `planner/contract.py` — 인터페이스가 얇고 일관적인가.
4. `src/server/schema.py` · `src/server/jobs.py` — API 입력과 파이프라인 규격의 간극.
5. `docs/ARCHITECTURE.md`(이 문서) — 실제 코드와 어긋난 서술.

의도적으로 남겨 둔 것(알려진 부채):

- `src/planner/plan.py`(약 520줄)는 `finalize_plan`·`validate_plan` 이 커서 아직 한 파일이다.
  검증 규칙을 별도 `validation.py` 로 더 쪼갤 수 있다.
- `src/server/schema.py` 는 언어 정규화·slug·씬 예약 키를 `models.py` 와 **따로** 갖고 있다.
  서버가 파이프라인 패키지 없이 떠야 해서 import 결합을 피했고, 대신 규칙 불일치를
  `tests/test_architecture_boundaries.py` 가 검사한다.
- 합성기는 이름 선택이 프로필에 없다(기본 `ffmpeg` 고정, 코드로 주입 가능). 두 번째 합성기가
  생길 때 `profiles` 에 `composer: {name: ...}` 를 추가하는 편이 좋다.
- `src/planner/templates.py`(약 830줄)는 코드가 아니라 콘텐츠다. YAML 로 빼면 편집자는
  좋아지지만, 지금은 타입·기본값이 파이썬에 있어 그대로 둔다.
- 서버 렌더 잡은 프로세스 메모리에 있다(재시작하면 사라진다). 산출물은 `projects/{id}/` 에 남는다.
