# shorts-pipeline

릴스/쇼츠를 **대본 JSON 한 장 + 프로필 YAML 한 장**으로 뽑는 파이썬 파이프라인입니다.
나레이션(TTS) → 장면 길이 확정 → 9:16 비주얼 렌더 → 자막(.ass) → 나레이션+BGM 믹싱(ducking) → `output_{lang}.mp4`.

첫 번째 채널 컨셉은 **신화 쇼츠 · 2.5D 종이인형 · 다국어(ko/en) 나레이션 + BGM + 자막**이고,
`profiles/myth_papercraft.yaml` 이 그 프리셋입니다. 코드는 채널에 묶여 있지 않아서,
다른 컨셉은 프로필 하나를 더 쓰고, 유료 TTS/이미지 엔진은 어댑터 하나를 더 쓰고,
종이 디오라마는 [`xikhar/papercraft`](https://github.com/xikhar/papercraft) 프로젝트를 연결하면 됩니다.

```
StoryScript(JSON) ─┬─ profile(default | myth_papercraft | 내 프로필)
                   └─ lang(ko, en, ja, ...)
        │
        ├─ TTSProvider   edge_tts(무료) · silent(오프라인) · [유료 엔진 자리]
        ├─ VisualRenderer simple_card(Pillow) · clip_kenburns(키 없이 줌·패닝) · papercraft(3D 종이) · [이미지 API 자리]
        └─ FFmpegComposer 자막(.ass, 위치·원어 블러 반영) + 나레이션 + BGM ducking → output_{lang}.mp4
```

---

## 1. 빠른 시작

```bash
# 1) 파이썬 의존성 (3.10+)
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2) ffmpeg (합성에 필수)
#    macOS:  brew install ffmpeg
#    Ubuntu: sudo apt install ffmpeg
#    Windows: winget install Gyan.FFmpeg
#    또는 pip install imageio-ffmpeg  (시스템 설치 없이 번들 바이너리 사용)

# 3) 네트워크/크레딧 없이 타임라인만 확인 (무음 추정)
python -m src.cli build --script examples/myth_zeus_sample.json --profile myth_papercraft --dry-run

# 4) 실제 나레이션으로 한국어+영어 한 번에 빌드
python -m src.cli build --script examples/myth_zeus_sample.json \
    --profile myth_papercraft --lang ko --lang en
```

결과:

```
output/output_ko.mp4        # 1080x1920, H.264/AAC, 자막 burn-in
output/output_en.mp4
build/<slug>/<lang>/        # 중간 산출물(장면 클립, 나레이션 wav, mix.wav, subtitles_<lang>.ass)
```

> `myth_papercraft` 는 렌더러 이름이 `papercraft` 지만, papercraft 프로젝트가 아직 연결되지 않았으면
> 자동으로 `simple_card` 로 떨어져 같은 팔레트의 종이 카드 테스트 컷을 만듭니다(경고로 알려 줍니다).
> 연결 방법은 [5. 비주얼](#5-비주얼-렌더러) 참고.

유용한 명령:

```bash
python -m src.cli profiles                                  # 프로필 목록
python -m src.cli inspect  --script examples/myth_zeus_sample.json --profile myth_papercraft
python -m src.cli voices   --provider edge_tts --lang ko     # 음성 목록
python -m src.cli build ... --stills-only                    # 클립 없이 스틸만(빠른 프리뷰)
python -m src.cli build ... --clean                          # 빌드 후 중간 산출물 삭제
python -m src.cli build ... --json                           # 결과 JSON
```

---

## 2. 폴더 구조

```
shorts-pipeline/
├─ profiles/        채널 스타일 YAML (default, myth_papercraft, product_promo)
├─ presets/         팔레트 프리셋 (myth_palettes.yaml)
├─ examples/        샘플 대본·계획서 JSON
├─ src/             실행 코드
│  ├─ models.py     단계 사이 데이터 계약(StoryScript, RenderRequest, SceneRender …)
│  ├─ subtitles.py  자막 큐·폭 계산(순수 함수)
│  ├─ pipeline.py   빌드 순서(TTS → 길이 → 자막 → 렌더 → 합성)
│  ├─ cli.py        build / inspect / voices / profiles
│  ├─ composer/     Composer 인터페이스 + FFmpeg 합성기
│  ├─ providers/    TTS · 렌더러 인터페이스와 레지스트리, 구현체
│  ├─ planner/      계획서 규격·플래너(rule/openai)·팔레트·템플릿
│  ├─ server/       FastAPI 서버(프로젝트·편 상태·소재 필터·tts-sync·렌더 잡)
│  └─ mcp_bridge/   관제실/Hermes 용 MCP 도구
├─ tests/           pytest 스모크 + 구조 경계 테스트
├─ docs/            ARCHITECTURE.md(구조 지도), ROADMAP.md(수정 계획), 연동·UI·비용(GCP 크레딧) 문서
└─ ui/              스튜디오 6단계 편 작업 화면 + 디자인 프로토타입(정적 HTML/CSS/JS)
```

**파일별 책임, 데이터 계약, 확장 포인트(새 TTS·렌더러·플래너·프로필을 어디에 붙이는지)는
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) 한 장에 정리되어 있습니다.** 코드를 고치기 전에
그 문서의 1~3절(흐름·레이어·파일 책임)을 먼저 보세요.

> GCP $300 환영 크레딧(**2026-11-30 ~ 2027-02-28**)으로 이 파이프라인을 24시간 서버·렌더 워커·스토리지에
> 올리는 방법과, 그 크레딧으로 **결제되지 않는 곳**(AI Studio Gemini API·구 Vertex AI)은
> [`docs/GCP_CREDIT_GUIDE.md`](docs/GCP_CREDIT_GUIDE.md) 에 정리되어 있습니다.

> 2026-12-01 전수 감사에서 나온 고칠 것(P0 5 · P1 9 · P2 8)과 작업 순서·완료 기준은
> [`docs/ROADMAP.md`](docs/ROADMAP.md) 에 체크리스트로 있습니다. 코드를 고치기 전에
> 지금 어디까지 끝났는지(`[x]`)를 먼저 보세요.

---

## 3. 대본(StoryScript) 규격

```json
{
  "slug": "myth-zeus-birth-of-athena",
  "title": { "ko": "제우스의 머리에서 태어난 여신", "en": "The Goddess Born from Zeus's Head" },
  "default_lang": "ko",
  "bgm": null,
  "meta": { "series": "그리스로마 신화" },
  "scenes": [
    {
      "id": "scene_01",
      "heading": { "ko": "예언", "en": "The Prophecy" },
      "narration": {
        "ko": "밤이 올림포스를 덮었다. 제우스는 예언을 떠올린다.",
        "en": "Night fell over Olympus. Zeus remembered the prophecy."
      },
      "visual": {
        "ko": "겹친 종이 산등성이와 크림색 달, 테라코타 신전, 망토를 두른 제우스 실루엣.",
        "en": "Layered paper ridges, a cream moon, a terracotta temple, a cloaked Zeus silhouette."
      },
      "mood": "night",
      "duration_hint_s": 8.0
    }
  ]
}
```

| 필드 | 필수 | 설명 |
|---|---|---|
| `slug` | – | 출력 파일·작업 폴더 이름. 없으면 제목에서 만든다 |
| `title` | – | 문자열이면 기본 언어(ko)로 취급 |
| `default_lang` | – | 기본 `ko`. 문장이 없는 언어는 이 언어로 떨어진다 |
| `scenes[].id` | – | 없으면 `scene_01` … 자동 |
| `scenes[].narration` | ✔ | 문자열 또는 `{언어: 문장}`. 이 길이가 장면 길이를 정한다 |
| `scenes[].heading` | – | 카드/장면 제목 |
| `scenes[].visual` | – | 렌더러 프롬프트(papercraft `shorts_scene.json` 으로 전달) |
| `scenes[].asset` | – | 장면 이미지 경로(있으면 카드가 그림을 채운다) |
| `scenes[].duration_hint_s` | – | 최소 길이. 나레이션이 짧아도 이만큼 유지 |
| `scenes[].mood` | – | `dawn` / `day` / `dusk` / `night` (papercraft 조명 힌트) |
| `bgm` | – | 문자열 또는 언어별 경로. CLI `--bgm` 이 우선 |

**언어 코드**: `ko`, `en`, `ko-KR`, `en-US` 모두 허용하고 내부에서는 소문자·하이픈으로 정규화합니다.
`ko-KR` 요청은 `ko` 문장으로, `ja` 요청은 기본 언어(ko) 문장으로 떨어집니다(경고 출력).

**자막 타이밍**: TTS 가 단어 타임스탬프를 주면(edge-tts) 그 시간에 맞추고, 없으면 음성 길이를
글자 수 비례로 나눕니다. 문장 → 줄(자막 폭) → 큐(최대 줄 수) 순으로 묶어서, 두 줄을 넘겨 잘리는 일이 없습니다.

---

## 4. 프로필

```yaml
name: myth_papercraft
extends: default.yaml      # 부모를 깊은 병합(자식 우선)

video:   { width: 1080, height: 1920, fps: 30, crf: 19, preset: medium }
audio:   { bgm_gain_db: -19, head_padding_s: 0.30, tail_padding_s: 0.65,
           ducking: { enabled: true, threshold: 0.05, ratio: 10 } }
subtitles: { font_name: "Noto Serif KR", font_size: 54, margin_v: 250, max_chars_per_line: 18 }
tts:     { provider: edge_tts, rate: "-4%", voice_by_lang: { ko: ko-KR-HyunsuMultilingualNeural } }
renderer: { name: papercraft, options: { fallback: simple_card } }
palette:   { page: "#f0e2c6", accent: "#a8452f", ink: "#241708", ... }
output:  { dir: output, work_dir: build, filename: "output_{lang}.mp4" }
```

- **팔레트 역할**은 papercraft 의 `references/palettes.md` 규칙을 따릅니다:
  `page`(바탕) · `ground_light/dark`(바닥) · `subject(-dark)`(주 피사체) · `accent`/`accent_alt`(강조 1~2) ·
  `ink`(선/잉크, 순검정 금지) · `edge_light`(잘린 단면 하이라이트) · `haze` · `leak`(빛이 새는 색).
  렌더러와 자막이 같은 팔레트를 쓰므로 채널 컨셉을 바꿀 때 YAML 한 곳만 고치면 됩니다.
- **자막 안전 영역**: 세로 영상 하단 UI(캡션·버튼)를 피해 `margin_v` 를 크게(250~260) 둡니다.
- `output.filename` 에는 `{lang}` 이 반드시 있어야 합니다(없으면 로딩 단계에서 오류).

### 4-1. 채널 컨셉 필드 (멀티 프로필)

같은 엔진·같은 UI 위에서 편을 만들 때 고른 프로필에 따라 **소재 방식·렌더러·말투·배속·배치**가
자동으로 바뀝니다. 값은 모두 선택이고 없으면 기본값이 쓰입니다.

```yaml
id: product_promo            # 프로필 선택 값(GET /api/profiles 의 id)
label: "상품 · 판촉/리뷰"      # UI 에 보이는 이름
sourcing_mode: media_basket   # palette_prompt(생성) | media_basket(모아 둔 소재) | manual
visual_renderer: clip_kenburns # 렌더러 선택(없으면 renderer.name). 둘이 다르면 경고가 남는다
planner_tone: hooking_promo   # epic_story | hooking_promo | informative (src/planner/hooks.py)
tts_default_speed: 1.15       # 숫자 배속(1.15 -> rate "+15%")
layout:
  top_title_lines: 2          # 상단 고정 제목 줄 수(5단계 썸네일·프리뷰)
  subtitle_y: 0.46            # 자막 세로 위치(0=맨 위, 1=맨 아래, 블록 가운데) — 렌더에 반영
  blur_original_subtitles: true  # 소재에 박힌 원어 자막을 가린다 — 렌더에 반영
  blur_box:                   # 가릴 영역(화면 비율 0~1). 생략하면 기본 영역(아래 74%~92%)
    x: 0.0
    y: 0.74
    width: 1.0
    height: 0.18
    mode: blur                # blur(박스 블러) | band(반투명 가림)
    strength: 26              # blur=반경(px), band=불투명도(%)
```

- 예시: [`profiles/product_promo.yaml`](profiles/product_promo.yaml) (`default.yaml` 을 extends).
- `layout` 은 **실제 렌더에 들어갑니다**(Phase 3). 자막은 `.ass` 의 `\an5\pos` 로 그 자리에 놓이고
  (Style `MarginV` 도 같은 자리로 계산), 원어 자막 블러는 FFmpeg `crop+boxblur`(또는 `drawbox`)로 굽습니다.
  블러는 **소재가 영상 클립인 장면**에만 적용됩니다(카드/이미지 컷을 가리지 않게).
  모두 덮고 싶으면 `renderer.options.blur_scope: all`.
- 우선순위: 렌더 요청의 `subtitle_y`/`blur_original_subtitles` → 프로젝트 저장값
  (`story.json` 의 `meta.control_room.render`) → 프로필 `layout`. 요청에 실어 보내면 저장되어
  다음 렌더도 같은 자리에서 시작합니다.
- 프로필 목록은 `GET /api/profiles` 로 API 키 없이 바로 나옵니다(YAML 만 읽습니다).

---

## 5. 비주얼 렌더러

### 5-0. `clip_kenburns` (외부 키 없이 "계속 움직이는 컷")

이미 있는 소재만으로 움직임을 만듭니다. 외부 영상 API 키도 네트워크도 쓰지 않습니다.

- 정지 이미지 → FFmpeg `zoompan` 으로 줌인/줌아웃/좌우·상하 패닝/대각선(`zoom_pan`), 9:16 1080×1920·30fps
- 이미 찍힌 클립(.mp4) → 요청 길이로 자르고 9:16 스케일·크롭(짧으면 반복). `video_zoom` 을 주면 천천히 줌도
- 소재는 씬의 `asset`, 씬 확장 필드(`asset_path`/`source`/`clip`), 옵션 `assets`/`assets_dir` 순으로 찾습니다
- 소재가 없으면 기본 카드 그림 위에 같은 움직임을 입힙니다(`meta.source_kind = "card"`, 컷이 비지 않게)

```yaml
renderer:
  name: clip_kenburns
  options:
    motion: auto     # auto | zoom_in | zoom_out | pan_left | pan_right | pan_up | pan_down | zoom_pan
    zoom: 1.12       # 정지 이미지 확대 폭
    video_zoom: 1.0  # 클립에도 줌을 얹고 싶을 때 1.02~1.10
    assets_dir: null
    fallback: simple_card
```

### 5-1. `simple_card` (기본, 의존성 없음)

Pillow 만으로 9:16 종이 질감 카드를 만듭니다. 종이 결(그레인·섬유·비네트), 겹친 종이 언덕,
카드(잘린 단면 + 빛 받는 모서리 + 그림자), 제목/발췌/장면 인장, 진행 표시까지 그립니다.
아트가 없어도 파이프라인 전체를 검증할 수 있고, **종이 프리셋의 색·타이포 방향을 싸게 미리 보는 용도**입니다.
클립은 스틸을 살짝 밀어 넣는 켄번즈로 만들고, 스틸만 원하면 `--stills-only`.

### 5-2. `papercraft` (2.5D 종이 디오라마)

[`xikhar/papercraft`](https://github.com/xikhar/papercraft)(MIT) 는 three.js 로 "사진 찍은 종이 모형"을 만들고
`scripts/capture.py` 로 9:16 클립/스틸을 뽑는 에이전트 스킬입니다. 이 파이프라인은 **배관만** 담당합니다.

```bash
npx skills add xikhar/papercraft
export PAPERCRAFT_HOME=~/.agents/skills/papercraft     # capture.py 가 있는 스킬 폴더
# papercraft 로 세계를 한 번 만들어 두고, 그 프로젝트 폴더를 프로필에 지정
```

선행 조건(스킬을 실제로 쓸 때만):

- **Node 18+** (`npx`) — `capture.py` 는 Node 로 three.js 장면을 띄웁니다.
- **Playwright Chromium** — `npx playwright install chromium` (헤드리스 브라우저로 장면을 찍습니다).
- 스킬 폴더에 `scripts/capture.py` 와 `references/palettes.md` 가 있어야 합니다.
- 없으면 프로필의 `fallback`(기본 `simple_card`)으로 그리고 `warnings` 에 이유를 남깁니다.
  Docker 이미지에는 Node 가 없어 papercraft 프로필도 fallback 으로 렌더됩니다.

```yaml
renderer:
  name: papercraft
  options:
    papercraft_home: null          # 또는 환경변수 PAPERCRAFT_HOME
    project: worlds/olympus        # papercraft 프로젝트 폴더(템플릿 복사 원본)
    size: reel                     # 1080x1920
    shot_timeline: "scene:timeline={duration},{fps}"
    shot_still: "still:time={still_time}"
    fallback: simple_card          # 스킬/프로젝트가 없을 때 대신 그릴 렌더러
    extra_args: []
    motion:                        # 카메라 패닝·종이 레이어 흔들림(그대로 shorts_scene.json 으로 전달)
      camera: {pan: auto, orbit_deg: 6, push_in: 0.08}   # pan auto = 장면마다 right/left/up/down
      layers: {wobble: 0.35, sway: 0.15, parallax: 1.0}
      particles: true
```

동작 순서:

1. 장면마다 작업 폴더로 프로젝트를 복사하고 `shorts_scene.json` 을 씁니다(프롬프트·팔레트·길이·
   `motion`·`layout`(자막 위치/블러) 포함).
2. `python <capture.py> <project> still:time=… scene:timeline=<길이>,<fps> --size reel` 실행.
3. `frames/still.png`(또는 `scene.mp4`)를 수거해 `SceneRender` 로 돌려줍니다.
4. 스킬·프로젝트·capture 실패 시 `fallback` 렌더러로 넘어가고, 경고를 결과에 남깁니다
   (`SceneRender.requested_renderer`/`fallback_reason`). `fallback: none` 이면 조용히 넘어가지 않고 실패합니다.
5. 설치·프로젝트·폴백 상태는 `PapercraftAdapter(...).contract()` 로 한 번에 확인할 수 있습니다.

**장면 계약(`shorts_scene.json`)** — papercraft 쪽 `scene.js` 가 읽는 값입니다.

| 키 | 예 | 설명 |
|---|---|---|
| `schema` | `shorts-pipeline/scene@1` | 계약 버전 |
| `scene_id`, `index`, `total` | `scene_01`, 0, 3 | 장면 위치 |
| `lang` | `ko` | 이번 렌더 언어 |
| `heading`, `narration`, `subtitle_text` | 문자열 | 화면/나레이션 텍스트 |
| `prompt` | 종이 디오라마 지시문 | 세계·소품·조명 방향 |
| `mood` | `night` | 조명 프리셋 힌트(`assets/lights.json`) |
| `duration_s`, `fps`, `width`, `height` | 13.36, 30, 1080, 1920 | 길이/포맷 |
| `palette` | `{page, ink, accent, ...}` | 프로필 팔레트 그대로 |
| `asset` | `null` | 장면 이미지 경로(선택) |

> 이 저장소는 papercraft 코드를 포함·재배포하지 않고, 설치된 사본을 **실행만** 합니다.
> papercraft 는 MIT License 입니다. 자세한 출처는 [9. 출처](#9-출처와-라이선스).

### 5-3. 유료 이미지 엔진으로 교체

`src/providers/renderer/base.py` 의 `render_still(req) -> Path` 하나만 구현하면 됩니다.
예: 이미지 API 로 장면 일러스트를 뽑아 `req.out_path(".png")` 에 저장 → 기본 `render_clip` 이 켄번즈로 영상화.
레지스트리(`src/providers/renderer/__init__.py`)에 한 줄 추가하면 CLI `--renderer` 로 고를 수 있습니다.

---

## 6. TTS: 무료 → 유료 교체

기본은 **`edge-tts`** (Microsoft Edge 읽기 음성, API 키 없음, `ko-KR`/`en-US`/`ja-JP`/`zh-CN` 등 다국어).
장점은 무료·다국어·단어 타임스탬프이고, 단점은 비공식 경로라 호출 제한/차단 가능성이 있다는 점입니다.
**상업 배포·대량 생성**에는 키 기반 정식 엔진으로 바꾸는 것을 권합니다.

```python
# src/providers/tts/my_paid_tts.py
from .base import TTSProvider
from ...models import NarrationTrack, WordTiming

class MyPaidTTS(TTSProvider):
    name = "my_paid"
    audio_suffix = ".mp3"

    def available(self):
        return bool(os.environ.get("MY_TTS_KEY")), "MY_TTS_KEY 필요"

    def synthesize(self, text, lang, out_path, *, voice=None, rate=None, pitch=None, volume=None):
        audio_bytes, word_times = my_client.speak(text, voice=self.default_voice(lang))
        path = self._prepare_path(out_path)
        path.write_bytes(audio_bytes)
        return NarrationTrack(lang=lang, duration_s=word_times[-1].end_s, audio_path=path,
                              voice=voice or self.default_voice(lang), provider=self.name,
                              words=[WordTiming(w, s, e) for w, s, e in word_times])
```

레지스트리(`src/providers/tts/__init__.py`)의 `PROVIDERS` 에 `"my_paid": MyPaidTTS` 한 줄을 추가하고,
프로필에서 `tts.provider: my_paid` 로 바꾸면 끝입니다. 파이프라인·자막·합성 코드는 그대로입니다.

| 엔진 | 특징 | 주의 |
|---|---|---|
| edge-tts (기본) | 무료, 다국어, 단어 타임스탬프 | 비공식, 레이트리밋 |
| Azure Speech | 정식 키, SSML, 한국어 뉴럴 음성 다수 | 유료(백만 자 단위) |
| Google Cloud TTS | WaveNet/Neural2, SSML | 유료, 타임스탬프 옵션 확인 |
| ElevenLabs | 감정·톤 표현 | 유료, 언어별 음성 품질 편차 |

무료 프리뷰·CI 는 `--tts silent` 로 네트워크 없이 돌립니다(무음 + 글자 수 추정 타임라인).

---

## 7. 오디오: 나레이션 + BGM ducking

```
장면별 나레이션 ─(head padding + apad, 장면 길이에 정확히 맞춤)─ concat ─ narration.wav
BGM ─(loop/trim, bgm_gain_db)─ sidechaincompress(key=나레이션) ─┐
나레이션 ─────────────────────────────────────────────────────┴─ amix → limiter → mix.wav
```

- 장면 길이 = `head_padding_s + 나레이션 + tail_padding_s` (최소 `duration_hint_s`).
- `ducking.threshold` 를 낮출수록 말이 들어올 때 BGM 이 더 세게 물러납니다(기본 0.04~0.05, ratio 8~10).
- `audio.target_lufs` 를 지정하면 `loudnorm` 한 번 적용(플랫폼별 음량 기준 맞출 때).
- BGM 파일은 `--bgm track.mp3` 또는 대본의 `bgm` 필드로 지정합니다.

---

## 8. 검증과 테스트

```bash
pip install -r requirements-dev.txt
python -m pytest -q                       # 또는 python -m unittest discover -s tests -v
python -m pytest tests/test_architecture_boundaries.py -q   # 구조 경계만 확인
```

스모크 테스트가 확인하는 것:

- 모든 모듈 임포트, CLI 파서, provider/renderer 레지스트리
- `StoryScript` 로드·검증(중복 id, 빈 narration, 언어 누락 경고)
- 프로필 `extends` 병합, 팔레트 역할, 자막/믹싱 값
- 자막 큐 분할(단어 타임스탬프 있음/없음), `.ass` 헤더·타임코드·스타일
- `simple_card` 스틸 생성(Pillow 없으면 skip), papercraft 장면 계약 JSON(움직임·배치 포함)
- 자막 좌표 변환(`subtitle_y` → `\pos`/`MarginV`)과 블러 필터 문자열, 배치 우선순위(프로필<저장값<override)
- `clip_kenburns` 실제 모션 mp4(해상도·길이·첫/끝 프레임 차이), 원어 자막 블러가 실제 영상 띠 대비를 줄이는지
- API 렌더 요청의 배치 저장(`meta.control_room.render`)·잘못된 값 400, MCP `shorts_hook_chips`/`shorts_tts_sync`
- ffmpeg 가 있으면 **실제 mp4 합성까지**(무음 TTS, 360x640·12fps 로 축소해 몇 초 안에)
- 구조 경계: 데이터 계약은 `src/models.py` 한곳인지, 파이프라인이 구체 엔진을 직접 import 하지 않는지,
  서버가 import 시점에 파이프라인을 끌어오지 않는지, 서버와 계약의 규칙(언어 정규화·slug·씬 예약 키·편 상태·소재 키·렌더 배치)이 어긋나지 않는지
- 편 상태/목록 필터, 사용 소재 중복 필터, 문장 캐시 TTS(부분 재생성·타임코드, 오프라인), 후킹 칩 규칙/주입

렌더 결과를 눈으로 확인할 때:

```bash
FF=$(python -c "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())" 2>/dev/null || echo ffmpeg)
$FF -ss 5 -i output/output_ko.mp4 -frames:v 1 /tmp/frame.png
```

---

### 8-1. Docker 와 CI

서버 + 렌더 파이프라인을 한 이미지로 띄울 수 있습니다(ffmpeg·한글 폰트 포함, 비루트 실행).

```bash
docker build -t shorts-pipeline .
docker run --rm -p 8000:8000 \
  -v "$PWD/data/projects:/data/projects" \
  -v "$PWD/data/output:/app/output" \
  -e SHORTS_CORS_ALLOW_ORIGINS=http://localhost:5173 \
  shorts-pipeline
# 상태 확인
curl -s http://127.0.0.1:8000/api/health
```

- 환경변수는 `.env.example` 을 복사해 `.env` 로 두고 필요할 때만 바꿉니다(`.env` 는 커밋하지 않음).
- 이미지에 Node/Playwright 가 없어 `papercraft` 렌더러는 `fallback(simple_card)` 로 동작합니다.
  papercraft 로 렌더하려면 호스트에서 `python -m src.cli build ...` 를 쓰거나, Node·Chromium 을 넣은
  이미지를 직접 만드세요.
- GitHub Actions(`.github/workflows/test.yml`)가 `main` push·PR 마다 Python 3.10/3.12 에서
  전체 `pytest` + 구조 경계 + CLI 드라이런을 돌립니다. 상태는 저장소 **Actions** 탭에서 봅니다.

## 9. 문제 해결

| 증상 | 원인 / 해결 |
|---|---|
| `ffmpeg 를 찾을 수 없습니다` | 시스템 설치 또는 `pip install imageio-ffmpeg` (자동 탐색) |
| `ffmpeg -filters \| grep ass` 결과 없음 | libass 없는 빌드 → libass 포함 ffmpeg 설치 |
| 한글이 네모(두부)로 보임 | CJK 폰트 필요. `Noto Sans KR`/`Noto Serif KR`/`NanumGothic` 설치, 없으면 `SHORTS_FONT_DIR=/path/to/fonts` |
| 자막 폰트가 다르게 나옴 | `subtitles.font_file` 에 TTF 경로를 주면 `fontsdir` 로 함께 넘깁니다 |
| `edge-tts 가 설치되어 있지 않습니다` | `pip install edge-tts` 또는 `--tts silent` 로 프리뷰 |
| `papercraft capture.py 를 찾지 못했습니다` | `PAPERCRAFT_HOME` 지정, 또는 `fallback: simple_card` 유지 |
| 합성이 `-9`(killed)로 죽음 | 1080x1920·`preset slow` 는 메모리를 많이 씁니다. `preset: medium/veryfast`, `crf` 조정 |
| 자막이 플랫폼 UI에 가림 | `subtitles.margin_v` 를 키우기(세로 영상 하단 250~300) |

---

## 10. 로드맵 (이 뼈대 위에 얹을 것)

- [ ] BGM 자동 선택(무드별 로컬 라이브러리, 라이선스 메타데이터 포함)
- [ ] 장면 전환(크로스페이드/종이 넘김)과 씬별 카메라 무브 프리셋
- [ ] 자동 아트 생성(이미지 API → `asset` 으로 주입, 실패 시 `simple_card` 폴백)
- [ ] 스토리 생성(신화 DB → `StoryScript` JSON) + 팩트 체크 메모
- [ ] 출력 검수(프레임 추출 → 안전 영역/자막 겹침 자동 점검)
- [ ] 업로드 자동화(플랫폼별 메타데이터·썸네일·예약)

---

## 11. 출처와 라이선스

- **xikhar/papercraft** — 2.5D 종이 디오라마 제작 스킬, MIT License.
  이 저장소는 papercraft 의 코드·에셋을 포함하지 않고, 사용자가 설치한 사본의 `scripts/capture.py` 를
  호출하는 어댑터(`src/providers/renderer/papercraft_adapter.py`)만 제공합니다.
  팔레트 규칙(`references/palettes.md`)과 `capture.py` 옵션 체계를 참고했습니다.
  <https://github.com/xikhar/papercraft>
- **edge-tts** — Microsoft Edge 읽기 음성 비공식 파이썬 래퍼(무료). 상업적 사용 전 약관 확인 필요.
- **ASS(Advanced SubStation Alpha)** — 자막 포맷. 렌더링은 ffmpeg 의 libass.
- 이 저장소의 코드 라이선스는 **MIT License** 입니다 (2026, `stew0927-kr`). 전문은 [`LICENSE`](LICENSE).
