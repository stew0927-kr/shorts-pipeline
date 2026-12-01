# GCP $300 환영 크레딧 사용 가이드

이 문서는 **Google Cloud Free Trial 의 $300 환영 크레딧을 이 저장소(`shorts-pipeline`)의 개발·렌더·운영에
어떻게 쓰고, 어디에는 쓸 수 없는지**를 한 장에 정리한 것입니다.
크레딧의 성격(무엇을 사고 무엇을 못 사는지)이 먼저이고, 그다음이 이 레포에서의 실제 배치·비용·이주 순서입니다.

| 항목 | 값 |
|---|---|
| 크레딧 | **$300** (가입 환영 크레딧, Free Trial) |
| 사용 기간 | **2026-11-30 ~ 2027-02-28 (90일)** |
| 결제 계정 | Free Trial 청구 계정(카드 등록됨, 기간 중 자동 과금 없음) |
| 리전 | 서울 `asia-northeast3` (국내 지연·전송 비용 모두 유리) |
| 월 평균 예산 | **약 $100** ($300 ÷ 3개월) |

- 마지막 갱신: 2026-12-01
- 근거 문서: [Google Cloud Free Trial / 무료 기능](https://docs.cloud.google.com/free/docs/free-cloud-features) (2026-11-13 갱신본), [Free Trial 약관](https://cloud.google.com/terms/free-trial)
- 단가는 **서울 리전 온디맨드 기준 대략값**입니다. 정확한 금액은 Cloud Billing → 리포트/가격 계산기로 확인하세요.
  (달러 표기는 부가세·환율·할인 전 기준)

---

## 1. 한 줄 결론

> **이 크레딧으로 살 수 있는 것은 "AI API 호출"이 아니라 "24시간 도는 CPU 서버 + 저장소"입니다.**

이 파이프라인은 이미 **API 과금 없이** 한 편을 끝까지 뽑도록 만들어져 있습니다.

```
대본: rule_planner(무료·오프라인) 또는 openai_compatible_planner(외부 키)
나레이션: edge-tts(무료, API 키 없음)
비주얼: simple_card / clip_kenburns(키 없음) / papercraft(로컬 Playwright)
합성: 로컬 FFmpeg → 1080x1920 30fps mp4
```

그래서 클라우드에서 새로 드는 돈은 딱 세 가지입니다.

| 지출 항목 | 성격 | $300과의 궁합 |
|---|---|---|
| ① 서버 임대(Compute Engine) | 24시간 고정비 | **가장 큰 소비. 크레딧의 주 용도** |
| ② 렌더 CPU(FFmpeg·Playwright) | 위 서버에 포함 | 추가 과금 없음(1편당 몇 센트) |
| ③ 저장·백업(Cloud Storage) | 사용량 과금 | 아주 저렴(50GB ≈ 월 $1대) |

**크레딧으로 Gemini 계열 AI를 돌리는 길은 2026-11-16 이후 가입 계정에서는 닫혀 있습니다**(2절).
대본 두뇌는 지금처럼 `openai_compatible_planner`(별도 API 키) 또는 `rule_planner`(무료)를 유지합니다.

---

## 2. 크레딧으로 **결제되지 않는** 것 (먼저 확인)

2026-11-16 **이후** Free Trial 가입 또는 유료 전환 계정에는 아래 제한이 적용됩니다(공식 문서 기준).
이 저장소 기준으로 "지금 설계를 바꾸지 않아도 되는 이유"가 오른쪽 칸입니다.

| 못 쓰는 곳 | 조건 | 이 레포에서의 의미 / 대응 |
|---|---|---|
| **AI Studio 의 Gemini API** | 크레딧으로 결제 불가 | 대본·후킹 생성은 `openai_compatible_planner`(OpenAI/Gemini/Ollama 호환 키) 또는 `rule_planner` 유지. Gemini 를 꼭 쓰려면 **Prepay 결제**(최소 $5 ≈ ₩8,000)와 별도 크레딧으로 |
| **Gemini platform (구 Vertex AI)** | 2026-11-16 이후 가입·유료 전환 계정은 크레딧 결제 불가 | "Vertex AI 로 Gemini 호출해서 대본 뽑기"는 이 크레딧으로 불가. 플래너 어댑터는 그대로 두고 **키만 외부 것**을 씀 |
| **파트너 모델(관리형 API)** | 예: Vertex AI 위의 Claude 등 | 해당 없음(이 레포는 파트너 모델을 쓰지 않음) |
| **VM 에 GPU 붙이기** | Free Trial 청구 계정에서는 GPU 부착 불가(유료 전환 후 가능) | 영상 AI(이미지→영상) 가속은 **계속 외부 API 키 방식**. 로컬/오라클 CPU 렌더 유지 |
| 그 밖에 Free Trial 중 불가 | Marketplace 사용, 할당량(quota) 증설 요청, Windows Server 이미지 VM, 암호화폐 채굴 | 서버는 **Ubuntu LTS**, 기본 할당량 안에서(`e2` 2~4 vCPU) 운영. GPU 할당량 요청은 유료 전환 전엔 안 됨 |

추가로 알아 둘 두 가지(공식 문서):

- **$300 을 다 쓰면 90일이 남아도 체험판이 끝나고, 그 계정의 프로젝트·리소스가 정지**됩니다.
  → 24시간 서버를 굴릴 때는 **월 $100 선**을 넘기지 않게 감시해야 합니다(6절 예산 알림).
- **유료 계정으로 전환해도 남은 크레딧은 가입일 기준 90일 안에만** 쓸 수 있습니다. 기간이 늘어나지 않습니다.
  반대로 전환하면 GPU·Marketplace·할당량 제한이 풀립니다(이번 3개월에는 필요 없음).

---

## 3. 크레딧으로 **쓸 수 있는** 곳 (서울 리전 기준 추천 순서)

### 3-1. Compute Engine VM — 24시간 개발·렌더 서버 (1순위)

오라클 무료 `A1 (ARM64 2 OCPU·12GB)`이 아직 안 잡혔을 때의 **임시 본진**입니다.
이 저장소는 서버 한 대에서 전부 돌아갑니다.

| 사양 | 월 예상 | 90일 예상 | 이 레포에서의 역할 |
|---|---|---|---|
| `e2-standard-2` (2 vCPU·**8GB**) | 약 **$67** | 약 $200 | API 서버(`uvicorn src.server.app:app`) + `ui/` 정적 서빙 + FFmpeg 합성 + Playwright(papercraft) + MCP 브릿지 |
| `e2-medium` (2 vCPU 공유·4GB) | 약 **$35** | 약 $105 | 가벼운 개발만. **1080x1920 `preset: medium` 은 메모리 부족 위험**(README 의 `-9 (killed)` 항목) |
| 부팅 디스크 `pd-balanced` 20~50GB | 약 $2~6 | — | 저장소 + `.papercraft_work/` + `output/` + `build/` |

**8GB(`e2-standard-2`)를 권장**합니다. 9:16 1080x1920 인코딩은 CPU·메모리를 꽤 먹고,
`profiles/myth_papercraft.yaml` 의 `preset: medium` · `crf: 19` 를 그대로 쓰려면 2 vCPU·8GB가 안전합니다.
`e2-medium` 로 시작했다면 프로필에서 `preset: veryfast` 로 낮추고 스왑 2GB를 잡으세요.

한 대에서 도는 것(설치 순서):

```bash
# VM 안(Ubuntu 24.04, 루트에서)
sudo apt update && sudo apt install -y git ffmpeg python3-venv fonts-noto-cjk
git clone https://github.com/stew0927-kr/shorts-pipeline.git ~/shorts-pipeline
cd ~/shorts-pipeline
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-server.txt

# ① API 서버 (PC 에서는 SSH 터널로 접속 — 포트를 열지 않는다)
uvicorn src.server.app:app --host 127.0.0.1 --port 8000 &   # 헬스: curl 127.0.0.1:8000/api/health, 문서 /docs

# ② 스튜디오 UI — FastAPI 가 아니라 ui/ 정적 파일을 따로 띄운다 (studio.js 가 API 를 직접 호출)
python3 -m http.server 8080 --directory ui &
#   PC: gcloud compute ssh shorts-dev --zone=asia-northeast3-a -- -L 8000:localhost:8000 -L 8080:localhost:8080
#   브라우저: http://127.0.0.1:8080  →  화면의 "API 서버 주소"에 http://127.0.0.1:8000 입력
#   (주소를 비우면 ui/studio.js 가 데모 데이터로만 돈다 — 렌더는 안 됨)

# ③ 한 편 실제 렌더
python -m src.cli build --script examples/myth_zeus_sample.json --profile myth_papercraft --lang ko --lang en

# ④ 관제실(Hermes)에서 쓰는 MCP 브릿지 — 로컬이면 서버 없이, 원격이면 API 주소만
SHORTS_API_BASE_URL=http://127.0.0.1:8000 python -m src.mcp_bridge --list
```

주의할 점:

- **GPU 없는 인스턴스**입니다(`e2` 계열). 이미지→영상 생성은 계속 외부 API 키로 처리하고,
  `clip_kenburns`·`simple_card`·`papercraft` 세 렌더러만 이 서버에서 돌립니다.
- **VM 만 지우고 고정 IP 를 남기면 미사용 IP 요금**이 붙습니다. 인스턴스 삭제 시 IP·디스크도 함께 정리하세요.
- SSH 키는 `gcloud compute ssh` 가 관리합니다. 8000 포트는 방화벽으로 열지 말고 터널만 쓰세요
  (`SHORTS_CORS_ALLOW_ORIGINS` 기본값 `*` 는 **로컬 전용 전제**입니다).
- 밤에 안 쓰면 `gcloud compute instances stop` 으로 꺼 두면 vCPU·메모리 요금이 멈춥니다(디스크 요금만 남음).
  하루 8시간만 켜면 `e2-standard-2` 월 약 $22 수준까지 내려갑니다 — **3개월을 버티는 가장 쉬운 방법**.

### 3-2. Cloud Run Job — 단발성 렌더 워커 (2순위, 오라클 이주 후)

오라클 `A1` 로 본진을 옮긴 뒤, **무거운 `FFmpeg + Playwright` `.mp4` 합성만** 호출할 때만 켜는 구조입니다.
컨테이너가 뜰 때만 초 단위로 과금되고, 유휴 비용이 없습니다.

| 항목 | 값 |
|---|---|
| 예상 비용 | 렌더 10~30편/월 기준 **월 $0~$3** (CPU·메모리 초 과금, 무료 한도 있음) |
| 실행 상한 | 작업당 최대 24시간(넉넉함). 40초 쇼츠는 수 분 |
| 필요한 것 | 이미지에 `ffmpeg`·`chromium`(Playwright)·한글 폰트를 굽고, 소재·산출물은 GCS 로 주고받기 |

이 저장소에서의 연결점은 **`src/server/jobs.py` 의 `RenderRunner` 한 곳**입니다(7절).
잡 큐는 이미 "백그라운드 렌더 + 상태 조회"로 분리돼 있어서, 로컬 스레드 대신 Cloud Run Job 을
띄우고 상태를 폴링하도록 바꾸면 API·UI·MCP 계약은 그대로입니다.

주의: Playwright/Chromium 은 `/dev/shm` 이 작으면 죽습니다. Cloud Run 에서는
`--set-env-vars=PLAYWRIGHT_BROWSERS_PATH=/ms-playwright` 와 `--memory=4Gi` 이상,
실행 옵션 `--args=--disable-dev-shm-usage` 를 함께 쓰세요.

### 3-3. Cloud Storage (GCS) — 산출물·캐시·백업

| 항목 | 값 |
|---|---|
| 단가 | Standard **$0.023/GB·월** (서울) |
| 50GB | 약 **$1.15/월** (90일 약 $3.5) |
| 추천 버킷 구조 | `outputs/{slug}/{lang}.mp4` · `tts-cache/` · `assets/` · `backups/` |

`output/`·`build/` 는 `.gitignore` 대상이라 영상 산출물이 GitHub 에 쌓이지 않습니다.
그래서 **완성본·문장 TTS 캐시·에셋 원본**은 GCS 에 두는 편이 안전합니다. 특히:

- `SHORTS_TTS_CACHE_DIR` (문장별 `sha256` 오디오 캐시) — 서버를 옮겨도 캐시를 그대로 쓰면 재합성 비용·시간이 0.
- 완성 `.mp4` — 업로드 전 원본 보관(플랫폼 재업로드·썸네일 재작업 대비).

수명 주기 규칙(lifecycle)으로 **90일 지난 `.mp4` 는 Nearline/Coldline 으로 내리면** 보관비가 1/3~1/5로 줄어듭니다.
주의: 인터넷으로 내려받는 **송출(egress) 요금**은 별도입니다(같은 리전 VM↔GCS 는 무료).

### 3-4. Cloud TTS / STT — 무료 티어 안에서만 보조로

| 항목 | 내용 |
|---|---|
| 무료 한도 | 음성 종류별 **월 100만~400만 글자**(Standard 400만, Neural 계열 100만 수준) |
| 이 레포에서 쓸 자리 | ① 다국어 나레이션 대안 엔진(`src/providers/tts/` 에 어댑터 하나 추가) ② 나레이션에서 자막 타임코드·단어 타이밍 보조 추출 |
| 기본값 | **`edge-tts` 유지**. 40초 쇼츠 한 편은 300~600자라 무료 한도로도 충분하지만, 굳이 바꿀 이유가 없으면 바꾸지 않음 |

새 TTS 엔진은 `TTSProvider` 상속 + `PROVIDERS` 한 줄 등록이면 끝입니다(`docs/ARCHITECTURE.md` 5절).
크레딧은 이 경우 "무료 한도 초과분"만 결제합니다.

---

## 4. **비추천**과 대체안

| 비추천 | 이유 | 대체 |
|---|---|---|
| **Cloud SQL** | 최소 사양도 **월 $12~$35 고정** — 90일에 $36~$105. 24시간 서버 하나 값의 절반을 DB 가 먹음 | **Supabase 무료 티어**(500MB DB · 1GB 파일 · 영구 무료) 또는 지금처럼 **SQLite/JSON 파일**. 이 레포는 이미 `src/server/store.py` 가 `projects/{id}/story.json` 파일 저장(원자적 쓰기)이라 DB 가 필요 없음 |
| GKE(쿠버네티스) | 클러스터 관리비가 시간당 과금(월 $70대) + 노드 비용 | VM 한 대 + `systemd`/`docker compose` 로 충분. 렌더는 Cloud Run Job |
| Cloud NAT / 고정 IP 남기기 | 유휴 상태에서도 시간당 과금 | 외부 IP 는 임시(ephemeral) + SSH 터널. NAT 없이 아웃바운드만 쓰면 불필요 |
| Filestore(관리형 NFS) | 최소 용량부터 월 $100대 | GCS + 로컬 디스크 |
| 3개월짜리 크레딧으로 **GPU 학습/추론** | Free Trial 은 GPU 부착 자체가 불가 | 필요하면 유료 전환 후 별도 예산, 또는 외부 영상 AI API |

---

## 5. 시나리오별 예상 소진 (90일)

| 시나리오 | 구성 | 월 | 90일 | 남는 크레딧 | 비고 |
|---|---|---|---|---|---|
| **A. VM 24시간** | `e2-standard-2` + 디스크 30GB | 약 $70 | 약 $210 | **약 $90** | 가장 단순. 남은 $90 은 GCS·실험용 |
| **B. VM 절전 운영** | `e2-standard-2` 하루 8시간 + 디스크 30GB + GCS 50GB | 약 $26 | 약 $78 | 약 $222 | 밤에 `stop`. 개발 리듬(밤샘)에 맞춰 켜고 끄기 |
| **C. 오라클 이주 후** | Cloud Run Job 월 30회 + GCS 20GB | 약 $2 | 약 $6 | 약 $294 | 크레딧을 거의 안 씀. 만료 리스크 0 |
| **D. 소액 부속** | Artifact Registry 이미지 + 디스크 스냅샷 + Cloud Build | 월 $1~3 | $3~9 | — | A~C 어디에나 붙는 비용 |

크레딧은 **"한도를 정해 놓고 쓰는 지갑"**이지 무제한이 아닙니다. A 로 3개월을 채우면 거의 정확히 $300 이 되고,
그 전에 $300 을 다 쓰면 체험판이 끝나 **서버가 멈춥니다**. 그래서 6절의 예산 알림이 필수입니다.

참고로 이 파이프라인의 **1편당 클라우드 원가**는 사실상 CPU 시간뿐입니다 —
`e2-standard-2` 기준 분당 약 $0.0015, 40초 쇼츠 1편 합성(수 분)이 **몇 센트 수준**입니다.
크레딧의 값은 "편당 API"가 아니라 "항상 켜져 있는 서버"에 있습니다.

---

## 6. 만료(2027-02-28) 대비 · 오라클 이주 체크리스트

### 6-1. 예산 알림 (가장 먼저)

```bash
# 청구 계정 ID 확인
gcloud billing accounts list

# 월 $100 기준 50% / 90% / 100% 알림 (알림은 "알려만" 주고 결제를 멈추지 않음)
gcloud billing budgets create \
  --billing-account=XXXXXX-XXXXXX-XXXXXX \
  --display-name="shorts-pipeline trial ($300)" \
  --budget-amount=100USD \
  --threshold-rule=percent=0.5 \
  --threshold-rule=percent=0.9 \
  --threshold-rule=percent=1.0 \
  --filter-projects=PROJECT_ID
```

- 알림은 이메일로 오고, **자동 정지는 없습니다.** 한도 도달 시 직접 `stop` 하세요.
- 크레딧 잔액·남은 일수는 콘솔 **결제 → 개요**에서 확인합니다.
- 프로젝트는 `shorts-pipeline` 전용으로 하나 따로 만들면(AI Studio 의 `Default Gemini Project` 와 분리)
  리소스 정리·과금 추적이 쉽습니다.

### 6-2. 종료 시 무엇이 사라지나

| 시점 | 무슨 일이 일어나나 |
|---|---|
| 90일 경과 또는 $300 소진 | **체험판 청구 계정이 닫히고, 그 계정의 프로젝트·리소스가 정지** |
| 유료 전환 | 남은 크레딧은 가입일 기준 90일 안에만 사용. 리소스는 계속 실행(과금 시작) |
| 정지 후 | VM·디스크는 바로 지워지지 않지만 **접근이 막힘** → 산출물·캐시는 미리 밖으로 빼 두기 |

→ **2027-02-15 전후로 GCS 산출물·TTS 캐시·`projects/` 를 로컬 PC나 오라클로 내려받는 날**을
캘린더에 잡아 두는 것을 권합니다.

### 6-3. 이주를 "복사만 하면 되는" 상태로 만드는 준비물

| 준비물 | 지금 해 둘 일 | 이유 |
|---|---|---|
| **Dockerfile** | 저장소에 커밋(`python:3.11-slim` + `ffmpeg` + `fonts-noto-cjk` + Playwright Chromium) | GCP VM·Cloud Run·오라클 어디서나 같은 명령으로 뜸 |
| **환경변수 목록** | 아래 표를 `.env.example` 로 커밋 | 서버마다 손으로 맞추다 빠뜨리는 사고 방지 |
| **볼륨 경로** | `profiles/`·`presets/`·`projects/`·`build/`·`output/`·`PAPERCRAFT_HOME` | 코드는 그대로, 데이터만 옮기면 됨 |
| **폰트** | `fonts-noto-cjk` (+ 프로필의 `Noto Serif KR`) | 없으면 자막이 대체 폰트로 나가 톤이 깨짐 |
| **papercraft 사본** | `PAPERCRAFT_HOME=~/.agents/skills/papercraft` | 스킬 경로가 없으면 `simple_card` 로 폴백 |
| **캐시 백업** | GCS `tts-cache/` 정기 동기화 | 이주 후 재합성 0회 |

환경변수는 전부 선택이지만, 서버를 옮길 때 실제로 손대는 것은 이 목록입니다
(`docs/ARCHITECTURE.md` 6절과 같은 표).

| 변수 | 용도 | 기본값 |
|---|---|---|
| `SHORTS_PROFILE_DIR` | 프로필 폴더 | `<repo>/profiles` |
| `SHORTS_PALETTES` | 팔레트 YAML | `<repo>/presets/myth_palettes.yaml` |
| `SHORTS_FFMPEG` / `FFMPEG_BIN`, `SHORTS_FFPROBE` | ffmpeg 경로 | PATH → imageio-ffmpeg 번들 |
| `SHORTS_FONT_DIR` | 폰트 폴더 | 시스템 폰트 |
| `PAPERCRAFT_HOME` | papercraft 스킬 사본 | 프로필 `renderer.options.papercraft_home` |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `SHORTS_PLANNER_MODEL` | LLM 플래너 | 없음 / `https://api.openai.com/v1` / `gpt-4o-mini` |
| `SHORTS_PROJECTS_DIR` | 프로젝트 저장소 | `<repo>/projects` |
| `SHORTS_TTS_CACHE_DIR` | 문장 TTS 캐시 | `projects/{id}/tts_cache` |
| `SHORTS_RENDER_MODE` | 렌더 경로(`pipeline`/`mock`) | `auto` |
| `SHORTS_API_BASE_URL` | MCP 가 볼 API 주소 | 없으면 로컬 저장소 직접 |
| `SHORTS_CORS_ALLOW_ORIGINS` | CORS 허용 | `*` (로컬 전용. 원격 공개 시 좁히기) |

### 6-4. 오라클 `A1`(ARM64)로 옮길 때 확인할 것

| 항목 | 상태 | 확인 방법 |
|---|---|---|
| Python 3.11+ | 문제 없음 | `python3 -V` |
| `ffmpeg` | Debian/Ubuntu arm64 패키지 있음 | `ffmpeg -version` |
| `edge-tts` · `Pillow` · `PyYAML` | 순수 파이썬/wheel 있음 | `pip install -r requirements.txt` |
| `imageio-ffmpeg` | **aarch64 wheel 여부 확인 필요**(없으면 시스템 ffmpeg 사용) | `pip install imageio-ffmpeg` 후 `python -c "import imageio_ffmpeg as m; print(m.get_ffmpeg_exe())"` |
| Playwright Chromium | **arm64 빌드 확인 필요** (`playwright install chromium`) | 종이인형 캡처(`papercraft`) 한 장면 실렌더로 검증 |
| 한글 폰트 | `fonts-noto-cjk` arm64 동일 | 자막 렌더 결과 눈으로 확인 |
| 멀티아키 이미지 | GCP(amd64)·오라클(arm64) 둘 다 필요하면 | `docker buildx build --platform linux/amd64,linux/arm64 -t … --push` |

**이주 판단 기준**: 오라클 `A1` 이 잡히면 본진을 옮기고, GCP 는 ① 등록된 이미지로 Cloud Run Job 렌더
② GCS 백업 ③ 만료 전까지 테스트 서버로만 씁니다(시나리오 C, 90일 약 $6).

---

## 7. 이 저장소에서 GCP 로 "나가는 지점" (제안 — 아직 코드에 없음)

지금 코드는 로컬·단일 서버 전제로 완성돼 있고, 아래는 **바꿀 때 손대는 파일이 어디인지**만 정리한 것입니다.
파이프라인 코어(`src/pipeline.py`)와 데이터 계약(`src/models.py`)은 **그대로** 둡니다.

| 하고 싶은 것 | 손댈 곳 | 방법 |
|---|---|---|
| 무거운 렌더만 Cloud Run Job 으로 | `src/server/jobs.py` 의 `RenderRunner` | 로컬 스레드 대신 Job 실행 + 상태 폴링. 잡 상태·응답 계약(`job_id`, `poll_url`)은 유지 |
| MCP(관제실)에서 원격 서버 보기 | `src/mcp_bridge/tools.py` | `SHORTS_API_BASE_URL=https://<VM>:8000` 만 지정(Http 백엔드). 도구 6종 명세는 그대로 |
| TTS 캐시를 GCS 에 | `src/providers/tts/cached_sentence_tts.py` + `SHORTS_TTS_CACHE_DIR` | GCS 는 파일시스템이 아니므로 `gcsfuse` 마운트 또는 "로컬 캐시 + 시작/종료 시 동기화" |
| 완성본 자동 백업 | 새 스크립트(`scripts/` 예: `sync_outputs.sh`) | `gcloud storage rsync output/ gs://<bucket>/outputs/ --recursive` |
| 스튜디오 UI 원격 접속 | `src/server/app.py` · `ui/studio.js` | `ui/` 는 정적 파일이라 API 서버가 서빙하지 않음 → `http.server` 로 띄우고 SSH 터널 2개(8000·8080) + `SHORTS_CORS_ALLOW_ORIGINS` 를 실제 오리진으로 제한 |

---

## 8. 복붙 명령 모음 (서울 리전)

```bash
# 0) 전제: gcloud auth login, 프로젝트 선택
gcloud config set project PROJECT_ID
gcloud config set compute/region asia-northeast3
gcloud config set compute/zone asia-northeast3-a

# 1) 개발·렌더 VM (8GB 권장)
gcloud compute instances create shorts-dev \
  --machine-type=e2-standard-2 \
  --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud \
  --boot-disk-size=30GB --boot-disk-type=pd-balanced \
  --tags=shorts-dev

# 2) 로컬에서 SSH 터널로 스튜디오 UI 보기 (8000·8080 포트는 열지 않음)
gcloud compute ssh shorts-dev --zone=asia-northeast3-a \
  -- -L 8000:localhost:8000 -L 8080:localhost:8080

# 3) 안 쓸 때 요금 멈추기 / 다시 켜기 (디스크 요금만 남음)
gcloud compute instances stop shorts-dev --zone=asia-northeast3-a
gcloud compute instances start shorts-dev --zone=asia-northeast3-a

# 4) GCS 버킷 (서울)
gcloud storage buckets create gs://shorts-pipeline-assets \
  --location=asia-northeast3 --default-storage-class=standard
gcloud storage rsync output/ gs://shorts-pipeline-assets/outputs/ --recursive

# 5) Cloud Run Job (오라클 이주 후, 렌더 워커만)
gcloud run jobs deploy shorts-render \
  --image=asia-northeast3-docker.pkg.dev/PROJECT_ID/shorts/render:latest \
  --region=asia-northeast3 --cpu=2 --memory=4Gi --task-timeout=30m --max-retries=1

# 6) 자원 한눈에 (만료 전 정리 목록)
gcloud compute instances list
gcloud compute disks list
gcloud storage ls
```

---

## 9. 하지 말 것 (체크리스트)

- 크레딧으로 **Gemini API / 구 Vertex AI** 를 돌리려는 시도 (결제 안 됨 — `$5` Prepay 또는 외부 키)
- Free Trial 상태에서 **GPU VM** 만들기 (불가)
- **Cloud SQL** 띄우기 (고정비가 크레딧을 갉아먹음 — Supabase/JSON 으로)
- 스튜디오 UI·API 포트를 **인터넷에 공개** (CORS `*` 전제. SSH 터널만)
- 예산 알림 없이 **24시간 VM 방치** ($300 소진 시 체험판 종료 → 서버 정지)
- 만료 전에 **GCS 산출물·TTS 캐시를 밖으로 안 빼 두기**
- 만료 후 정리 목록(VM·디스크·IP·버킷)을 **안 지우고 방치**

---

## 10. 관련 문서

- [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) — 구조 지도(레이어·데이터 계약·확장 포인트)
- [`docs/control-room-integration.md`](control-room-integration.md) — API 서버·MCP 브릿지 연동
- [`README.md`](../README.md) — 설치·프로필·렌더러·TTS 교체
