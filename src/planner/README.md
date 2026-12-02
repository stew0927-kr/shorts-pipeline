# 1단계 대본 플래너 (src/planner)

아이디어 한 줄을 **다국어(ko/en) 대본 + 2.5D 종이인형 연출 계획서**로 바꾼다.

```
아이디어 "바다 밑에서 잠든 크툴루의 도시"
        │
        ├─ 팔레트 자동 판별 ── presets/myth_palettes.yaml (cthulhu_abyss)
        ├─ 비트 구조 ───────── 훅(0~3초) → 전개 → 상승 → 반전 → 클라이맥스 → 여운/CTA
        └─ 컷마다 ─────────── 나레이션 ko/en, 제목, 비주얼 프롬프트,
                              camera / lighting / papercraft_elements, 길이·구간
```

외부 API 없이도 동작하고(`rule`), 키만 넣으면 LLM 으로 바꿀 수 있다(`openai`).
두 플래너의 출력 규격이 같아서 뒤 단계(렌더러·TTS·BGM·합성기)는 플래너를 몰라도 된다.

## 모듈 구성

| 파일 | 책임 |
| --- | --- |
| `contract.py` | 계획서 스키마 상수(5~6컷, 32/38초, 비트별 카메라/가중치), `PlanError`, `PlannerProvider` 인터페이스 |
| `text.py` | 언어 코드 정리, slug, 발화 길이 추정, 고유명사 이동, 제목 만들기(순수 함수) |
| `direction.py` | 팔레트에서 `camera` / `lighting` / `papercraft_elements` 를 만들고 빈 값을 채움 |
| `plan.py` | `finalize_plan`(계획서 완성) · `validate_plan`(검증) |
| `base.py` | 위 네 모듈을 모은 하위 호환 창구(`from src.planner.base import …` 는 그대로 동작) |
| `palette.py` / `templates.py` | `presets/myth_palettes.yaml` 로더 / 대본 문장·카메라 어휘·고유명사 표 |
| `rule_planner.py` / `openai_compatible_planner.py` | 두 구현체(같은 `PlannerProvider` 인터페이스) |

전체 구조와 확장 포인트는 [`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md) 참고.

## 빠른 시작

```bash
pip install -r requirements-planner.txt   # pyyaml (+ 테스트용 pytest)

# 요약만 보기
python -m src.planner "제우스의 마지막 예언" --seed 7

# JSON 저장 (렌더러 입력으로)
python -m src.planner "도깨비와 약속한 나무꾼" \
    --palette korean_folktale --lang ko --lang en --scenes 6 --duration 38 \
    --out examples/dokkaebi_plan.json

# 목록
python -m src.planner --list-palettes
python -m src.planner --list-planners
```

파이썬에서:

```python
from src.planner import create_planner, get_palette

planner = create_planner("rule", palette="cthulhu_abyss", seed=7)
plan = planner.generate_plan("바다 밑에서 잠든 크툴루의 도시", {"scenes": 6, "duration_s": 38})

plan["title"]                 # {'ko': ..., 'en': ...}
plan["scenes"][0]["camera"]   # {'move': 'slow_push_in', ...}
plan["scenes"][0]["narration"]["en"]
plan["warnings"]              # 번역 대체·길이 초과 같은 사람이 봐야 할 것들
```

기존 파이프라인과의 연결(1차 뼈대 PR 병합 후):

```python
from src.models import StoryScript
script = StoryScript.from_dict(plan)   # camera/lighting/papercraft_elements 는 scene.extras 로 보존
```

서버·스튜디오·에이전트에서(P2-2):

```bash
# 편 주제로 계획서를 만들고 story.json 을 그 대본으로 교체(apply=true 기본)
curl -s -X POST http://127.0.0.1:8000/api/projects/{id}/plan \
  -H 'content-type: application/json' \
  -d '{"palette": "greek_olympus", "scenes": 6}'

# 미리보기만(대본은 그대로)
curl -s -X POST http://127.0.0.1:8000/api/projects/{id}/plan -d '{"apply": false}'
```

MCP 로는 `shorts_plan_script`(같은 인자), 스튜디오는 ① 단계의 **AI로 대본 뽑기** 버튼입니다.
계획서의 `palette`/`audio`/`warnings` 는 `story.json` 의 `meta.control_room.plan` 에 남습니다.

렌더에서의 쓰임(P2-3):

* `palette.colors` 는 프로필 `palette` 보다 **우선**해 렌더러 색으로 들어갑니다(바뀐 역할 수를 경고로 남김).
* `audio` 는 BGM 설명·BPM·SFX 큐(서술)라 파일이 없어 렌더에 넣지 않고 경고만 남깁니다 —
  실제 음악은 대본 `bgm`(파일 경로) 또는 `--bgm` 으로 지정하세요.

## 계획서 규격 (`schema: shorts-pipeline/plan@1`)

| 필드 | 내용 |
| --- | --- |
| `slug`, `title{ko,en}`, `default_lang`, `languages` | 파일·자막·음성 언어 |
| `palette` | 프리셋 이름·색 역할 13종·대표 색·종이 질감·시각 언어(렌더러가 그대로 사용) |
| `audio` | `bgm{ko,en}` 설명, `tempo_bpm`, `key`, `sfx[]`(큐 이름 포함) |
| `scenes[]` | `id`, `role`, `time_range_s`, `duration_hint_s`, `heading`, `narration`, `visual` |
| `scenes[].camera` | `move`(아래 8종 중 하나), `speed`, `easing`, `label`, `describe{ko,en}` |
| `scenes[].lighting` | `preset`(팔레트 조명 이름), `key/fill/leak/haze` hex |
| `scenes[].papercraft_elements[]` | `name{ko,en}`, `layer`(1=앞 ~ 5=하늘), `depth`, `material`, `motion` |
| `meta` | 플래너 이름, 아이디어, 모델/시드, 목표·실제 길이, 비트 순서 |
| `warnings[]` | 사람이 확인해야 할 경고 |

카메라 어휘: `slow_push_in`, `slow_pull_out`, `lateral_pan_left`, `lateral_pan_right`,
`crane_up`, `tilt_down`, `orbit_parallax`, `pop_up_reveal`, `rack_focus_layers`.
장면 전환은 합성기 기본값인 `cut`, `fade` 만 쓴다.

## 두 가지 플래너

### `rule` — 기본/폴백 (무료·오프라인·결정적)

* `src/planner/templates.py` 의 비트 문장과 `presets/myth_palettes.yaml` 만 쓴다.
* 같은 `(아이디어, 팔레트, 시드)` 면 항상 같은 대본이 나온다(`hashlib` 기반 선택).
* 한국어 아이디어의 영어 대본은 고유명사 표(`GLOSSARY`)로 주제어만 옮기고, 문장은 장르별
  영어 템플릿으로 쓴다. 표에 없는 고유명사는 일반 표현으로 대체하고 `warnings` 에 남긴다.
  **완전한 번역이 필요하면 `openai` 플래너를 쓴다.**

### `openai` — OpenAI 호환 어댑터

| 환경변수 | 기본값 | 설명 |
| --- | --- | --- |
| `OPENAI_API_KEY` | (없음) | API 키. `localhost` 서버면 없어도 됨 |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | 호환 서버 주소 |
| `SHORTS_PLANNER_MODEL` | `gpt-4o-mini` | 모델 이름 (`OPENAI_MODEL` 도 인식) |

```bash
# OpenAI
export OPENAI_API_KEY=sk-... SHORTS_PLANNER_MODEL=gpt-4o-mini

# 로컬 Ollama (키 없이)
export OPENAI_BASE_URL=http://localhost:11434/v1 SHORTS_PLANNER_MODEL=llama3.1

# Gemini OpenAI 호환 엔드포인트
export OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai \
       OPENAI_API_KEY=... SHORTS_PLANNER_MODEL=gemini-2.0-flash

python -m src.planner "제우스의 마지막 예언" --planner openai
```

설정이 없으면 조용히 실패하지 않고, 무엇을 export 해야 하는지 적은
`PlannerConfigError` 를 던진다. 응답이 JSON 이 아니면 한 번만 재요청하고, 그래도 안 되면
`PlanError` 로 이유를 알려 준다. LLM 이 빠뜨린 조명·레이어·시간표는 `finalize_plan` 이
팔레트 값으로 채우므로, 프롬프트가 조금 어긋나도 렌더러 입력은 항상 완전하다.

## 팔레트 프리셋

`presets/myth_palettes.yaml` 에 세 종이 들어 있다.

| 이름 | 색 | 종이 | 소리 |
| --- | --- | --- | --- |
| `greek_olympus` | 대리석 화이트 · 올림푸스 골드 · 밤하늘 네이비 | 한지+대리석 결 | 웅장한 하프·벨, 팀파니 |
| `cthulhu_abyss` | 심해 청록 · 안개 보라 · 고서 양피지 | 고서 한지 | 저음 드론, 종이 갈리는 소리 |
| `korean_folktale` | 전래 한지 · 먹색 · 단청(석간주·청·양록) | 전래동화 한지 | 장구·피리·대금 |

색은 이름이 아니라 **역할**로 쓴다(`page`, `ground_light/dark`, `subject`, `subject_dark`,
`accent`, `accent_alt`, `ink`, `edge_light`, `haze`, `leak`, `key_light`). 순백·순검정은
로더가 거부한다(크림·잉크로 대체). 새 톤을 추가하려면 YAML 에 항목 하나를 넣고
`template:`(greek/cthulhu/folktale/generic)만 고르면 된다 — 코드 수정 없음.

## 테스트

```bash
python -m pytest -q
python -m unittest discover -s tests -v
```

`tests/test_planner_smoke.py` 가 팔레트 3종의 색·조명·BGM 톤, 5~6컷 구조, ko/en 문장,
camera/lighting/papercraft_elements, 결정성, 검증기, 샘플 재현, LLM 어댑터(주입한
transport), CLI 를 검사한다. `examples/cthulhu_sample.json` 은 같은 시드로 다시 만들 수 있다.

## 산문 품질 — 규칙 플래너가 납품 가능한 범위 (P2-4)

`rule` 플래너는 **신화·전래동화 장르의 5~6컷 쇼츠**를 키 없이 뽑는 엔진입니다. 문장은 장르
템플릿(비트별 3~4문장)과 주제어 치환으로 만들어지므로, 아래 범위까지는 그대로 납품할 수 있습니다.

| 보장하는 것 | 확인 방법 |
|---|---|
| 훅 3~4초 · 비트 순서(hook→setup→rise→turn→climax→resolve) | `python -m src.planner "..." --seed 7` |
| 평서 내레이션(설명조·존댓말·이모지 없음), 한 문장 = 한 호흡 | 3단계 타임코드표에서 문장 길이 확인 |
| 받침에 맞는 조사 접합(`{motif_ga}` — "보름달이 번쩍이자") | `tests/test_planner_smoke.py::PlanProseQualityTests` |
| 마지막 CTA 가 문장으로 읽힘("새 신화는 매주 한 편, 팔로우에서 이어진다.") | 같음 |
| ko/en 두 언어, 결정적(시드 고정) 재현 | `examples/cthulhu_sample.json` 재생성 테스트 |

다만 규칙 플래너의 한계는 **문장을 이해해서 쓰는 것이 아니라 조립한다**는 점입니다.

* 주제→장르는 **키워드 표**로 고릅니다. "인공지능이 쓴 편지"처럼 표에 없는 주제는 기본
  장르(그리스 신화) 문장으로 채워져, 신화 어투가 남습니다.
* 주제어는 고유명사 표(`GLOSSARY`)로 옮겨 문장 사이에 끼워 넣을 뿐, 사실·맥락을 더하지 않습니다.
* 비트별 문장이 고정이라 같은 팔레트·시드에서는 같은 문장이 나옵니다(재현성의 대가).
* 영어는 한국어 템플릿의 대응 문장이라 뉘앙스가 단순합니다.

**LLM 플래너가 필요한 경우** — 다음 중 하나라면 `planner=openai` 를 쓰세요(서버는
`POST /api/projects/{id}/plan {"planner":"openai"}`, CLI 는 `--planner openai`).

1. 신화·전래동화가 아닌 장르(뉴스·제품 리뷰·인물 소개·튜토리얼·브랜드 스토리)
2. 실존 인물·브랜드·제품처럼 **사실 확인이 필요한 주제**
3. 톤을 채널별로 바꿔야 할 때(정보형·판촉형·유머)
4. ko/en 외 언어, 또는 자연스러운 번역이 필요할 때
5. 같은 시드에서도 매번 다른 문장이 필요할 때

키가 없으면 LLM 경로는 조용히 실패하지 않습니다. CLI 는 `PlannerConfigError` 로 export 안내를,
서버는 `503` + `hint`("키 없이 대본을 만들려면 planner='rule'")를 돌려줍니다.

**납품 전 3분 점검**: ① 나레이션을 소리 내어 읽어 입에 붙는지 ② 주제어 조사(이/가)가 맞는지
③ 마지막 CTA 가 채널 약속과 맞는지. 셋 중 하나라도 어긋나면 ③ 단계에서 문장을 고치거나
LLM 플래너로 다시 뽑는 편이 빠릅니다.

## 알려진 한계

* `rule` 플래너는 ko/en 만 쓴다. 다른 언어를 요청하면 영어 문장으로 채우고 경고한다.
* `rule` 의 영어 문장은 장르 템플릿이라 주제어의 뉘앙스까지 옮기지는 못한다.
* `rule` 의 장르 선택은 키워드 표 기반이라, 표에 없는 주제는 기본 장르 문장으로 채워진다(위 "산문 품질" 참고).
* 길이 추정(`estimate_speech_s`)은 대략치다. 실제 TTS 음성·속도에 따라 ±20% 달라질 수 있다.
