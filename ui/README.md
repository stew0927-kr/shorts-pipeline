# 쇼츠 스튜디오 · UI

`shorts-pipeline` 의 반자동 제작 흐름을 사람이 직접 만지는 화면입니다. 두 가지가 같이 있습니다.

| 경로 | 무엇 |
|---|---|
| `index.html` (+ `studio.js`, `studio.css`, `art.js`) | **6단계 편 작업 화면** — 실제 FastAPI 서버와 붙는다(Phase 2) |
| `prototype/` | Phase 1 의 씬 카드 프로토타입 — 디자인 출처, API 미연동(데모) |

디자인 토큰(`tokens.css`)과 공통 컴포넌트(`components.css`)는 둘이 함께 씁니다.

## 실행

```bash
# 정적 파일만
cd ui && python3 -m http.server 8099
# 편 작업:     http://localhost:8099/
# 프로토타입:  http://localhost:8099/prototype/

# API 서버(다른 터미널) — 켜 두면 화면이 자동으로 붙는다
uvicorn src.server.app:app --reload --port 8000
```

`index.html` 은 `file://` 로 바로 열어도 깨지지 않습니다(서버가 없으면 데모 데이터).

## 6단계 편 작업 화면

```
┌──────────┬───────────────────────────────────────┬──────────────┐
│ 사이드바  │ 상단 바 (편 제목 · 상태 · 프로필)       │ 9:16 프리뷰  │
│ 190px    │───────────────────────────────────────│ 340px        │
│ 편 작업 홈│ 홈: 막힘 배너 + 상태/프로필 필터 + 카드 │ 자막 위치    │
│ ①~⑥      │ ①~⑥: 단계별 작업 화면                 │ 블러 박스    │
│ 도구      │                                       │ 문장 타임코드│
└──────────┴───────────────────────────────────────┴──────────────┘
```

| 단계 | 하는 일 | 붙는 API |
|---|---|---|
| 홈 | 편 카드, `막힌 편 N — 사람이 풀어야 진행됩니다` 배너, 필터 | `GET /api/projects?status=&profile=` |
| ① 주제·링크 | 주제·링크·제목·언어·프로필로 편 생성 | `POST /api/projects`, `GET /api/profiles` |
| ② 소재 | 소재 후보, 이미 쓴 소재 숨기기, 쓰기 기록 | `POST /assets/filter`, `GET/POST /assets/used` |
| ③ 대본·음성 | 후킹 첫 문장 칩 3개, 1문장=1줄, 문장별 타임코드표, 바뀜 문장만 재생성, JSON 주입 | `POST /hook-chips`, `POST /tts-sync` |
| ④ 자동편집 | 컷 길이, 렌더 모드/스틸만/BGM, 잡 진행률 | `POST /render`, `GET /api/jobs` |
| ⑤ 썸네일·제목 | 제목(ko/en), 상단 제목 줄 수, 썸네일 씬 | `PUT /api/projects/{id}` |
| ⑥ 내보내기 | 언어·BGM·드라이런, 잡 목록, 완료 표시 | `POST /render`, `PUT /episode` |

### 우측 9:16 프리뷰

- 자막 세로 위치: 슬라이더 `0.0~1.0` + 프리뷰 위 핸들 드래그(↑↓ 키도 됨). 시작값은 프로필 `layout.subtitle_y`.
- `product_promo` 프로필이면 원어 자막 블러 박스가 프로필 기본값으로 보인다.
- 문장(타임코드표·목록·줄의 ▶)을 누르면 `max(0, start_s − 0.5)`초부터 프리롤 재생.

### 주소로 바로 열기

| 파라미터 | 예 | 설명 |
|---|---|---|
| `project` | `?project=myth-zeus-birth-of-athena` | 그 편을 열고 |
| `step` | `&step=3` | 그 단계로 들어간다 |
| `theme` | `&theme=light` | `dark` / `midnight` / `light` |
| `demo` | `?demo=1` | 서버 탐색을 건너뛰고 데모 데이터로 |
| `api` | `?api=http://127.0.0.1:8000` | 다른 주소의 서버에 붙인다(저장됨) |

테마는 사이드바 아래에서 바꾸고 `localStorage` 에 기억합니다. 서버가 없으면 화면 위에 `데모 모드` 로 밝히고,
저장은 메모리에만 남습니다.

## 파일

- `tokens.css` — 색·글꼴·간격·라운드·그림자·모션 + 테마 3종
- `components.css` — 버튼·칩·세그먼트·스위치·필드·스테이지(프로토타입과 공유)
- `studio.css` — 3단 그리드, 위자드, 편 카드, 타임코드표, 프리뷰 레일, 반응형
- `studio.js` — 화면 상태·API·6단계 폼·자막 드래그·프리롤 재생·데모 폴백
- `art.js` — 렌더러 산출물 자리를 대신하는 인라인 SVG(종이 디오라마 / 상품 스튜디오)
- `../docs/ui-ux-spec.md` — 화면 명세(13장이 이 화면)
- `../docs/ARCHITECTURE.md` — 구조 지도
