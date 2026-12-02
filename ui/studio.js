/* ==========================================================================
   쇼츠 스튜디오 · 6단계 편 작업 (Phase 2)
   --------------------------------------------------------------------------
   Isom Studio 의 흐름을 이 프로젝트의 API(`src/server/app.py`)에 그대로 붙인다.

     홈        GET  /api/projects?status=&profile=
     편 상세    GET  /api/projects/{id}
     편 상태    PUT  /api/projects/{id}/episode
     프로필     GET  /api/profiles
     후킹 칩    POST /api/projects/{id}/hook-chips
     타임코드   POST /api/projects/{id}/tts-sync
     소재 필터  POST /api/projects/{id}/assets/filter · GET /assets/used
     렌더       POST /api/projects/{id}/render · GET /api/jobs/{job_id}

   서버가 없으면(파일로 열었거나 :8000/:8080 이 꺼져 있으면) 같은 화면을
   데모 데이터로 돌린다. 데모에서는 저장이 메모리에만 남는다는 것을 화면에 밝힌다.
   ========================================================================== */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const esc = window.StudioArt.esc;
  const clamp = (n, min, max) => Math.min(max, Math.max(min, n));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const clone = (v) => JSON.parse(JSON.stringify(v));
  const icon = (name, cls) => `<svg class="${cls || ""}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;

  /* ── 상수 ───────────────────────────────────────────────────────────── */
  const STEPS = [
    { no: 1, label: "주제·링크", title: "주제와 링크", desc: "주제 한 줄이면 편이 시작됩니다. 링크는 에이전트가 참고합니다.", key: "topic" },
    { no: 2, label: "소재", title: "소재 고르기", desc: "이미 쓴 소재는 숨기고 새 소재만 봅니다. 고른 소재는 used_assets 에 남습니다.", key: "assets" },
    { no: 3, label: "대본·음성", title: "대본과 음성", desc: "후킹 첫 문장 → 1문장 1줄 대본 → 문장별 타임코드. 바뀐 문장만 다시 합성합니다.", key: "script" },
    { no: 4, label: "자동편집", title: "자동편집", desc: "타임코드로 컷 길이를 잡고 렌더 잡을 겁니다.", key: "render" },
    { no: 5, label: "썸네일·제목", title: "썸네일과 제목", desc: "상단 제목 줄 수와 썸네일 씬을 정합니다. 프리뷰가 그대로 따라옵니다.", key: "thumb" },
    { no: 6, label: "내보내기", title: "내보내기", desc: "언어·BGM을 정해 MP4 렌더를 걸고, 끝나면 편을 완료로 표시합니다.", key: "export" },
  ];
  const STATUS_LABEL = { in_progress: "진행 중", blocked: "막힘", done: "완료", trash: "휴지통" };
  const LANG_LABEL = { ko: "한국어 (ko)", en: "English (en)", ja: "日本語 (ja)", zh: "中文 (zh)" };
  const THEMES = ["dark", "midnight", "light"];
  const LS = {
    theme: "shorts.studio.theme",
    api: "shorts.studio.apiBase",
    subY: "shorts.studio.subY.",
    profile: "shorts.studio.profile",
  };

  /* ── 데모 데이터 (서버가 없을 때) ──────────────────────────────────── */
  const DEMO_PROFILES = [
    {
      id: "myth_papercraft",
      name: "myth_papercraft",
      label: "신화 · 2.5D 종이인형",
      description: "신화 쇼츠 · 2.5D 종이인형 · 다국어(ko/en) 나레이션+BGM+자막 · 9:16",
      sourcing_mode: "palette_prompt",
      visual_renderer: "papercraft",
      planner_tone: "epic_story",
      tts_default_speed: 0.96,
      default_lang: "ko",
      languages: ["en", "ko"],
      size: [1080, 1920],
      layout: { top_title_lines: 2, subtitle_y: 0.82, blur_original_subtitles: false },
      audio: { head_padding_s: 0.3, tail_padding_s: 0.65 },
    },
    {
      id: "product_promo",
      name: "product_promo",
      label: "상품 · 판촉/리뷰",
      description: "상품 영상 클립 + 줌·패닝 모션 + 원어 자막 블러 + 짧은 후킹 문장 · 9:16",
      sourcing_mode: "media_basket",
      visual_renderer: "clip_kenburns",
      planner_tone: "hooking_promo",
      tts_default_speed: 1.15,
      default_lang: "ko",
      languages: ["en", "ko"],
      size: [1080, 1920],
      layout: { top_title_lines: 2, subtitle_y: 0.46, blur_original_subtitles: true },
      audio: { head_padding_s: 0.15, tail_padding_s: 0.35 },
    },
    {
      id: "default",
      name: "default",
      label: "기본 프리셋",
      description: "공통 기본값 — 렌더러 simple_card, 신화·판촉이 아닌 실험용",
      sourcing_mode: "palette_prompt",
      visual_renderer: "simple_card",
      planner_tone: "epic_story",
      tts_default_speed: 1.0,
      default_lang: "ko",
      languages: ["en", "ko"],
      size: [1080, 1920],
      layout: { top_title_lines: 2, subtitle_y: 0.82, blur_original_subtitles: false },
      audio: { head_padding_s: 0.25, tail_padding_s: 0.5 },
    },
  ];

  const ZEUS_SCENES = [
    {
      id: "scene_01",
      heading: { ko: "예언", en: "The Prophecy" },
      narration: {
        ko: "밤이 올림포스를 덮었다. 제우스는 잊으려 해도 잊을 수 없는 예언을 떠올린다. 메티스가 낳을 아이가, 언젠가 자신을 넘어선다는 말.",
        en: "Night fell over Olympus. Zeus could not forget the prophecy: the child of Metis would one day surpass him.",
      },
      visual: {
        ko: "층층이 겹친 종이 산등성이 위로 크림색 달이 뜬 2.5D 종이 디오라마. 테라코타 기둥의 신전 한 채, 그 앞에 검은 망토를 두른 제우스 실루엣.",
        en: "A 2.5D paper diorama: layered paper ridges, a cream moon, a terracotta temple, and a dark-cloaked Zeus silhouette.",
      },
      mood: "night",
      duration_hint_s: 8.0,
    },
    {
      id: "scene_02",
      heading: { ko: "삼킨 예언", en: "Swallowed Fate" },
      narration: {
        ko: "그는 메티스를 통째로 삼켰다. 예언을 몸 안에 가두면 아무 일도 일어나지 않으리라 믿었다. 그러나 그의 머릿속에서, 무언가가 조용히 벼려지고 있었다.",
        en: "So he swallowed Metis whole, believing a prophecy kept inside could never come true. But inside his head, something was quietly being forged.",
      },
      visual: {
        ko: "거대한 종이 머리 단면 안쪽에 layered cut-paper 사슬과 청동 망치, 작은 불꽃. 바깥은 어둡고 안쪽만 따뜻한 빛.",
        en: "A cross-section of a giant paper head: layered cut-paper chains, a bronze hammer, and a warm flame inside.",
      },
      mood: "dusk",
      duration_hint_s: 8.0,
    },
    {
      id: "scene_03",
      heading: { ko: "탄생", en: "Birth" },
      narration: {
        ko: "헤파이토스의 청동 도끼가 하늘을 갈랐다. 갈라진 머리에서, 갑옷을 갖춘 아테나가 빛과 함께 걸어 나왔다. 지혜는 마침내, 아무도 예상하지 못한 곳에서 태어났다.",
        en: "Hephaestus's bronze axe split the sky. From the broken head, Athena stepped out in full armor, wrapped in light. Wisdom was born where no one had thought to look.",
      },
      visual: {
        ko: "종이로 만든 번개가 화면을 가르고, 갈라진 머리 조각 사이로 청동 투구를 쓴 아테나가 걸어 나온다. 아래쪽은 플랫폼 캡션을 피해 비워 둔다.",
        en: "Paper lightning cuts the frame; Athena in a bronze helmet steps out between split paper shards. The lower third stays clear.",
      },
      mood: "dawn",
      duration_hint_s: 9.0,
    },
  ];

  const PROMO_SCENES = [
    {
      id: "scene_01",
      heading: { ko: "2주 뒤 달라진 것", en: "Two Weeks Later" },
      narration: {
        ko: "무선 청소기, 2주 써 보고 남은 솔직한 후기입니다. 결론부터 말하면 바닥은 잘 되는데 모서리는 아닙니다.",
        en: "Two weeks with this cordless vacuum — an honest review. The verdict first: great on floors, not on corners.",
      },
      visual: { ko: "밝은 스튜디오에 놓인 무선 청소기와 책상 클로즈업.", en: "A cordless vacuum on a bright studio floor." },
      mood: "day",
      duration_hint_s: 6.5,
    },
    {
      id: "scene_02",
      heading: { ko: "숨은 단점 3가지", en: "Three Catches" },
      narration: {
        ko: "첫째, 무게가 2.7킬로입니다. 둘째, 배터리가 32분입니다. 셋째, 헤드가 높아 소파 밑은 포기해야 합니다.",
        en: "First, it weighs 2.7 kilos. Second, the battery lasts 32 minutes. Third, the head is too tall for under the sofa.",
      },
      visual: { ko: "제품 헤드와 배터리 표시가 확대된 클립.", en: "Close-ups of the head and battery display." },
      mood: "day",
      duration_hint_s: 7.0,
    },
    {
      id: "scene_03",
      heading: { ko: "그래서 살 만한가", en: "Should You Buy It" },
      narration: {
        ko: "원룸이고 원목 바닥이라면 충분합니다. 하지만 반려동물 털이 많다면 이 모델 말고 다른 걸 보세요.",
        en: "For a studio with wood floors, it is enough. If you have lots of pet hair, look at another model.",
      },
      visual: { ko: "비교 컷 — 두 제품이 나란히, 가격 태그가 붙는다.", en: "A comparison shot: two products with price tags." },
      mood: "day",
      duration_hint_s: 6.0,
    },
  ];

  const CTHULHU_SCENES = [
    {
      id: "scene_01",
      heading: { ko: "바다 밑의 인장", en: "The Seal Below" },
      narration: {
        ko: "선원들은 그 섬을 바다의 인장이라 불렀다. 아무도 그 아래에서 잠든 것이 깨어나길 바라지 않았다.",
        en: "Sailors called the island the sea's seal. Nobody wanted what slept beneath it to wake.",
      },
      visual: { ko: "폭풍우 속 검은 섬, 종이 파도가 겹겹이.", en: "A black island in a storm, layered paper waves." },
      mood: "night",
      duration_hint_s: 7.5,
    },
    {
      id: "scene_02",
      heading: { ko: "인장이 풀리다", en: "The Seal Breaks" },
      narration: {
        ko: "인장이 풀린 밤, 바다는 숨을 멈췄다. 그리고 아주 오래된 이름이, 물 밑에서 천천히 떠올랐다.",
        en: "The night the seal broke, the sea stopped breathing. And a very old name rose slowly from the deep.",
      },
      visual: { ko: "물 밑에서 올라오는 거대한 실루엣과 청록 빛.", en: "A huge silhouette rising with teal light." },
      mood: "dusk",
      duration_hint_s: 8.0,
    },
  ];

  const GUIDE_SCENES = [
    {
      id: "scene_01",
      heading: { ko: "3분이면 끝", en: "Three Minutes" },
      narration: {
        ko: "쇼츠 대본, 3분이면 정리됩니다. 오늘은 첫 문장부터 내보내기까지 순서대로 갑니다.",
        en: "A shorts script in three minutes. Today, from the first line to export, in order.",
      },
      visual: { ko: "깔끔한 스튜디오 책상과 노트.", en: "A clean studio desk and a notebook." },
      mood: "day",
      duration_hint_s: 6.0,
    },
    {
      id: "scene_02",
      heading: { ko: "첫 문장이 절반", en: "The Hook Is Half" },
      narration: {
        ko: "첫 문장이 절반입니다. 나머지 문장은 그 약속을 지키는 일이니까요.",
        en: "The first line is half the work. The rest is keeping that promise.",
      },
      visual: { ko: "첫 문장에 밑줄이 그어진 스크립트 종이.", en: "A script page with the first line underlined." },
      mood: "day",
      duration_hint_s: 5.0,
    },
  ];

  const DEMO_PROJECTS = [
    {
      id: "myth-zeus-birth-of-athena",
      title: { ko: "제우스의 머리에서 태어난 여신", en: "The Goddess Born from Zeus's Head" },
      default_lang: "ko",
      profile: "myth_papercraft",
      episode: { status: "in_progress", step: 3, blocked_reason: "", profile: "myth_papercraft" },
      scenes: ZEUS_SCENES,
      updated_at: "2026-11-29T02:18:00Z",
    },
    {
      id: "promo-vacuum-2week",
      title: { ko: "무선 청소기 2주 솔직 후기", en: "Cordless Vacuum, Two Weeks In" },
      default_lang: "ko",
      profile: "product_promo",
      episode: { status: "in_progress", step: 2, blocked_reason: "", profile: "product_promo" },
      scenes: PROMO_SCENES,
      updated_at: "2026-11-28T23:41:00Z",
    },
    {
      id: "myth-cthulhu-dagon",
      title: { ko: "다곤의 귀환", en: "The Return of Dagon" },
      default_lang: "ko",
      profile: "myth_papercraft",
      episode: {
        status: "blocked",
        step: 4,
        blocked_reason: "이미지 생성 키 만료 · 재로그인 필요",
        profile: "myth_papercraft",
      },
      scenes: CTHULHU_SCENES,
      updated_at: "2026-11-28T19:02:00Z",
    },
    {
      id: "promo-desk-lamp",
      title: { ko: "책상 조명, 눈이 편한가", en: "Is This Desk Lamp Easy on the Eyes" },
      default_lang: "ko",
      profile: "product_promo",
      episode: { status: "blocked", step: 3, blocked_reason: "AI 한도 소진 · 17:00 재개", profile: "product_promo" },
      scenes: PROMO_SCENES.slice(0, 2),
      updated_at: "2026-11-28T14:20:00Z",
    },
    {
      id: "guide-shorts-script-3min",
      title: { ko: "3분 만에 끝내는 쇼츠 대본", en: "A Shorts Script in 3 Minutes" },
      default_lang: "ko",
      profile: "default",
      episode: { status: "done", step: 6, blocked_reason: "", profile: "default" },
      scenes: GUIDE_SCENES,
      updated_at: "2026-11-27T11:08:00Z",
    },
  ];

  const DEMO_ASSETS = [
    { label: "올림포스 산등성이 · 밤", url: "https://media.example.com/olympus-ridge-night.jpg", source: "papercraft", tone: "#3a2c25" },
    { label: "크림색 달 클로즈업", url: "https://media.example.com/cream-moon.jpg", source: "papercraft", tone: "#5b442f" },
    { label: "테라코타 신전 정면", url: "https://media.example.com/terracotta-temple.jpg", source: "papercraft", tone: "#7c4526" },
    { label: "종이 머리 단면 · 불꽃", url: "https://media.example.com/paper-head-flame.jpg", source: "papercraft", tone: "#8a603c" },
    { label: "청동 망치와 사슬", url: "https://media.example.com/bronze-hammer.jpg", source: "papercraft", tone: "#6e543c" },
    { label: "번개가 가르는 하늘", url: "https://media.example.com/paper-lightning.jpg", source: "papercraft", tone: "#43332a" },
    { label: "갑옷 입은 아테나", url: "https://media.example.com/athena-armor.jpg", source: "papercraft", tone: "#d9b46a" },
    { label: "무선 청소기 · 스튜디오", url: "https://media.example.com/vacuum-studio.jpg", source: "media_basket", tone: "#2f3b52" },
    { label: "책상 조명 클로즈업", url: "https://media.example.com/desk-lamp.jpg", source: "media_basket", tone: "#e8503a" },
    { label: "원룸 바닥 클립", url: "https://media.example.com/floor-clip.mp4", source: "media_basket", tone: "#1f9d75" },
  ];
  const DEMO_USED = [
    "url:https://media.example.com/olympus-ridge-night.jpg",
    "url:https://media.example.com/cream-moon.jpg",
    "url:https://media.example.com/paper-head-flame.jpg",
  ];

  /* ── 상태 ───────────────────────────────────────────────────────────── */
  const state = {
    online: false,
    apiBase: "",
    view: "home",
    step: 1,
    profiles: [],
    projects: [],
    project: null,
    scenes: [],
    episode: { status: "in_progress", step: 1, blocked_reason: "", profile: "" },
    lines: {},
    linesBase: {},
    filter: { status: "all", profile: "all" },
    lang: "ko",
    subtitleY: 0.46,
    blur: false,
    blurBox: null,
    layoutSource: "프로필 기본값",
    titleLines: 2,
    titleText: "",
    thumbSceneId: "",
    variants: {},
    tts: null,
    ttsMeta: null,
    hooks: [],
    hookApplied: null,
    hooksLoading: false,
    selectedSceneId: "",
    jobs: [],
    playing: false,
    time: 0,
    lastFrame: 0,
    renderMode: "auto",
    stillsOnly: false,
    draft: { topic: "", links: "", title: "", lang: "ko", profile: "myth_papercraft" },
    assets: null,
    hideUsed: true,
    profilePick: "",
    dialogProfile: "",
    saveState: "idle",
  };

  const els = {};

  function cacheEls() {
    const ids = [
      "app", "navHome", "navBlockedCount", "profileSelect", "profileFilter", "btnRefresh", "crumbKicker", "crumbTitle",
      "chipEpisode", "chipStep", "chipSaved", "viewHome", "viewStep", "workScroll", "blockedBanner", "blockedTitle",
      "blockedDesc", "btnBlockedFilter", "homeCount", "epGrid", "homeEmpty", "btnEmptyNew", "btnNewEpisode",
      "statusSeg", "homeApiNote", "stepKicker", "stepTitle", "stepDesc", "btnPrevStep", "btnNextStep", "stepBlocked", "btnUnblock",
      "s1Topic", "s1Links", "s1Title", "s1Lang", "s1Profiles", "s1ProfileFacts", "s1Hint", "btnCreateEpisode", "btnPlanScript",
      "swHideUsed", "assetCounts", "assetGrid", "assetUpload", "hookRow", "btnHookRefresh", "hookTone", "sceneSelect", "btnJson",
      "btnSync", "lineList", "btnAddLine", "lineChars", "ttsStats", "btnResynth", "resynthCount", "timingBody",
      "ttsWarnings", "cutList", "cutTotal", "renderMode", "swStills", "renderBgm", "btnRender", "renderHint", "jobList",
      "s5TitleKo", "s5TitleEn", "s5TitleLines", "s5ThumbScene", "btnSaveTitle", "s5Hint", "thumbPreview", "s6Lang",
      "s6Bgm", "swDryRun", "btnExport", "btnMarkDone", "exportJobList", "specList", "previewScene", "stage", "stageWrap", "stageArt",
      "stageTitle", "blurBox", "subtitle", "subtitleText", "subHandle", "subY", "subYVal", "subYSource", "swBlurRail",
      "swBlurSide", "blurNote", "sentenceList", "ttsTotal", "btnPlay", "tNow", "tTotal", "scrub", "scrubFill",
      "toastLayer", "jsonScrim", "jsonDialog", "jsonText", "jsonHint", "btnJsonApply", "profileScrim", "profileDialog",
      "profileList", "profileHint", "btnApplyProfile", "btnProfileSettings", "serverChip", "serverDot", "serverLabel",
      "themeSeg", "topChips",
    ];
    ids.forEach((id) => {
      els[id] = document.getElementById(id);
    });
  }

  /* ── 유틸 ───────────────────────────────────────────────────────────── */
  const fmtClock = (t) => {
    const s = Math.max(0, Math.round(t));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };
  const fmtSec = (t) => `${Number(t || 0).toFixed(1)}s`;
  const tr = (value, lang) => {
    if (typeof value === "string") return value;
    if (!value) return "";
    return value[lang || state.lang] || value.ko || value.en || Object.values(value)[0] || "";
  };
  const stepInfo = (no) => STEPS.find((s) => s.no === no) || STEPS[0];
  const currentProfile = () => state.profiles.find((p) => p.id === state.episode.profile) || state.profiles[0] || DEMO_PROFILES[0];
  const isPromo = () => String(state.episode.profile || "").indexOf("promo") >= 0;
  const profileLayout = () => (currentProfile() || {}).layout || { top_title_lines: 2, subtitle_y: 0.82, blur_original_subtitles: false };

  function splitSentences(text) {
    const body = String(text || "").replace(/\s+/g, " ").trim();
    if (!body) return [];
    // 문장 끝(마침표·물음표·느낌표·말줄임) 뒤에 공백이 올 때만 나눈다.
    // 그래야 "2.7킬로" 같은 소수점에서 문장이 쪼개지지 않는다.
    const rough = body.split(/(?<=[.!?。…])\s+/);
    const parts = [];
    rough.forEach((chunk) => {
      const piece = chunk.trim();
      if (!piece) return;
      // 마침표가 전혀 없는 긴 덩어리는 예전 규칙으로 한 번 더 나눈다.
      if (piece.length > 120 && !/[.!?。…]/.test(piece)) parts.push(...(piece.match(/[^,]+,\s*/g) || [piece]).map((p) => p.trim()).filter(Boolean));
      else parts.push(piece);
    });
    return parts;
  }

  function estimateDuration(text) {
    const body = String(text || "").trim();
    if (!body) return 1.2;
    if (/^[\x00-\x7F\s]+$/.test(body)) return clamp(body.split(/\s+/).length / 2.9 + 0.3, 1.5, 60);
    return clamp(body.replace(/\s+/g, "").length / 9.2 + 0.4, 1.2, 60);
  }

  function toast(message, opts) {
    const o = opts || {};
    const el = document.createElement("div");
    el.className = "toast";
    el.innerHTML = `<i class="dot dot--${o.tone || "info"}" aria-hidden="true"></i><span>${esc(message)}</span>`;
    if (o.action) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = o.action.label;
      btn.addEventListener("click", () => {
        el.remove();
        o.action.run();
      });
      el.appendChild(btn);
    }
    els.toastLayer.appendChild(el);
    setTimeout(() => el.remove(), o.timeout || 4200);
  }

  function setSaved(text, tone) {
    els.chipSaved.textContent = text || "자동 저장";
    els.chipSaved.className = `chip chip--${tone || "ghost"}`;
  }

  /* ── API ────────────────────────────────────────────────────────────── */
  async function api(path, opts) {
    if (!state.online) throw new Error("offline");
    const options = opts || {};
    const res = await fetch(state.apiBase + path, {
      method: options.method || "GET",
      headers: options.body ? { "Content-Type": "application/json" } : undefined,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
    if (!res.ok) {
      let detail = "";
      try {
        const data = await res.json();
        detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      } catch (err) {
        detail = res.statusText;
      }
      const error = new Error(detail || `HTTP ${res.status}`);
      error.status = res.status;
      throw error;
    }
    if (res.status === 204) return null;
    return res.json();
  }

  async function probe(base) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 1400);
    try {
      const res = await fetch(`${base}/api/health`, { signal: controller.signal, headers: { Accept: "application/json" } });
      if (!res.ok) return false;
      const data = await res.json();
      return data && data.status === "ok";
    } catch (err) {
      return false;
    } finally {
      clearTimeout(timer);
    }
  }

  async function detectServer() {
    const params = new URLSearchParams(location.search);
    const candidates = [];
    if (params.get("api")) candidates.push(params.get("api").replace(/\/$/, ""));
    try {
      const saved = localStorage.getItem(LS.api);
      if (saved) candidates.push(saved.replace(/\/$/, ""));
    } catch (err) {
      /* 저장소를 못 쓰면 넘어간다 */
    }
    // 서버(uvicorn)는 ui/ 정적 파일을 직접 서빙하지 않으므로 같은 오리진은 탐색하지 않는다.
    // 다른 오리진에 붙이려면 ?api=http://host:port 로 지정한다.
    candidates.push("http://127.0.0.1:8000", "http://127.0.0.1:8080");

    const unique = Array.from(new Set(candidates.filter(Boolean)));
    for (const base of unique) {
      if (await probe(base)) {
        state.apiBase = base;
        state.online = true;
        return;
      }
    }
    state.online = false;
  }

  async function refreshProfiles() {
    if (state.online) {
      try {
        const data = await api("/api/profiles");
        state.profiles = (data.profiles || []).filter((p) => !p.error);
      } catch (err) {
        state.profiles = clone(DEMO_PROFILES);
      }
    } else {
      state.profiles = clone(DEMO_PROFILES);
    }
    if (!state.profiles.length) state.profiles = clone(DEMO_PROFILES);
    if (state.project && !state.profiles.some((p) => p.id === state.episode.profile)) {
      state.episode.profile = state.profiles[0].id;
    }
    state.draft.profile = state.profilePick || state.draft.profile || state.profiles[0].id;
  }

  function projectSummary(detail) {
    const episode = detail.episode || {};
    const step = Number(episode.step || 1);
    return {
      id: detail.id,
      display_title: detail.display_title || tr(detail.title) || detail.id,
      title: detail.title,
      default_lang: detail.default_lang,
      scene_count: (detail.scenes || []).length,
      updated_at: detail.updated_at,
      profile: episode.profile || detail.profile,
      status: episode.status,
      step,
      blocked_reason: episode.blocked_reason,
      status_label: STATUS_LABEL[episode.status],
      step_label: stepInfo(step).label,
      is_blocked: episode.status === "blocked",
    };
  }

  async function fetchProjects() {
    if (state.online) {
      const query = new URLSearchParams();
      if (state.filter.status !== "all") query.set("status", state.filter.status);
      if (state.filter.profile !== "all") query.set("profile", state.filter.profile);
      const suffix = query.toString() ? `?${query}` : "";
      const data = await api(`/api/projects${suffix}`);
      state.projects = data.projects || [];
    } else {
      state.projects = DEMO_PROJECTS.filter((p) => {
        if (state.filter.status !== "all" && p.episode.status !== state.filter.status) return false;
        if (state.filter.profile !== "all" && p.episode.profile !== state.filter.profile) return false;
        return true;
      }).map(projectSummary);
    }
    renderHome();
  }

  async function loadDemoProject(id) {
    const source = DEMO_PROJECTS.find((p) => p.id === id) || DEMO_PROJECTS[0];
    return {
      ...clone(source),
      display_title: tr(source.title),
      title_text: tr(source.title),
      scene_ids: source.scenes.map((s) => s.id),
    };
  }

  async function openProject(id) {
    try {
      const detail = state.online ? await api(`/api/projects/${id}`) : await loadDemoProject(id);
      applyProject(detail);
      if (state.online) {
        loadJobs();
      } else {
        state.jobs = [];
        renderJobs();
      }
    } catch (err) {
      toast(`편을 열지 못했습니다: ${err.message}`, { tone: "danger" });
    }
  }

  function applyProject(detail) {
    state.project = detail;
    state.scenes = clone(detail.scenes || []);
    state.episode = Object.assign(
      { status: "in_progress", step: 1, blocked_reason: "", profile: "" },
      detail.episode || {},
      { profile: detail.profile || (detail.episode || {}).profile || state.profiles[0].id }
    );
    if (!state.episode.status) state.episode.status = "in_progress";
    state.lang = detail.default_lang || "ko";
    state.selectedSceneId = (detail.scene_ids || [])[0] || (state.scenes[0] || {}).id || "";
    state.titleText = detail.title_text || tr(detail.title);
    const studioMeta = (detail.meta && detail.meta.studio) || {};
    state.draft.topic = studioMeta.topic || state.titleText || "";
    state.draft.links = Array.isArray(studioMeta.links) ? studioMeta.links.join("\n") : "";
    state.draft.title = state.titleText || "";
    state.thumbSceneId = state.thumbSceneId && state.scenes.some((s) => s.id === state.thumbSceneId)
      ? state.thumbSceneId
      : state.selectedSceneId;
    state.lines = {};
    state.scenes.forEach((scene) => {
      state.lines[scene.id] = splitSentences(tr(scene.narration));
    });
    state.linesBase = clone(state.lines);
    state.tts = null;
    state.ttsMeta = null;
    state.hooks = [];
    state.hooksLoading = false;
    state.hookApplied = null;
    state.variants = {};
    state.time = 0;
    state.playing = false;
    state.profilePick = state.episode.profile;
    state.draft.profile = state.episode.profile;

    const layout = profileLayout();
    state.titleLines = Number(layout.top_title_lines || 2);
    const stored = readStoredSubY(detail.id);
    const savedLayout = detail.render_layout || null;
    state.subtitleY = savedLayout && savedLayout.subtitle_y != null
      ? Number(savedLayout.subtitle_y)
      : stored == null
        ? Number(layout.subtitle_y != null ? layout.subtitle_y : 0.46)
        : stored;
    state.blur = savedLayout && savedLayout.blur_original_subtitles != null
      ? Boolean(savedLayout.blur_original_subtitles)
      : Boolean(layout.blur_original_subtitles);
    state.blurBox = (savedLayout && savedLayout.blur_box) || layout.blur_box || null;
    state.layoutSource = savedLayout ? "프로젝트 저장값" : stored == null ? "프로필 기본값" : "이 브라우저 기억";

    setSubtitleY(state.subtitleY);
    els.subYSource.textContent = state.layoutSource;
    els.s1Topic.value = "";
    els.s1Title.value = state.titleText || "";
    els.s5TitleKo.value = tr(detail.title, "ko") || state.titleText || "";
    els.s5TitleEn.value = tr(detail.title, "en") || "";

    state.view = "step";
    state.step = Number(state.episode.step || 1);
    if (state.step < 1 || state.step > 6) state.step = 1;
    state.scenes.forEach((scene, i) => {
      state.variants[scene.id] = 1;
    });
    renderAll();
    if (state.online) loadJobs();
  }

  function readStoredSubY(id) {
    try {
      const raw = localStorage.getItem(LS.subY + id);
      if (raw == null) return null;
      const value = Number(raw);
      return Number.isFinite(value) ? value : null;
    } catch (err) {
      return null;
    }
  }

  function storeSubY() {
    if (!state.project) return;
    try {
      localStorage.setItem(LS.subY + state.project.id, String(state.subtitleY));
    } catch (err) {
      /* 저장소를 못 쓰면 넘어간다 */
    }
  }

  async function saveEpisode(patch, opts) {
    const o = opts || {};
    Object.assign(state.episode, patch);
    if (!state.project) return null;
    if (!state.online) {
      const demo = DEMO_PROJECTS.find((p) => p.id === state.project.id);
      if (demo) Object.assign(demo.episode, patch);
      setSaved("데모 · 메모리에 저장", "wait");
      return null;
    }
    try {
      const data = await api(`/api/projects/${state.project.id}/episode`, { method: "PUT", body: patch });
      state.episode = Object.assign({}, state.episode, data.episode || {});
      setSaved("저장됨", "ok");
      return data;
    } catch (err) {
      setSaved("저장 실패", "wait");
      if (!o.quiet) toast(`편 상태 저장 실패: ${err.message}`, { tone: "danger" });
      return null;
    }
  }

  async function saveProject(patch, opts) {
    const o = opts || {};
    if (!state.project) return null;
    if (!state.online) {
      Object.assign(state.project, patch);
      setSaved("데모 · 메모리에 저장", "wait");
      return state.project;
    }
    try {
      const data = await api(`/api/projects/${state.project.id}`, { method: "PUT", body: patch });
      state.project = data;
      setSaved("저장됨", "ok");
      return data;
    } catch (err) {
      setSaved("저장 실패", "wait");
      if (!o.quiet) toast(`저장 실패: ${err.message}`, { tone: "danger" });
      return null;
    }
  }

  /* ── 사이드바 · 상단 ───────────────────────────────────────────────── */
  function renderSidebar() {
    els.navHome.setAttribute("aria-current", state.view === "home" ? "page" : "false");
    const blocked = state.projects.filter((p) => p.is_blocked || p.status === "blocked");
    els.navBlockedCount.hidden = blocked.length === 0;
    els.navBlockedCount.textContent = String(blocked.length);

    const current = state.project ? Number(state.episode.step || 1) : 0;
    $$(".wz").forEach((btn) => {
      const no = Number(btn.dataset.step);
      const active = state.view === "step" && state.step === no;
      btn.toggleAttribute("aria-current", false);
      if (active) btn.setAttribute("aria-current", "step");
      let stateName = "idle";
      if (state.project) {
        if (state.episode.status === "blocked" && no === current) stateName = "blocked";
        else if (no === current && active) stateName = "current";
        else if (no < current) stateName = "done";
        else if (no === current) stateName = "current";
      }
      btn.dataset.state = stateName;
    });

    els.serverLabel.textContent = state.online ? state.apiBase.replace(/^https?:\/\//, "") : "데모 데이터";
    els.serverDot.className = `dot dot--${state.online ? "ok" : "wait"}`;
    els.serverChip.title = state.online ? "API 서버 연결됨 — 눌러서 주소 변경" : "데모 데이터 — 눌러서 API 주소 입력";

    const theme = document.documentElement.getAttribute("data-theme") || "dark";
    $$("#themeSeg button").forEach((btn) => {
      btn.setAttribute("aria-pressed", String(btn.dataset.theme === theme));
    });
  }

  function renderTop() {
    const step = stepInfo(state.view === "home" ? state.episode.step || 1 : state.step);
    els.crumbKicker.textContent = state.view === "home" ? "편 작업 홈" : `STEP ${step.no} / 6`;
    els.crumbTitle.textContent =
      state.view === "home" ? "쇼츠 스튜디오" : state.project ? state.titleText || state.project.id : "새 편 만들기";

    if (state.project) {
      els.chipEpisode.textContent = state.episode.status === "blocked" ? "막힘" : STATUS_LABEL[state.episode.status] || "진행 중";
      els.chipEpisode.className = `chip ${state.episode.status === "blocked" ? "chip--wait" : "chip--ghost"}`;
      els.chipStep.textContent = `${step.no}단계 · ${step.label}`;
      els.chipStep.hidden = false;
    } else {
      els.chipEpisode.textContent = "편 없음";
      els.chipEpisode.className = "chip chip--ghost";
      els.chipStep.hidden = true;
    }

    const selected = state.profilePick || state.episode.profile || (state.profiles[0] || {}).id;
    els.profileSelect.innerHTML = state.profiles
      .map((p) => `<option value="${esc(p.id)}"${p.id === selected ? " selected" : ""}>${esc(p.label || p.id)}</option>`)
      .join("");
    els.profileFilter.innerHTML =
      `<option value="all">모든 프로필</option>` +
      state.profiles.map((p) => `<option value="${esc(p.id)}">${esc(p.label || p.id)}</option>`).join("");
    els.profileFilter.value = state.filter.profile;
  }

  /* ── 홈 ─────────────────────────────────────────────────────────────── */
  function renderHome() {
    const blocked = state.projects.filter((p) => p.status === "blocked");
    if (blocked.length) {
      els.blockedBanner.hidden = false;
      els.blockedTitle.textContent = `막힌 편 ${blocked.length} — 사람이 풀어야 진행됩니다`;
      els.blockedDesc.textContent = blocked
        .map((p) => `${p.display_title}: ${p.blocked_reason || "사유 없음"}`)
        .join(" · ");
    } else {
      els.blockedBanner.hidden = true;
    }

    els.homeCount.textContent = `${state.projects.length}편`;
    els.homeEmpty.hidden = state.projects.length > 0;
    els.epGrid.hidden = state.projects.length === 0;

    els.epGrid.innerHTML = state.projects
      .map((p, index) => {
        const demo = state.online ? null : DEMO_PROJECTS.find((d) => d.id === p.id);
        const scene = (demo && demo.scenes[0]) || { id: p.id, heading: p.display_title };
        const art = window.StudioArt.svg(scene, { lang: p.default_lang || "ko", profile: p.profile });
        const status = p.status || "in_progress";
        return `<button class="ep-card" type="button" data-id="${esc(p.id)}" data-blocked="${String(status === "blocked")}" aria-label="${esc(p.display_title)} 열기">
          <span class="ep-thumb">${art}<span class="ep-no">${String(index + 1).padStart(2, "0")}</span></span>
          <span class="ep-body">
            <span class="ep-top">
              <span class="ep-status" data-status="${esc(status)}"><i class="dot dot--${status === "blocked" ? "wait" : status === "done" ? "ok" : "info"}" aria-hidden="true"></i>${esc(STATUS_LABEL[status] || status)}</span>
              <span class="ep-meta">${esc(p.step_label || "")}</span>
            </span>
            <span class="ep-title">${esc(p.display_title)}</span>
            <span class="ep-meta"><b>${p.scene_count || 0}</b>씬 · ${esc(profileShort(p.profile))} · ${esc(shortTime(p.updated_at))}</span>
            ${status === "blocked" ? `<span class="ep-reason">${icon("warn")}<span>${esc(p.blocked_reason || "사유가 기록되지 않았습니다")}</span></span>` : ""}
            <span class="ep-foot"><span class="ep-id">${esc(p.id)}</span><span class="go">이어서 ${icon("chevron")}</span></span>
          </span>
        </button>`;
      })
      .join("");
  }

  const PROFILE_SHORT = { myth_papercraft: "신화", product_promo: "상품", default: "기본" };

  function profileShort(id) {
    return PROFILE_SHORT[id] || String(id || "").replace(/_/g, " ");
  }

  function shortTime(value) {
    if (!value) return "—";
    const text = String(value);
    const match = text.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
    if (!match) return text;
    let month = Number(match[2]);
    let day = Number(match[3]);
    let hour = Number(match[4]);
    let minute = match[5];
    if (text.endsWith("Z")) {
      // 서버는 UTC 로 적는다 — 화면은 한국 시간으로 보여 준다.
      const date = new Date(Date.UTC(Number(match[1]), month - 1, day, hour, Number(minute)) + 9 * 3600 * 1000);
      month = date.getUTCMonth() + 1;
      day = date.getUTCDate();
      hour = date.getUTCHours();
      minute = String(date.getUTCMinutes()).padStart(2, "0");
    }
    return `${month}/${day} ${String(hour).padStart(2, "0")}:${minute}`;
  }

  /* ── 단계 화면 공통 ────────────────────────────────────────────────── */
  function renderStep() {
    const info = stepInfo(state.step);
    els.stepKicker.textContent = `STEP ${info.no} · ${info.label}`;
    els.stepTitle.textContent = info.title;
    els.stepDesc.textContent = info.desc;
    els.btnPrevStep.disabled = state.step <= 1;
    els.btnNextStep.textContent = state.step >= 6 ? "홈으로" : "다음 →";
    $$("#viewStep .pane").forEach((pane) => {
      pane.hidden = Number(pane.dataset.step) !== state.step;
    });
    const blocked = state.episode.status === "blocked" && state.project;
    els.stepBlocked.hidden = !blocked;
    if (blocked) {
      els.stepBlocked.querySelector("b").textContent = `이 편은 막혀 있습니다 — ${state.episode.blocked_reason || "사유 없음"}`;
      els.stepBlocked.querySelector("p").textContent = "사람이 풀고 아래 버튼으로 막힘을 풀면 에이전트가 이어서 진행할 수 있습니다.";
    }
  }

  function goView(view, step) {
    if (view === "step" && !state.project && Number(step) > 1) {
      toast("먼저 ① 단계에서 편을 만드세요.", { tone: "wait" });
      step = 1;
    }
    state.view = view;
    if (step) state.step = step;
    els.viewHome.hidden = view !== "home";
    els.viewHome.classList.toggle("is-active", view === "home");
    els.viewStep.hidden = view !== "step";
    els.viewStep.classList.toggle("is-active", view === "step");
    els.workScroll.scrollTop = 0;
    if (view === "step") renderStep();
    renderSidebar();
    renderTop();
    if (view === "home") renderHome();
  }

  function setStep(step, opts) {
    const o = opts || {};
    if (step > 1 && !state.project) {
      toast("편을 만든 뒤 단계가 열립니다.", { tone: "wait" });
      step = 1;
    }
    state.step = clamp(step, 1, 6);
    if (state.project && state.view === "step" && !o.silent) {
      if (state.episode.status !== "blocked" && state.episode.step !== state.step) saveEpisode({ step: state.step }, { quiet: true });
    }
    goView("step", state.step);
    renderStepContent();
    if (state.step === 2 && state.project) loadAssets();
  }

  function renderStepContent() {
    if (state.step === 1) renderStep1();
    if (state.step === 2) renderAssets();
    if (state.step === 3) renderScript();
    if (state.step === 4) renderRender();
    if (state.step === 5) renderThumbStep();
    if (state.step === 6) renderExport();
  }

  /* ── ① 주제·링크 ───────────────────────────────────────────────────── */
  function renderStep1() {
    els.s1Topic.value = state.draft.topic || "";
    els.s1Links.value = state.draft.links || "";
    els.s1Title.value = state.draft.title || "";
    $$("#s1Lang button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.lang === state.draft.lang)));
    els.s1Profiles.innerHTML = state.profiles
      .map(
        (p) => `<button class="profile-opt" type="button" data-profile="${esc(p.id)}" aria-pressed="${String((state.profilePick || state.draft.profile) === p.id)}">
          <span class="radio" aria-hidden="true"></span>
          <span><b>${esc(p.label || p.id)}</b><small>${esc(p.description || "")}</small></span>
        </button>`
      )
      .join("");
    const picked = state.profiles.find((p) => p.id === (state.profilePick || state.draft.profile)) || state.profiles[0];
    if (picked) {
      const layout = picked.layout || {};
      els.s1ProfileFacts.innerHTML = [
        ["렌더러", picked.visual_renderer || "—"],
        ["톤", picked.planner_tone || "—"],
        ["소재 방식", picked.sourcing_mode || "—"],
        ["자막 위치", `${Number(layout.subtitle_y != null ? layout.subtitle_y : 0.82).toFixed(2)} · ${layout.blur_original_subtitles ? "원어 블러" : "블러 없음"}`],
        ["기본 배속", `${Number(picked.tts_default_speed || 1).toFixed(2)}×`],
      ]
        .map(([k, v]) => `<div class="mini-row"><span>${esc(k)}</span><b>${esc(v)}</b></div>`)
        .join("");
    }
    els.s1Hint.textContent = `${state.draft.lang === "ko" ? "한국어" : "English"} · 템플릿 1씬으로 만들거나, 'AI로 대본 뽑기'로 5~6컷 대본을 바로 받습니다.`;
  }

  async function createEpisode() {
    const topic = (els.s1Topic.value || "").trim();
    if (!topic) {
      els.s1Topic.focus();
      toast("주제를 한 줄 적어 주세요.", { tone: "wait" });
      return;
    }
    const profile = state.profilePick || state.draft.profile || state.profiles[0].id;
    const title = (els.s1Title.value || "").trim() || topic;
    const lang = state.draft.lang;
    const links = (els.s1Links.value || "")
      .split(/\n+/)
      .map((line) => line.trim())
      .filter(Boolean);

    state.draft = { topic, links: links.join("\n"), title, lang, profile };
    const body = {
      title: { [lang]: title },
      default_lang: lang,
      profile,
      episode: { status: "in_progress", step: 1, profile },
      meta: { studio: { links, topic } },
      scenes: [
        {
          id: "scene_01",
          heading: { [lang]: topic },
          narration: { [lang]: `${topic}. 첫 문장을 여기서 시작합니다.` },
          duration_hint_s: 6.0,
        },
      ],
    };

    els.btnCreateEpisode.disabled = true;
    try {
      if (state.online) {
        const detail = await api("/api/projects", { method: "POST", body });
        toast("편을 만들었습니다.", { tone: "ok" });
        applyProject(detail);
        await fetchProjects();
      } else {
        const id = (title || topic)
          .toLowerCase()
          .replace(/[^0-9a-z가-힣\s-]/g, "")
          .replace(/[\s_]+/g, "-")
          .slice(0, 48) || `episode-${DEMO_PROJECTS.length + 1}`;
        const detail = {
          id,
          title: { [lang]: title },
          display_title: title,
          title_text: title,
          default_lang: lang,
          profile,
          episode: { status: "in_progress", step: 1, blocked_reason: "", profile },
          scenes: clone(body.scenes),
          scene_ids: ["scene_01"],
          updated_at: new Date().toISOString().replace(/\.\d+Z$/, "Z"),
        };
        DEMO_PROJECTS.unshift(detail);
        state.projects.unshift(projectSummary(detail));
        applyProject(detail);
        toast("데모 편을 만들었습니다 — 메모리에만 남습니다.", { tone: "wait" });
      }
      setStep(2);
    } catch (err) {
      toast(`편 생성 실패: ${err.message}`, { tone: "danger" });
    } finally {
      els.btnCreateEpisode.disabled = false;
    }
  }

  /* AI로 대본 뽑기(①) — 주제를 서버 플래너에 넘겨 5~6컷 대본을 만들고 ③으로 넘어간다.
     서버가 없으면 데모 계획서를 메모리에만 만든다(저장 안 됨을 화면에 밝힘). */
  function demoPlanScenes(topic) {
    const roles = [
      ["hook", "아무도 예상하지 못한 이야기가 여기서 시작된다. ${topic}."],
      ["setup", "처음엔 작은 전조였다. 그러나 기록은 이미 ${topic} 쪽으로 기울고 있었다."],
      ["rise", "사람들이 외면하는 동안, 한 사람만이 그 징후를 알아보았다. ${topic}."],
      ["turn", "순간 모든 것이 뒤집혔다. 알고 보니 ${topic} 은 시작에 불과했다."],
      ["climax", "이제 선택은 하나뿐이다. ${topic} 을(를) 받아들일 것인가, 지울 것인가."],
      ["resolve", "기록은 남았다. 다음에 이 이야기를 꺼내는 사람에게, ${topic} 은 다시 시작된다."],
    ];
    const lang = state.draft.lang || "ko";
    return roles.map(([role, line], index) => ({
      id: `scene_${String(index + 1).padStart(2, "0")}`,
      role,
      narration: { [lang]: line.replace(/\$\{topic\}/g, topic) },
      heading: { [lang]: role === "hook" ? "시작" : role === "resolve" ? "기록" : "전개" },
      mood: role === "climax" ? "dusk" : "day",
      duration_hint_s: role === "hook" ? 4 : 7,
      transition: "fade",
    }));
  }

  async function planScript() {
    const topic = (els.s1Topic.value || "").trim();
    if (!topic) {
      toast("주제를 한 줄 적어 주세요.", { tone: "wait" });
      els.s1Topic.focus();
      return;
    }
    state.draft.topic = topic;
    const lang = state.draft.lang || "ko";

    // 편이 없으면 먼저 템플릿 편을 만든 뒤 그 편에 계획서를 적용한다.
    if (!state.project) {
      await createEpisode();
      if (!state.project) return;
    }
    if ((state.project.scene_count || 0) > 1) {
      const okay = window.confirm("지금 대본을 AI 계획서로 바꿉니다. ③에서 고친 문장·②에서 붙인 소재는 사라집니다. 계속할까요?");
      if (!okay) return;
    }

    els.btnPlanScript.disabled = true;
    try {
      if (state.online) {
        const result = await api(`/api/projects/${encodeURIComponent(state.project.id)}/plan`, {
          method: "POST",
          body: { topic, planner: "rule", lang, scenes: 6, apply: true },
        });
        applyProject(result.project || result);
        await fetchProjects();
        const warnings = (result.warnings || []).length;
        toast(`AI가 ${result.scene_count}컷 대본을 뽑았습니다${warnings ? ` · 경고 ${warnings}건` : ""}.`, { tone: "ok" });
      } else {
        const scenes = demoPlanScenes(topic);
        const id = state.project.id;
        const demo = Object.assign({}, state.project, {
          scenes: clone(scenes),
          scene_ids: scenes.map((scene) => scene.id),
          scene_count: scenes.length,
          title: { [lang]: topic },
          display_title: topic,
          title_text: topic,
        });
        const index = DEMO_PROJECTS.findIndex((item) => item.id === id);
        if (index >= 0) DEMO_PROJECTS[index] = demo;
        applyProject(demo);
        toast(`데모 계획서 ${scenes.length}컷을 만들었습니다 — 메모리에만 남습니다.`, { tone: "wait" });
      }
      setStep(3);
    } catch (err) {
      toast(`대본 기획 실패: ${err.message}`, { tone: "danger" });
    } finally {
      els.btnPlanScript.disabled = false;
    }
  }

  /* ── ② 소재 ──────────────────────────────────────────────────────────
     서버가 있는 경우 편의 assets/ 폴더에 있는 실제 소재(찍은 영상·사진)를 보여 주고,
     '쓰기'를 누르면 고른 컷의 scenes[].asset 에 그 소재를 저장한다(렌더가 그 파일을 씀).
     서버가 없거나 폴더가 비었을 때만 예시 소재를 보여 준다. */
  function assetKeyOf(asset) {
    return asset && asset.path ? `path:${asset.path}` : `url:${asset.url}`;
  }

  function assetSrc(asset) {
    const url = asset && asset.url ? String(asset.url) : "";
    if (!url) return "";
    return /^https?:/i.test(url) ? url : state.apiBase + url;
  }

  async function loadAssets() {
    let items = [];
    let live = false;
    if (state.online && state.project) {
      try {
        const listing = await api(`/api/projects/${state.project.id}/assets`);
        if (Array.isArray(listing.assets) && listing.assets.length) {
          items = listing.assets.map((entry) => ({
            label: entry.name,
            kind: entry.kind,
            path: entry.path,
            asset_path: entry.asset_path,
            url: entry.url,
            bytes: entry.bytes,
            source: entry.kind === "video" ? "영상" : entry.kind === "image" ? "사진" : entry.kind,
            tone: entry.kind === "video" ? "#1f9d75" : "#3a2c25",
          }));
          live = true;
        }
      } catch (err) {
        toast(`소재 목록을 읽지 못했습니다 — 예시로 보여 줍니다: ${err.message}`, { tone: "wait" });
      }
    }
    if (!items.length) {
      items = DEMO_ASSETS.map((a) => ({ ...a, kind: "demo" }));
    }
    let usedKeys = new Set(DEMO_USED.slice());
    if (state.online && state.project) {
      try {
        const used = await api(`/api/projects/${state.project.id}/assets/used`);
        usedKeys = new Set((used.assets || []).map((item) => item.key));
      } catch (err) {
        /* 사용 기록을 못 읽어도 목록은 보여 준다 */
      }
    }
    state.assetsLive = live;
    state.assetsAll = items.map((item) => ({ ...item, used: usedKeys.has(assetKeyOf(item)) }));
    state.assets = state.assetsAll.filter((item) => !state.hideUsed || !item.used);
    renderAssets();
  }

  function renderAssets() {
    const all = state.assetsAll || [];
    const list = state.assets || [];
    const used = all.filter((a) => a.used).length;
    els.assetCounts.textContent = `후보 ${all.length} · 새 소재 ${Math.max(0, all.length - used)} · 사용 ${used}${
      state.assetsLive ? "" : " · 예시"
    }`;
    els.swHideUsed.setAttribute("aria-checked", String(state.hideUsed));
    els.assetGrid.innerHTML = list
      .map((a, i) => {
        const kind = a.kind || "demo";
        const src = assetSrc(a);
        const thumb =
          kind === "image" && src
            ? `<img class="asset-img" src="${esc(src)}" alt="${esc(a.label)}" loading="lazy">`
            : kind === "video" && src
              ? `<video class="asset-img" src="${esc(src)}" muted playsinline preload="metadata"></video>`
              : "";
        return `<div class="asset-card" data-used="${String(Boolean(a.used))}">
          <div class="asset-thumb" style="--art:linear-gradient(140deg, ${esc(a.tone || "#3a2c25")}, #191410)">
            ${thumb}
            <span>${esc(a.source || "asset")}</span>
            ${a.used ? '<span class="asset-used-badge">사용됨</span>' : ""}
          </div>
          <div class="asset-info">
            <b>${esc(a.label || a.url)}</b>
            <small>${esc(String(a.path || a.url || "").replace("https://media.example.com/", ""))}</small>
            <div class="asset-actions">
              <button class="btn btn--sm btn--quiet" type="button" data-act="preview" data-index="${i}">미리보기</button>
              <button class="btn btn--sm" type="button" data-act="use" data-index="${i}">${a.used ? "다시 쓰기" : "쓰기"}</button>
            </div>
          </div>
        </div>`;
      })
      .join("");
    if (!list.length) {
      els.assetGrid.innerHTML = `<div class="empty"><b>새 소재가 없습니다</b><p>${
        state.assetsLive
          ? "‘소재 올리기’로 영상·사진을 올리거나, ‘이미 쓴 소재 숨기기’를 끄면 사용한 소재도 보입니다."
          : "서버에 연결하면 편의 assets/ 폴더 소재를 보여 줍니다."
      }</p></div>`;
    }
  }

  /* 소재를 고른 컷의 scenes[].asset 에 붙이고 대본에 저장한다. */
  async function applyAssetToScene(asset) {
    if (!state.project) {
      toast("편을 먼저 열어 주세요.", { tone: "wait" });
      return;
    }
    if (!asset || asset.kind === "demo") {
      toast("예시 소재는 실제 파일이 없어 렌더에 쓰지 않습니다 — ‘소재 올리기’로 영상·사진을 올려 주세요.", { tone: "wait" });
      return;
    }
    const scene = sceneById(state.selectedSceneId) || state.scenes[0];
    if (!scene) {
      toast("소재를 붙일 컷이 없습니다.", { tone: "wait" });
      return;
    }
    // 렌더러(clip_kenburns 등)가 바로 읽을 수 있게 실제 파일 경로를 넣는다.
    const value = asset.asset_path || asset.path || asset.url;
    if (!scene.asset || typeof scene.asset !== "object") scene.asset = {};
    scene.asset[state.lang] = value;
    if (state.online) {
      try {
        const data = await api(`/api/projects/${state.project.id}/scenes/${encodeURIComponent(scene.id)}`, {
          method: "PUT",
          body: { asset: { [state.lang]: value } },
        });
        if (data && data.project) state.project = data.project;
        if (data && data.scene) scene.asset = data.scene.asset || scene.asset;
        setSaved("저장됨", "ok");
      } catch (err) {
        setSaved("저장 실패", "wait");
        toast(`소재 연결 저장 실패: ${err.message}`, { tone: "danger" });
        return;
      }
    }
    await markAssetUsed(asset);
    toast(`${scene.id} 컷에 ‘${asset.label}’ 소재를 붙였습니다.`, { tone: "ok" });
    refreshPreview();
  }

  async function markAssetUsed(asset) {
    if (!state.project) return;
    if (state.online && asset.kind !== "demo") {
      try {
        const ref = asset.path ? { path: asset.path, label: asset.label } : { url: asset.url, label: asset.label };
        await api(`/api/projects/${state.project.id}/assets/used`, {
          method: "POST",
          body: { assets: [ref], source: asset.source, scene_id: state.selectedSceneId },
        });
      } catch (err) {
        toast(`사용 기록 실패: ${err.message}`, { tone: "danger" });
        return;
      }
    } else if (!DEMO_USED.includes(`url:${asset.url}`)) {
      DEMO_USED.push(`url:${asset.url}`);
    }
    await loadAssets();
  }

  /* 파일 고르기 -> 편의 assets/ 폴더로 업로드(본문 = 파일 바이트, multipart 불필요) */
  async function uploadAssets(files) {
    const list = Array.from(files || []);
    if (!list.length) return;
    if (!state.online || !state.project) {
      toast("데모 모드에서는 올릴 수 없습니다 — 서버에 연결하면 편의 assets/ 폴더에 저장됩니다.", { tone: "wait" });
      return;
    }
    setSaved("소재 올리는 중…", "info");
    let uploaded = 0;
    for (const file of list) {
      try {
        const res = await fetch(`${state.apiBase}/api/projects/${state.project.id}/assets/${encodeURIComponent(file.name)}`, {
          method: "POST",
          headers: { "Content-Type": file.type || "application/octet-stream" },
          body: file,
        });
        if (!res.ok) {
          let detail = `HTTP ${res.status}`;
          try {
            const data = await res.json();
            detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
          } catch (err) {
            /* 본문이 JSON 이 아니면 상태 코드만 */
          }
          toast(`${file.name}: ${detail}`, { tone: "danger" });
          continue;
        }
        uploaded += 1;
      } catch (err) {
        toast(`${file.name}: ${err.message}`, { tone: "danger" });
      }
    }
    setSaved(uploaded ? "저장됨" : "저장 실패", uploaded ? "ok" : "wait");
    if (uploaded) toast(`소재 ${uploaded}개를 편의 assets/ 폴더에 올렸습니다.`, { tone: "ok" });
    await loadAssets();
  }

  /* ── ③ 대본·음성 ───────────────────────────────────────────────────── */
  function renderScript() {
    els.sceneSelect.innerHTML = state.scenes
      .map(
        (s, i) =>
          `<option value="${esc(s.id)}"${s.id === state.selectedSceneId ? " selected" : ""}>${String(i + 1).padStart(2, "0")} · ${esc(
            tr(s.heading) || s.id
          )}</option>`
      )
      .join("");
    renderLines();
    renderHooks();
    renderTiming();
    els.hookTone.textContent = (currentProfile() || {}).planner_tone || "epic_story";
    // 처음 들어오면 후보를 한 번 만들어 둔다(빈 카드 대신 바로 고를 수 있게).
    if (state.project && !state.hooks.length && !state.hooksLoading) refreshHooks();
  }

  function sceneById(id) {
    return state.scenes.find((s) => s.id === id);
  }

  function linesFor(id) {
    if (!state.lines[id]) state.lines[id] = splitSentences(tr(sceneById(id)?.narration));
    return state.lines[id];
  }

  function renderLines() {
    const id = state.selectedSceneId;
    const lines = linesFor(id);
    const base = state.linesBase[id] || [];
    els.lineList.innerHTML = lines
      .map((text, i) => {
        const changed = base[i] !== text;
        return `<li class="line ${changed ? "is-changed" : ""}" data-index="${i}">
          <span class="line-no">${String(i + 1).padStart(2, "0")}</span>
          <input class="line-input" type="text" value="${esc(text)}" data-index="${i}" aria-label="문장 ${i + 1}">
          <span class="line-dur">${fmtSec(estimateDuration(text))}</span>
          <span class="line-tools">
            <button type="button" data-act="play" data-index="${i}" title="이 문장부터 프리뷰" aria-label="문장 ${i + 1}부터 프리뷰">${icon("play")}</button>
            <button type="button" data-act="del" data-index="${i}" title="문장 삭제" aria-label="문장 ${i + 1} 삭제">${icon("trash")}</button>
          </span>
        </li>`;
      })
      .join("");
    if (!lines.length) {
      els.lineList.innerHTML = `<li class="line"><span class="line-no">—</span><span class="hint">문장이 없습니다. 아래 ‘+ 문장’으로 추가하세요.</span></li>`;
    }
    const chars = lines.join("").replace(/\s+/g, "").length;
    els.lineChars.textContent = `${chars}자 · ${lines.length}문장`;
    updateResynthCount();
  }

  function updateResynthCount() {
    const changed = countChangedLines();
    els.resynthCount.textContent = String(changed);
    els.btnResynth.disabled = changed === 0 || !state.project;
    els.btnResynth.title = changed ? `바뀐 문장 ${changed}개만 다시 합성` : "바뀐 문장이 없습니다";
  }

  function countChangedLines() {
    let count = 0;
    Object.keys(state.lines).forEach((id) => {
      const base = state.linesBase[id] || [];
      const now = state.lines[id] || [];
      const max = Math.max(base.length, now.length);
      for (let i = 0; i < max; i += 1) {
        if ((base[i] || "") !== (now[i] || "")) count += 1;
      }
    });
    return count;
  }

  function sentencesPayload() {
    const payload = {};
    state.scenes.forEach((scene) => {
      payload[scene.id] = (state.lines[scene.id] || []).map((line) => line.trim()).filter(Boolean);
    });
    return payload;
  }

  /* ── ③ 문장 편집 → 대본 저장(디바운스) ─────────────────────────────────
     편집한 문장을 scenes[].narration 에 저장한다. 이래야 새로고침(또는 다른 기기)에서도 남고,
     렌더도 사람이 나눈 문장을 그대로 쓴다(렌더 요청의 sentences·sentences_lang). */
  const NARRATION_SAVE_DELAY_MS = 700;
  let narrationTimer = null;
  let narrationPending = null;

  function sceneTextFromLines(sceneId) {
    return (linesFor(sceneId) || [])
      .map((line) => String(line || "").trim())
      .filter(Boolean)
      .join(" ");
  }

  function scheduleNarrationSave(sceneId) {
    if (!state.project) return;
    narrationPending = sceneId || state.selectedSceneId;
    if (narrationTimer) clearTimeout(narrationTimer);
    setSaved("저장 중…", "info");
    narrationTimer = setTimeout(() => {
      narrationTimer = null;
      flushNarrationSave();
    }, NARRATION_SAVE_DELAY_MS);
  }

  async function flushNarrationSave() {
    if (narrationTimer) {
      clearTimeout(narrationTimer);
      narrationTimer = null;
    }
    const sceneId = narrationPending;
    narrationPending = null;
    if (!sceneId || !state.project) return null;
    const scene = sceneById(sceneId);
    if (!scene) return null;
    const text = sceneTextFromLines(sceneId);
    if (!text) {
      // 빈 씬 문장은 대본 규격상 저장할 수 없다(서버가 400). 적어도 상태를 숨기지 않는다.
      setSaved("저장 실패 · 빈 문장", "wait");
      return null;
    }
    if (state.online) {
      try {
        // 씬 하나만 보내 다른 씬의 동시 편집을 덮지 않는다(서버가 언어 단위로 병합).
        const data = await api(`/api/projects/${state.project.id}/scenes/${encodeURIComponent(sceneId)}`, {
          method: "PUT",
          body: { narration: { [state.lang]: text } },
        });
        if (data && data.project) state.project = data.project;
        if (data && data.scene) scene.narration = data.scene.narration;
        setSaved("저장됨", "ok");
        return data;
      } catch (err) {
        setSaved("저장 실패", "wait");
        toast(`대본 저장 실패: ${err.message}`, { tone: "danger" });
        return null;
      }
    }
    if (!scene.narration || typeof scene.narration !== "object") scene.narration = {};
    scene.narration[state.lang] = text;
    setSaved("데모 · 메모리에 저장", "wait");
    return scene;
  }

  function renderHooks() {
    if (!state.hooks.length) {
      els.hookRow.innerHTML = `<div class="empty" style="grid-column:1/-1">${icon("spark")}<div><b>후킹 후보를 아직 만들지 않았습니다</b><p>오른쪽 새로고침으로 주제에서 3개를 만듭니다.</p></div></div>`;
      return;
    }
    const first = (linesFor(state.selectedSceneId)[0] || "").trim();
    els.hookRow.innerHTML = state.hooks
      .map(
        (chip, i) => `<button class="hook-chip" type="button" data-index="${i}" aria-pressed="${String(
          state.hookApplied === i || (first && chip.text === first)
        )}">
          <span class="hook-tone"><i aria-hidden="true"></i>${esc(chip.pattern || chip.tone || "후보")}</span>
          <span class="hook-text">${esc(chip.text)}</span>
          <span class="hook-reason">${esc(chip.reason || "")}</span>
        </button>`
      )
      .join("");
  }

  async function refreshHooks() {
    if (!state.project || state.hooksLoading) return;
    const topic = state.draft.topic || state.titleText;
    state.hooksLoading = true;
    els.btnHookRefresh.disabled = true;
    try {
      if (state.online) {
        const data = await api(`/api/projects/${state.project.id}/hook-chips`, {
          method: "POST",
          body: { topic, profile: state.episode.profile, count: 3, lang: state.lang },
        });
        state.hooks = data.chips || [];
      } else {
        state.hooks = demoHooks(topic, (currentProfile() || {}).planner_tone);
      }
      if (!state.hooks.length) toast("후보가 비었습니다 — 주제를 조금 더 적어 주세요.", { tone: "wait" });
    } catch (err) {
      toast(`후킹 칩 실패: ${err.message}`, { tone: "danger" });
    } finally {
      state.hooksLoading = false;
      els.btnHookRefresh.disabled = false;
      renderHooks();
    }
  }

  function demoHooks(topic, tone) {
    const t = (topic || "이 이야기").trim();
    if (String(tone).indexOf("promo") >= 0) {
      return [
        { pattern: "후기 예고", text: `${t}, 2주 써보고 남은 솔직한 후기입니다.`, reason: "광고가 아니라 후기라고 먼저 밝혀 신뢰를 법니다.", tone, source: "rule" },
        { pattern: "손해 경고", text: `${t} 사기 전에 이 3가지만 확인하세요.`, reason: "구매 직전의 손실 회피를 건드립니다.", tone, source: "rule" },
        { pattern: "변화 제시", text: `이거 하나 바꿨더니 ${t} 달라졌습니다.`, reason: "제품이 아니라 '바뀐 결과'를 팝니다.", tone, source: "rule" },
      ];
    }
    return [
      { pattern: "반전 예고", text: `아무도 말하지 않은 ${t}의 진실.`, reason: "첫 3초에 '빠진 이야기'를 약속합니다.", tone, source: "rule" },
      { pattern: "시간 압박", text: `${t}, 30초 안에 정리합니다.`, reason: "끝까지 볼 이유(짧은 약속)를 먼저 줍니다.", tone, source: "rule" },
      { pattern: "상식 뒤집기", text: `당신이 아는 ${t}, 절반만 맞습니다.`, reason: "이미 아는 사람도 멈추게 만드는 반전 예고입니다.", tone, source: "rule" },
    ];
  }

  function applyHook(index) {
    const chip = state.hooks[index];
    if (!chip) return;
    const id = state.selectedSceneId;
    const lines = linesFor(id);
    if (state.hookApplied === index) {
      if (state.hookUndo) {
        state.lines[id] = state.hookUndo;
        state.hookUndo = null;
      }
      state.hookApplied = null;
      toast("첫 문장을 되돌렸습니다.");
    } else {
      state.hookUndo = clone(lines);
      state.lines[id] = [chip.text, ...lines.slice(1)];
      state.hookApplied = index;
      toast("첫 문장을 바꿨습니다. ③ 아래에서 동기화하세요.", { tone: "ok" });
    }
    renderLines();
    renderHooks();
    refreshPreview();
    scheduleNarrationSave(id);  // 바뀐 첫 문장도 대본에 저장한다
  }

  function renderTiming() {
    const timeline = buildTimeline();
    const rows = timeline.items;
    els.ttsTotal.textContent = fmtSec(timeline.total);
    els.tTotal.textContent = fmtClock(timeline.total);
    const meta = state.ttsMeta;
    if (meta) {
      const pads = audioPadding();
      els.ttsStats.textContent = `${meta.scene_count || state.scenes.length}씬 · ${meta.sentence_count || rows.length}문장 · 캐시 ${meta.cached_sentences || 0} · 새 합성 ${meta.synthesized_sentences || 0} · 앞뒤 여백 ${pads.head.toFixed(2)}/${pads.tail.toFixed(2)}s${
        meta.inner === "silent" ? " · inner: silent(오프라인 길이)" : ""
      }`;
    } else {
      els.ttsStats.textContent = "아직 동기화하지 않았습니다 — 예상 길이로 보여 줍니다.";
    }

    els.timingBody.innerHTML = rows
      .map((item, i) => {
        const cached = item.cached;
        return `<tr data-index="${i}" data-scene="${esc(item.sceneId)}" title="누르면 ${fmtSec(Math.max(0, item.start - 0.5))}부터 프리뷰">
          <td>${String(i + 1).padStart(2, "0")}</td>
          <td>${esc(item.text)}</td>
          <td>${item.start.toFixed(2)}</td>
          <td>${item.end.toFixed(2)}</td>
          <td>${item.dur.toFixed(2)}</td>
          <td>${cached == null ? '<span class="cache-badge" data-cached="false">예상</span>' : `<span class="cache-badge" data-cached="${String(cached)}">${cached ? "캐시" : "새 합성"}</span>`}</td>
        </tr>`;
      })
      .join("");
    if (!rows.length) {
      els.timingBody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:var(--ink-3)">문장이 없습니다</td></tr>`;
    }

    els.ttsWarnings.hidden = !(state.tts?.warnings || []).length;
    els.ttsWarnings.textContent = (state.tts?.warnings || []).join(" · ");

    // 타임코드표가 있으면 컷 목록도 갱신(④ 화면을 보고 있을 때만)
    if (state.view === "step" && state.step === 4) renderRender();
    refreshPreview();
    updateSentenceList();
    updateResynthCount();
  }

  function buildTimeline() {
    const syncMap = new Map();
    if (state.tts && Array.isArray(state.tts.scenes)) {
      state.tts.scenes.forEach((scene) => syncMap.set(scene.scene_id, scene));
    }
    const pad = audioPadding();
    const items = [];
    const scenes = [];
    let cursor = 0;
    state.scenes.forEach((scene, sceneIndex) => {
      const start = cursor;
      const lines = linesFor(scene.id);
      const syncScene = syncMap.get(scene.id) || null;
      // 장면마다 head/tail 패딩 — 서버가 준 값(렌더와 같은 식) > 프로필 값
      const head = syncScene && syncScene.head_padding_s != null ? Number(syncScene.head_padding_s) : pad.head;
      const tail = syncScene && syncScene.tail_padding_s != null ? Number(syncScene.tail_padding_s) : pad.tail;
      let lineCursor = start + head;
      lines.forEach((line, i) => {
        const synced = syncScene && syncScene.sentences ? syncScene.sentences[i] : null;
        let item;
        if (synced && String(synced.text).trim() === String(line).trim()) {
          item = {
            sceneId: scene.id,
            sceneIndex,
            index: i,
            text: line,
            start: Number(synced.start_s),
            end: Number(synced.end_s),
            dur: Number(synced.duration_s),
            cached: Boolean(synced.cached),
          };
        } else {
          // 동기화 전에는 같은 규칙(장면 시작 + head 부터 발화)으로 어림한다.
          const dur = estimateDuration(line);
          item = { sceneId: scene.id, sceneIndex, index: i, text: line, start: lineCursor, end: lineCursor + dur, dur, cached: null };
        }
        items.push(item);
        lineCursor = Math.max(lineCursor, item.end);
      });
      const hint = Number(scene.duration_hint_s || 0);
      // 컷 길이 = head + 발화 + tail (힌트가 더 길면 힌트) — 실제 렌더와 같은 식
      const renderDuration = syncScene && syncScene.render_duration_s != null
        ? Math.max(Number(syncScene.render_duration_s), lineCursor - start)
        : Math.max(lineCursor - start + tail, hint);
      const end = start + renderDuration;
      scenes.push({ id: scene.id, index: sceneIndex, start, end, duration: renderDuration, head, tail, hint });
      cursor = end;
    });
    return { items, scenes, total: cursor };
  }

  /* 장면 앞뒤 여백 — 서버(tts-sync) 값 > 프로필 값 > 기본값 순으로 고른다. */
  function audioPadding() {
    const tts = state.tts || {};
    const profileAudio = (currentProfile() || {}).audio || {};
    const headRaw = tts.head_padding_s != null ? tts.head_padding_s : profileAudio.head_padding_s;
    const tailRaw = tts.tail_padding_s != null ? tts.tail_padding_s : profileAudio.tail_padding_s;
    const head = Number(headRaw != null ? headRaw : 0.25);
    const tail = Number(tailRaw != null ? tailRaw : 0.5);
    return { head: Number.isFinite(head) ? Math.max(0, head) : 0, tail: Number.isFinite(tail) ? Math.max(0, tail) : 0 };
  }

  /* 문장이 많으면 tts-sync 를 잡으로 돌린다(HTTP 응답이 길어지는 문제, P2-5).
     잡 큐 경로와 동기 경로는 같은 결과 모양을 돌려주므로 아래 처리는 하나다. */
  const TTS_JOB_THRESHOLD = 16;

  async function waitTtsJob(id, pollUrl) {
    for (let tries = 0; tries < 180; tries += 1) {
      await sleep(1000);
      const job = await api(pollUrl || `/api/jobs/${encodeURIComponent(id)}`);
      if (job.status === "succeeded") return job.result || {};
      if (job.status === "failed" || job.status === "cancelled" || job.status === "unavailable") {
        const error = new Error(job.error || job.message || "tts-sync 잡이 끝나지 않았습니다.");
        error.jobStatus = job.status;
        throw error;
      }
      setSaved(`합성 중… ${job.progress || 0}%`, "info");
    }
    throw new Error("tts-sync 잡이 시간 안에 끝나지 않았습니다. 잠시 뒤 다시 시도해 주세요.");
  }

  async function postTtsSync(payload, useJob) {
    const base = `/api/projects/${state.project.id}/tts-sync`;
    if (!useJob) return api(base, { method: "POST", body: payload });
    const accepted = await api(`${base}/jobs`, { method: "POST", body: payload });
    return waitTtsJob(accepted.job_id, accepted.poll_url);
  }

  async function runTtsSync(payload, useJob) {
    try {
      return await postTtsSync(payload, useJob);
    } catch (err) {
      const engineMissing =
        err.status === 502 || err.status === 503 || /엔진|engine|설치|연결/.test(String(err.message || ""));
      if (!engineMissing) throw err;
      const data = await postTtsSync({ ...payload, inner: "silent" }, useJob);
      data.inner_provider = data.inner_provider || "silent";
      toast("TTS 엔진이 없어 silent(오프라인 길이)로 동기화했습니다.", { tone: "wait" });
      return data;
    }
  }

  async function syncTts(opts) {
    const o = opts || {};
    if (!state.project) {
      toast("편을 먼저 열어 주세요.", { tone: "wait" });
      return;
    }
    await flushNarrationSave();  // 편집한 문장을 먼저 대본에 남긴다
    const payload = { sentences: sentencesPayload(), lang: state.lang, force: Boolean(o.force) };
    const sentenceCount = Object.values(payload.sentences || {}).reduce(
      (count, list) => count + (Array.isArray(list) ? list.length : 0),
      0
    );
    els.btnSync.disabled = true;
    els.btnResynth.disabled = true;
    setSaved("합성 중…", "info");
    try {
      if (state.online) {
        const data = await runTtsSync(payload, sentenceCount >= TTS_JOB_THRESHOLD);
        state.tts = data;
        state.ttsMeta = {
          inner: data.inner_provider,
          scene_count: (data.scenes || []).length,
          sentence_count: data.sentence_count,
          cached_sentences: data.cached_sentences,
          synthesized_sentences: data.synthesized_sentences,
        };
      } else {
        state.tts = demoSync(Boolean(o.force));
        state.ttsMeta = {
          inner: "demo",
          scene_count: state.tts.scenes.length,
          sentence_count: state.tts.sentence_count,
          cached_sentences: state.tts.cached_sentences,
          synthesized_sentences: state.tts.synthesized_sentences,
        };
        toast("데모 · 문장별 캐시를 흉내 내 길이를 계산했습니다.", { tone: "wait" });
      }
      // 같은 문장은 다시 '바뀐 문장'이 아니다
      state.linesBase = clone(state.lines);
      renderTiming();
      renderLines();
      setSaved("타임코드 저장됨", "ok");
      const fresh = state.ttsMeta ? state.ttsMeta.synthesized_sentences : 0;
      toast(fresh ? `새 문장 ${fresh}개를 합성했습니다.` : "바뀐 문장이 없어 캐시를 그대로 썼습니다.", {
        tone: fresh ? "ok" : "info",
      });
    } catch (err) {
      setSaved("합성 실패", "wait");
      toast(`타임코드 동기화 실패: ${err.message}`, { tone: "danger" });
    } finally {
      els.btnSync.disabled = false;
      updateResynthCount();
    }
  }

  function demoSync(force) {
    const prev = new Map();
    if (state.tts && Array.isArray(state.tts.sentences)) {
      state.tts.sentences.forEach((item) => prev.set(item.text.trim(), true));
    }
    const pad = audioPadding();
    const scenes = [];
    const sentences = [];
    let cursor = 0;
    state.scenes.forEach((scene, sceneIndex) => {
      const start = cursor;
      let lineCursor = start + pad.head;
      const rows = linesFor(scene.id).map((text, i) => {
        const dur = Number(estimateDuration(text).toFixed(2));
        const cached = !force && prev.has(text.trim());
        const item = {
          index: i + 1,
          text,
          start_s: Number(lineCursor.toFixed(2)),
          end_s: Number((lineCursor + dur).toFixed(2)),
          duration_s: dur,
          cached,
          scene_id: scene.id,
        };
        lineCursor = item.end_s;
        sentences.push(item);
        return item;
      });
      // 렌더와 같은 식: head + 발화 + tail, 힌트가 더 길면 힌트
      const renderDuration = Number(Math.max(lineCursor - start + pad.tail, Number(scene.duration_hint_s || 0)).toFixed(2));
      const end = Number((start + renderDuration).toFixed(2));
      cursor = end;
      scenes.push({
        scene_id: scene.id,
        index: sceneIndex + 1,
        text: rows.map((r) => r.text).join(" "),
        start_s: start,
        end_s: end,
        duration_s: Number((lineCursor - start).toFixed(2)),
        render_duration_s: renderDuration,
        effective_duration_s: renderDuration,
        head_padding_s: pad.head,
        tail_padding_s: pad.tail,
        hint_duration_s: scene.duration_hint_s || null,
        cached_sentences: rows.filter((r) => r.cached).length,
        synthesized_sentences: rows.filter((r) => !r.cached).length,
        sentences: rows,
      });
    });
    return {
      lang: state.lang,
      profile: state.episode.profile,
      provider: "cached_sentence",
      inner_provider: "demo",
      speed: (currentProfile() || {}).tts_default_speed || 1,
      total_duration_s: Number(cursor.toFixed(2)),
      head_padding_s: pad.head,
      tail_padding_s: pad.tail,
      sentence_count: sentences.length,
      cached_sentences: sentences.filter((s) => s.cached).length,
      synthesized_sentences: sentences.filter((s) => !s.cached).length,
      scenes,
      sentences,
      warnings: [],
    };
  }

  function jumpToSentence(item) {
    if (!item) return;
    const target = Math.max(0, Number(item.start) - 0.5);
    state.time = target;
    state.playing = true;
    els.btnPlay.innerHTML = icon("pause");
    els.btnPlay.setAttribute("aria-label", "일시정지");
    refreshPreview();
    startClock();
  }

  /* ── ④ 자동편집 ────────────────────────────────────────────────────── */
  function renderRender() {
    const timeline = buildTimeline();
    els.cutTotal.textContent = fmtSec(timeline.total);
    els.cutList.innerHTML = state.scenes
      .map((scene, i) => {
        const cut = timeline.scenes.find((c) => c.id === scene.id) || { duration: 0 };
        const art = window.StudioArt.svg(scene, { lang: state.lang, profile: state.episode.profile });
        return `<li class="cut-row" data-scene="${esc(scene.id)}">
          <span class="line-no">${String(i + 1).padStart(2, "0")}</span>
          <span class="cut-thumb">${art}</span>
          <span><b>${esc(tr(scene.heading) || scene.id)}</b><small>${esc(tr(scene.narration)).slice(0, 42)}…</small></span>
          <input type="number" min="0.5" step="0.5" value="${Number(cut.duration).toFixed(1)}" data-scene="${esc(scene.id)}" aria-label="${esc(
            tr(scene.heading) || scene.id
          )} 컷 길이(초)">
        </li>`;
      })
      .join("");
    $$("#renderMode button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === state.renderMode)));
    els.swStills.setAttribute("aria-checked", String(state.stillsOnly));
    renderJobs();
  }

  async function runRender(target) {
    if (!state.project) {
      toast("편을 먼저 열어 주세요.", { tone: "wait" });
      return;
    }
    await flushNarrationSave();  // 렌더에 쓰일 문장을 먼저 저장한다
    const dryRun = target === "export" ? els.swDryRun.getAttribute("aria-checked") === "true" : state.renderMode === "dry_run";
    const payload = {
      profile: state.episode.profile,
      langs: target === "export" ? [els.s6Lang.value || state.lang] : [state.lang],
      dry_run: dryRun,
      stills_only: target === "render" ? state.stillsOnly : false,
      bgm: target === "export" ? els.s6Bgm.value.trim() || null : els.renderBgm.value.trim() || null,
      // mode 는 렌더 경로(auto|pipeline|mock)다. 드라이런은 dry_run 플래그로 보낸다.
      mode: "auto",
      // 3단계 프리뷰에서 끌어 옮긴 자막 위치·원어 자막 블러를 실제 렌더에 넘기고 서버에도 저장한다.
      subtitle_y: Number(state.subtitleY),
      blur_original_subtitles: Boolean(state.blur),
      // 사람이 나눈 문장 — 대본 narration 대신 이 문장으로 합성·자막한다(있는 언어에만 적용).
      sentences: sentencesPayload(),
      sentences_lang: state.lang,
    };
    if (state.blurBox) payload.blur_box = state.blurBox;
    const button = target === "export" ? els.btnExport : els.btnRender;
    button.disabled = true;
    try {
      if (state.online) {
        const job = await api(`/api/projects/${state.project.id}/render`, { method: "POST", body: payload });
        state.layoutSource = "프로젝트 저장값";
        els.subYSource.textContent = state.layoutSource;
        toast(`렌더 잡 ${job.job_id} 을 등록했습니다. 자막 위치는 편에 저장됐습니다.`, { tone: "ok" });
        await loadJobs();
        pollJob(job.job_id);
      } else {
        const job = {
          job_id: `demo-${Math.random().toString(36).slice(2, 8)}`,
          project_id: state.project.id,
          status: "running",
          progress: 0,
          mode: payload.mode,
          langs: payload.langs,
          created_at: new Date().toISOString(),
        };
        state.jobs.unshift(job);
        renderJobs();
        demoProgress(job);
        toast("데모 렌더를 흉내 냅니다 — 실제 인코딩은 하지 않습니다.", { tone: "wait" });
      }
    } catch (err) {
      toast(`렌더 실패: ${err.message}`, { tone: "danger" });
    } finally {
      button.disabled = false;
    }
  }

  function demoProgress(job) {
    let p = 0;
    const timer = setInterval(() => {
      p = Math.min(100, p + 11 + Math.random() * 9);
      job.progress = Math.round(p);
      job.status = p >= 100 ? "done" : "running";
      job.output_path = p >= 100 ? `output/output_${(job.langs || ["ko"])[0]}.mp4` : null;
      renderJobs();
      if (p >= 100) clearInterval(timer);
    }, 420);
  }

  async function loadJobs() {
    if (!state.project) return;
    if (state.online) {
      try {
        const data = await api(`/api/jobs?project_id=${encodeURIComponent(state.project.id)}&limit=6&kind=render`);
        state.jobs = data.jobs || [];
      } catch (err) {
        /* 잡 목록은 없어도 화면이 돈다 */
      }
    }
    renderJobs();
  }

  async function pollJob(id) {
    let tries = 0;
    while (tries < 120) {
      tries += 1;
      await sleep(1200);
      try {
        const job = await api(`/api/jobs/${id}`);
        const index = state.jobs.findIndex((j) => j.job_id === id);
        if (index >= 0) state.jobs[index] = job;
        else state.jobs.unshift(job);
        renderJobs();
        if (jobStateOf(job).terminal) break;
      } catch (err) {
        break;
      }
    }
  }

  const JOB_STATE = {
    queued: { label: "대기", tone: "wait", terminal: false },
    running: { label: "진행", tone: "info", terminal: false },
    succeeded: { label: "완료", tone: "ok", terminal: true },
    failed: { label: "실패", tone: "danger", terminal: true },
    unavailable: { label: "엔진 없음", tone: "wait", terminal: true },
    cancelled: { label: "취소됨", tone: "wait", terminal: true },
    done: { label: "완료", tone: "ok", terminal: true },
  };

  function jobStateOf(job) {
    return JOB_STATE[job.status] || JOB_STATE.running;
  }

  function renderJobs() {
    const html = state.jobs.length
      ? state.jobs
          .map((job) => {
            const meta = jobStateOf(job);
            const pct = meta.label === "완료" ? 100 : Number(job.progress || 0);
            const output = (job.outputs || [])[0];
            const outputPath = output && (output.path || output.output_path);
            const tail = outputPath ? String(outputPath).split("/").slice(-2).join("/") : "";
            const detail = output && output.dry_run ? job.message || "드라이런" : tail || job.message || job.mode || "";
            return `<div class="job" data-status="${esc(job.status || "running")}">
              <i class="dot dot--${meta.tone}" aria-hidden="true"></i>
              <span><b>${esc(job.job_id)}</b><small>${esc(detail)}</small></span>
              <span class="job-pct">${meta.label === "진행" || meta.label === "대기" ? pct + "%" : meta.label}</span>
              <span class="job-bar"><i style="width:${pct}%"></i></span>
            </div>`;
          })
          .join("")
      : `<p class="hint">아직 렌더 잡이 없습니다.</p>`;
    els.jobList.innerHTML = html;
    els.exportJobList.innerHTML = html;
  }

  /* ── ⑤ 썸네일·제목 ─────────────────────────────────────────────────── */
  function renderThumbStep() {
    els.s5TitleKo.value = tr(state.project?.title, "ko") || state.titleText || "";
    els.s5TitleEn.value = tr(state.project?.title, "en") || "";
    $$("#s5TitleLines button").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.lines) === state.titleLines)));
    els.s5ThumbScene.innerHTML = state.scenes
      .map((s, i) => `<option value="${esc(s.id)}"${s.id === state.thumbSceneId ? " selected" : ""}>${String(i + 1).padStart(2, "0")} · ${esc(tr(s.heading) || s.id)}</option>`)
      .join("");
    renderThumbPreview();
  }

  function renderThumbPreview() {
    const scene = sceneById(state.thumbSceneId) || state.scenes[0];
    if (!scene) {
      els.thumbPreview.innerHTML = "";
      return;
    }
    const art = window.StudioArt.svg(scene, { lang: state.lang, profile: state.episode.profile });
    els.thumbPreview.dataset.tone = isPromo() ? "light" : "dark";
    els.thumbPreview.innerHTML = `${art}<div class="thumb-title" data-lines="${state.titleLines}">${esc(state.titleText || tr(state.project?.title))}</div>`;
  }

  async function saveTitle() {
    if (!state.project) return;
    const ko = els.s5TitleKo.value.trim();
    const en = els.s5TitleEn.value.trim();
    const title = { ko };
    if (en) title.en = en;
    state.titleText = ko || en || state.titleText;
    await saveProject({ title, meta: { studio: { top_title_lines: state.titleLines, thumbnail_scene: state.thumbSceneId } } });
    toast("제목과 썸네일을 저장했습니다.", { tone: "ok" });
    renderTop();
    renderThumbPreview();
    refreshPreview();
  }

  /* ── ⑥ 내보내기 ────────────────────────────────────────────────────── */
  function renderExport() {
    const langs = Array.from(new Set([state.lang, ...(state.project?.languages || []), ...((currentProfile() || {}).languages || [])]));
    els.s6Lang.innerHTML = langs
      .map((lang) => `<option value="${esc(lang)}"${lang === state.lang ? " selected" : ""}>${esc(LANG_LABEL[lang] || lang)}</option>`)
      .join("");
    els.swDryRun.setAttribute("aria-checked", String(state.renderMode === "dry_run"));
    const profile = currentProfile() || {};
    const layout = profile.layout || {};
    const size = profile.size || [1080, 1920];
    els.specList.innerHTML = [
      ["해상도", `${size[0]} × ${size[1]}`],
      ["렌더러", profile.visual_renderer || "—"],
      ["자막 위치", Number(layout.subtitle_y != null ? layout.subtitle_y : 0.46).toFixed(2)],
      ["원어 블러", layout.blur_original_subtitles ? "켬" : "끔"],
      ["프레임", "30 fps"],
      ["파일", `output_${els.s6Lang.value || state.lang}.mp4`],
    ]
      .map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`)
      .join("");
    renderJobs();
  }

  async function markDone() {
    if (!state.project) return;
    await saveEpisode({ status: "done", step: 6, blocked_reason: "" });
    toast("편을 완료로 표시했습니다.", { tone: "ok" });
    state.episode.status = "done";
    renderAll();
    await fetchProjects();
  }

  /* ── 우측 9:16 프리뷰 ──────────────────────────────────────────────── */
  /* 9:16 프레임을 남는 영역에 정확히 맞춘다(폭·높이 어느 쪽이 먼저 걸려도 비율 유지). */
  let stageFitKey = "";

  function fitStage(force) {
    if (!els.stageWrap || !els.stage) return;
    const width = els.stageWrap.clientWidth;
    const height = els.stageWrap.clientHeight;
    if (!width || !height) return;
    const key = `${width}x${height}`;
    if (!force && key === stageFitKey) return;
    stageFitKey = key;
    const box = Math.min(width, (height * 9) / 16);
    els.stage.style.width = `${Math.floor(box)}px`;
    els.stage.style.height = `${Math.floor((box * 16) / 9)}px`;
  }

  function refreshPreview() {
    fitStage();
    if (!els.stage) return;
    const timeline = buildTimeline();
    if (!timeline.items.length) {
      const fallback = (DEMO_PROJECTS[0] && DEMO_PROJECTS[0].scenes[0]) || { id: "preview", heading: "미리보기" };
      const artKey = `home:${fallback.id}`;
      if (!state.project) {
        if (els.stageArt.dataset.key !== artKey) {
          els.stageArt.dataset.key = artKey;
          els.stageArt.innerHTML = window.StudioArt.svg(fallback, { lang: "ko", profile: "myth_papercraft" });
        }
        els.subtitleText.textContent = "편을 고르면 여기에 9:16 프리뷰가 나옵니다.";
        els.previewScene.textContent = "편을 선택하세요";
      } else {
        els.stageArt.innerHTML = "";
        els.subtitleText.textContent = "대본이 비었습니다 — ③에서 문장을 추가하세요.";
        els.previewScene.textContent = "—";
      }
      els.scrubFill.style.width = "0%";
      updateSentenceList();
      return;
    }
    const t = clamp(state.time, 0, Math.max(0.01, timeline.total));
    let item = null;
    for (const row of timeline.items) {
      if (t >= row.start && t < row.end) {
        item = row;
        break;
      }
    }
    if (!item) {
      // 시간이 첫 문장 전이거나 끝을 넘으면 가까운 쪽을 보여 준다
      item = t < timeline.items[0].start ? timeline.items[0] : timeline.items[timeline.items.length - 1];
    }
    const scene = sceneById(item.sceneId) || state.scenes[0];
    if (scene) {
      const variant = state.variants[scene.id] || 1;
      const artKey = `${scene.id}:${variant}:${state.episode.profile}`;
      if (els.stageArt.dataset.key !== artKey) {
        els.stageArt.dataset.key = artKey;
        els.stageArt.innerHTML = window.StudioArt.svg(scene, { lang: state.lang, profile: state.episode.profile, variant });
      }
      const sceneIndex = state.scenes.findIndex((s) => s.id === scene.id) + 1;
      els.previewScene.textContent = `${String(sceneIndex).padStart(2, "0")} · ${tr(scene.heading) || scene.id}`;
    }
    els.subtitleText.textContent = item.text;
    els.stage.style.setProperty("--sub-y", `${(state.subtitleY * 100).toFixed(2)}%`);
    if (els.subY.value !== String(state.subtitleY)) {
      els.subY.value = String(state.subtitleY);
      els.subYVal.textContent = state.subtitleY.toFixed(2);
      els.subY.style.setProperty("--fill", `${state.subtitleY * 100}%`);
    }

    const promo = isPromo();
    const blurOn = promo && state.blur;
    const box = state.blurBox || { x: 0, y: 0.74, width: 1, height: 0.18 };
    els.stage.style.setProperty("--blur-x", `${(Number(box.x || 0) * 100).toFixed(2)}%`);
    els.stage.style.setProperty("--blur-y", `${(Number(box.y != null ? box.y : 0.74) * 100).toFixed(2)}%`);
    els.stage.style.setProperty("--blur-w", `${(Number(box.width != null ? box.width : 1) * 100).toFixed(2)}%`);
    els.stage.style.setProperty("--blur-h", `${(Number(box.height != null ? box.height : 0.18) * 100).toFixed(2)}%`);
    els.stage.dataset.blur = String(Boolean(blurOn));
    els.stage.dataset.tone = promo ? "light" : "dark";
    els.blurBox.hidden = !blurOn;
    [els.swBlurRail, els.swBlurSide].forEach((sw) => {
      sw.setAttribute("aria-checked", String(Boolean(blurOn)));
      sw.disabled = !promo;
      sw.title = promo ? "원어 자막 블러 영역 표시" : "product_promo 프로필에서 쓸 수 있습니다";
    });
    els.blurNote.textContent = promo
      ? (blurOn ? "소재에 박힌 원어 자막 영역을 렌더에서 가립니다" : "끄면 원어 자막이 그대로 남습니다")
      : "product_promo 프로필에서 사용";

    const lines = tr(state.titleText || state.project?.title || "", state.lang);
    els.stageTitle.hidden = !lines || state.titleLines === 0;
    els.stageTitle.textContent = lines;
    els.stageTitle.dataset.lines = String(state.titleLines || 2);

    els.tNow.textContent = fmtClock(t);
    els.tTotal.textContent = fmtClock(timeline.total);
    els.scrubFill.style.width = `${(t / Math.max(0.01, timeline.total)) * 100}%`;
    els.scrub.setAttribute("aria-valuemax", String(Math.round(timeline.total)));
    els.scrub.setAttribute("aria-valuenow", String(Math.round(t)));
    updateSentenceList(item);
  }

  let sentenceSignature = "";

  function updateSentenceList(currentItem) {
    const timeline = buildTimeline();
    if (!timeline.items.length) {
      sentenceSignature = "";
      els.sentenceList.innerHTML = `<li class="sentence-empty">문장이 없습니다</li>`;
      els.ttsTotal.textContent = "0.0s";
      return;
    }
    els.ttsTotal.textContent = fmtSec(timeline.total);
    const signature = timeline.items.map((item) => `${item.start}|${item.end}|${item.cached}|${item.text}`).join("\u0001");
    if (signature !== sentenceSignature) {
      sentenceSignature = signature;
      els.sentenceList.innerHTML = timeline.items
        .map(
          (item, i) => `<li><button class="sentence-item" type="button" data-index="${i}">
            <span class="s-no">${String(i + 1).padStart(2, "0")}</span>
            <span class="s-text">${esc(item.text)}</span>
            <span class="s-time">${item.start.toFixed(1)}s${item.cached == null ? "" : `<i class="s-cache" data-cached="${String(item.cached)}" title="${item.cached ? "캐시" : "새 합성"}"></i>`}</span>
          </button></li>`
        )
        .join("");
    }
    const current = currentItem || timeline.items.find((row) => state.time >= row.start && state.time < row.end);
    const currentIndex = current ? timeline.items.findIndex((row) => row.start === current.start && row.sceneId === current.sceneId) : -1;
    $$(".sentence-item", els.sentenceList).forEach((btn, i) => {
      btn.classList.toggle("is-current", i === currentIndex);
    });
  }

  function setSubtitleY(value, opts) {
    state.subtitleY = clamp(Number(value) || 0, 0, 1);
    els.stage.style.setProperty("--sub-y", `${(state.subtitleY * 100).toFixed(2)}%`);
    els.subYVal.textContent = state.subtitleY.toFixed(2);
    els.subY.value = String(state.subtitleY);
    els.subY.style.setProperty("--fill", `${state.subtitleY * 100}%`);
    els.subYSource.textContent = opts && opts.manual ? "직접 조정" : state.layoutSource || "프로필 기본값";
  }

  function startClock() {
    if (state.playing) return;
    state.playing = true;
    state.lastFrame = performance.now();
    const step = (now) => {
      if (!state.playing) return;
      const dt = Math.min(0.12, (now - state.lastFrame) / 1000);
      state.lastFrame = now;
      state.time += dt;
      const timeline = buildTimeline();
      if (state.time >= timeline.total) {
        state.time = timeline.total;
        state.playing = false;
        els.btnPlay.innerHTML = icon("play");
        els.btnPlay.setAttribute("aria-label", "재생");
        refreshPreview();
        return;
      }
      refreshPreview();
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  function stopClock() {
    state.playing = false;
    els.btnPlay.innerHTML = icon("play");
    els.btnPlay.setAttribute("aria-label", "재생");
  }

  /* ── 전체 그리기 ───────────────────────────────────────────────────── */
  function renderAll() {
    renderSidebar();
    renderTop();
    renderHome();
    renderStep();
    renderStepContent();
    refreshPreview();
  }

  /* ── 대화상자 ──────────────────────────────────────────────────────── */
  function openDialog(name) {
    const dialog = name === "json" ? els.jsonDialog : els.profileDialog;
    const scrim = name === "json" ? els.jsonScrim : els.profileScrim;
    dialog.hidden = false;
    dialog.dataset.open = "true";
    scrim.hidden = false;
    if (name === "json") {
      const sample = {};
      state.scenes.slice(0, 2).forEach((scene) => {
        sample[scene.id] = linesFor(scene.id).slice(0, 2);
      });
      els.jsonText.value = JSON.stringify(sample, null, 2);
      els.jsonText.focus();
    } else {
      state.dialogProfile = state.episode.profile;
      renderProfileDialog();
    }
  }

  function closeDialog(name) {
    const dialog = name === "json" ? els.jsonDialog : els.profileDialog;
    const scrim = name === "json" ? els.jsonScrim : els.profileScrim;
    dialog.hidden = true;
    delete dialog.dataset.open;
    scrim.hidden = true;
  }

  function renderProfileDialog() {
    els.profileHint.textContent = state.online ? "GET /api/profiles" : "데모 프로필 3종";
    els.profileList.innerHTML = state.profiles
      .map((p) => {
        const layout = p.layout || {};
        return `<button class="profile-card" type="button" data-profile="${esc(p.id)}" aria-pressed="${String(p.id === state.dialogProfile)}">
          <span class="radio" aria-hidden="true"></span>
          <span>
            <b>${esc(p.label || p.id)}</b>
            <small>${esc(p.description || "")}</small>
            <span class="profile-tags">
              <span class="tag">${esc(p.visual_renderer || "—")}</span>
              <span class="tag">${esc(p.planner_tone || "—")}</span>
              <span class="tag">y ${Number(layout.subtitle_y != null ? layout.subtitle_y : 0.82).toFixed(2)}</span>
              <span class="tag">${layout.blur_original_subtitles ? "원어 블러" : "블러 없음"}</span>
            </span>
          </span>
          <span class="profile-current">${p.id === state.episode.profile ? "현재" : ""}</span>
        </button>`;
      })
      .join("");
    els.btnApplyProfile.disabled = state.dialogProfile === state.episode.profile;
  }

  async function applyProfileToEpisode() {
    if (!state.project) {
      toast("편을 먼저 열어 주세요.", { tone: "wait" });
      return;
    }
    const id = state.dialogProfile;
    if (!id || id === state.episode.profile) return;
    await saveEpisode({ profile: id });
    state.episode.profile = id;
    state.profilePick = id;
    const layout = profileLayout();
    state.titleLines = Number(layout.top_title_lines || 2);
    state.subtitleY = Number(layout.subtitle_y != null ? layout.subtitle_y : 0.46);
    state.blur = Boolean(layout.blur_original_subtitles);
    state.blurBox = layout.blur_box || null;
    state.layoutSource = "프로필 기본값";
    storeSubY();
    // 씬 아트 캐시를 비워 프로필 팔레트로 다시 그린다
    delete els.stageArt.dataset.key;
    closeDialog("profile");
    toast(`프로필을 ${id} 로 바꿨습니다.`, { tone: "ok" });
    renderAll();
  }

  /* ── JSON 주입 ─────────────────────────────────────────────────────── */
  function parseInjectedSentences(raw) {
    const data = JSON.parse(raw);
    const map = {};
    if (Array.isArray(data)) {
      data.forEach((entry) => {
        const id = entry.scene_id || entry.sceneId || entry.id;
        const list = entry.sentences || entry.lines || [];
        if (id && Array.isArray(list)) map[id] = list.map(String);
      });
      return map;
    }
    if (data && typeof data === "object") {
      if (Array.isArray(data.sentences) || Array.isArray(data.lines)) {
        const id = data.scene_id || state.selectedSceneId;
        map[id] = (data.sentences || data.lines).map(String);
        return map;
      }
      Object.keys(data).forEach((key) => {
        const value = data[key];
        if (Array.isArray(value)) map[key] = value.map(String);
        else if (typeof value === "string") map[key] = splitSentences(value);
      });
    }
    return map;
  }

  async function applyJson() {
    let map;
    try {
      map = parseInjectedSentences(els.jsonText.value);
    } catch (err) {
      toast(`JSON 문법 오류: ${err.message}`, { tone: "danger" });
      return;
    }
    const known = new Set(state.scenes.map((s) => s.id));
    const applied = Object.keys(map).filter((id) => known.has(id));
    if (!applied.length) {
      toast("이 편의 씬 id 가 없습니다. 예: {\"scene_01\": [...]}", { tone: "wait" });
      return;
    }
    applied.forEach((id) => {
      state.lines[id] = map[id].map((line) => line.trim()).filter(Boolean);
    });
    closeDialog("json");
    renderLines();
    toast(`${applied.length}개 씬 문장을 주입했습니다 — 동기화합니다.`, { tone: "ok" });
    await syncTts({});
  }

  /* ── 이벤트 ────────────────────────────────────────────────────────── */
  function bind() {
    /* 테마 */
    $$("#themeSeg button").forEach((btn) =>
      btn.addEventListener("click", () => {
        applyTheme(btn.dataset.theme);
      })
    );

    /* 사이드바 · 상단 */
    els.navHome.addEventListener("click", () => {
      if (state.project) goView("home");
      else goView("home");
    });
    els.btnNewEpisode.addEventListener("click", () => {
      state.profilePick = state.draft.profile || state.episode.profile || state.profiles[0].id;
      if (state.project) {
        els.s1Topic.value = "";
        els.s1Title.value = "";
      }
      goView("step", 1);
      renderStep1();
      setTimeout(() => els.s1Topic.focus(), 30);
    });
    els.btnEmptyNew.addEventListener("click", () => els.btnNewEpisode.click());
    $$(".wz").forEach((btn) => btn.addEventListener("click", () => setStep(Number(btn.dataset.step))));
    els.btnPrevStep.addEventListener("click", () => setStep(state.step - 1));
    els.btnNextStep.addEventListener("click", () => {
      if (state.episode.status === "blocked" && state.step === Number(state.episode.step)) {
        toast("막힌 편입니다 — 먼저 사유를 풀고 ‘막힘 해제’를 눌러 주세요.", { tone: "wait" });
        return;
      }
      if (state.step >= 6) goView("home");
      else setStep(state.step + 1);
    });
    els.profileSelect.addEventListener("change", async () => {
      const id = els.profileSelect.value;
      state.profilePick = id;
      state.draft.profile = id;
      try {
        localStorage.setItem(LS.profile, id);
      } catch (err) {
        /* 무시 */
      }
      if (state.project) {
        state.dialogProfile = id;
        await applyProfileToEpisode();
      } else {
        renderStep1();
      }
    });
    els.profileFilter.addEventListener("change", () => {
      state.filter.profile = els.profileFilter.value;
      fetchProjects().catch((err) => toast(err.message, { tone: "danger" }));
    });
    $$("#statusSeg button").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.filter.status = btn.dataset.status;
        $$("#statusSeg button").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        fetchProjects().catch((err) => toast(err.message, { tone: "danger" }));
      })
    );
    els.btnUnblock.addEventListener("click", async () => {
      await saveEpisode({ status: "in_progress", blocked_reason: "" });
      toast("막힘을 해제했습니다 — 이어서 진행하세요.", { tone: "ok" });
      renderAll();
      fetchProjects().catch(() => {});
    });
    els.btnBlockedFilter.addEventListener("click", () => {
      state.filter.status = "blocked";
      $$("#statusSeg button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.status === "blocked")));
      fetchProjects().catch((err) => toast(err.message, { tone: "danger" }));
      els.workScroll.scrollTop = 0;
    });
    els.btnRefresh.addEventListener("click", async () => {
      els.btnRefresh.disabled = true;
      try {
        await refreshProfiles();
        await fetchProjects();
        if (state.project) await loadJobs();
        toast(state.online ? "서버에서 새로 읽었습니다." : "데모 목록을 다시 그렸습니다.");
      } finally {
        els.btnRefresh.disabled = false;
      }
    });
    els.serverChip.addEventListener("click", changeServer);

    /* 홈 카드 */
    els.epGrid.addEventListener("click", (event) => {
      const card = event.target.closest(".ep-card");
      if (!card) return;
      openProject(card.dataset.id).then(() => {
        if (state.project) goView("step", state.step);
      });
    });

    /* ① */
    $$("#s1Lang button").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.draft.lang = btn.dataset.lang;
        state.lang = btn.dataset.lang;
        renderStep1();
      })
    );
    els.s1Profiles.addEventListener("click", (event) => {
      const opt = event.target.closest(".profile-opt");
      if (!opt) return;
      state.profilePick = opt.dataset.profile;
      state.draft.profile = opt.dataset.profile;
      renderStep1();
    });
    els.s1Topic.addEventListener("input", () => {
      state.draft.topic = els.s1Topic.value;
    });
    els.s1Title.addEventListener("input", () => {
      state.draft.title = els.s1Title.value;
    });
    els.btnCreateEpisode.addEventListener("click", createEpisode);
    els.btnPlanScript.addEventListener("click", planScript);

    /* ② */
    els.swHideUsed.addEventListener("click", () => {
      state.hideUsed = !state.hideUsed;
      els.swHideUsed.setAttribute("aria-checked", String(state.hideUsed));
      loadAssets();
    });
    els.assetGrid.addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-act]");
      if (!btn) return;
      const asset = (state.assets || [])[Number(btn.dataset.index)];
      if (!asset) return;
      if (btn.dataset.act === "use") applyAssetToScene(asset);
      if (btn.dataset.act === "preview") {
        const src = assetSrc(asset);
        if (src && asset.kind !== "demo") {
          window.open(src, "_blank", "noopener");
        } else {
          toast(`미리보기: ${asset.label} — 예시 소재는 실제 파일이 없습니다.`, { tone: "wait" });
        }
      }
    });
    els.assetUpload.addEventListener("change", async () => {
      const files = els.assetUpload.files;
      await uploadAssets(files);
      els.assetUpload.value = "";
    });

    /* ③ */
    els.btnHookRefresh.addEventListener("click", refreshHooks);
    els.hookRow.addEventListener("click", (event) => {
      const chip = event.target.closest(".hook-chip");
      if (!chip) return;
      applyHook(Number(chip.dataset.index));
    });
    els.sceneSelect.addEventListener("change", () => {
      if (narrationPending) flushNarrationSave();
      state.selectedSceneId = els.sceneSelect.value;
      renderScript();
      const target = buildTimeline().items.find((row) => row.sceneId === state.selectedSceneId);
      if (target) state.time = target.start;
      refreshPreview();
    });
    els.lineList.addEventListener("input", (event) => {
      const input = event.target.closest(".line-input");
      if (!input) return;
      const index = Number(input.dataset.index);
      const lines = linesFor(state.selectedSceneId);
      lines[index] = input.value;
      const row = input.closest(".line");
      const base = state.linesBase[state.selectedSceneId] || [];
      row.classList.toggle("is-changed", base[index] !== input.value);
      const chars = lines.join("").replace(/\s+/g, "").length;
      els.lineChars.textContent = `${chars}자 · ${lines.length}문장`;
      updateResynthCount();
      // 디바운스 자동 저장 — 새로고침해도 편집이 남고, 렌더도 이 문장을 쓴다.
      scheduleNarrationSave(state.selectedSceneId);
    });
    els.lineList.addEventListener("change", () => {
      // 입력창을 벗어나면(또는 Enter) 기다리지 않고 바로 저장한다.
      if (narrationPending) flushNarrationSave();
    });
    els.lineList.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      const input = event.target.closest(".line-input");
      if (!input) return;
      const index = Number(input.dataset.index);
      const lines = linesFor(state.selectedSceneId);
      lines.splice(index + 1, 0, "");
      renderLines();
      const next = els.lineList.querySelector(`.line-input[data-index="${index + 1}"]`);
      if (next) next.focus();
    });
    els.lineList.addEventListener("focusin", (event) => {
      const input = event.target.closest(".line-input");
      if (!input) return;
      $$(".line", els.lineList).forEach((row) => row.classList.remove("is-active"));
      input.closest(".line").classList.add("is-active");
      const target = buildTimeline().items.find(
        (row) => row.sceneId === state.selectedSceneId && row.index === Number(input.dataset.index)
      );
      if (target) {
        state.time = target.start;
        refreshPreview();
      }
    });
    els.lineList.addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-act]");
      if (!btn) return;
      const index = Number(btn.dataset.index);
      const lines = linesFor(state.selectedSceneId);
      if (btn.dataset.act === "del") {
        if (lines.length <= 1) {
          toast("마지막 문장은 지울 수 없습니다. 내용을 고쳐 주세요.", { tone: "wait" });
          return;
        }
        const removed = lines.splice(index, 1)[0];
        renderLines();
        scheduleNarrationSave(state.selectedSceneId);
        toast("문장을 지웠습니다.", { tone: "info", action: { label: "되돌리기", run: () => { lines.splice(index, 0, removed); renderLines(); scheduleNarrationSave(state.selectedSceneId); } } });
      }
      if (btn.dataset.act === "play") {
        const target = buildTimeline().items.filter((row) => row.sceneId === state.selectedSceneId)[index];
        jumpToSentence(target);
      }
    });
    els.btnAddLine.addEventListener("click", () => {
      const lines = linesFor(state.selectedSceneId);
      lines.push("");
      renderLines();
      const next = els.lineList.querySelector(`.line-input[data-index="${lines.length - 1}"]`);
      if (next) next.focus();
    });
    els.btnSync.addEventListener("click", () => syncTts({}));
    els.btnResynth.addEventListener("click", () => syncTts({ force: false }));
    els.btnJson.addEventListener("click", () => openDialog("json"));
    els.btnJsonApply.addEventListener("click", applyJson);
    els.timingBody.addEventListener("click", (event) => {
      const row = event.target.closest("tr[data-index]");
      if (!row) return;
      const item = buildTimeline().items[Number(row.dataset.index)];
      if (!item) return;
      state.selectedSceneId = item.sceneId;
      els.sceneSelect.value = item.sceneId;
      jumpToSentence(item);
    });

    /* ④ */
    $$("#renderMode button").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.renderMode = btn.dataset.mode;
        $$("#renderMode button").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        renderExport();
      })
    );
    els.swStills.addEventListener("click", () => {
      state.stillsOnly = !state.stillsOnly;
      els.swStills.setAttribute("aria-checked", String(state.stillsOnly));
    });
    els.cutList.addEventListener("change", (event) => {
      const input = event.target.closest("input[data-scene]");
      if (!input) return;
      const scene = sceneById(input.dataset.scene);
      if (!scene) return;
      const value = clamp(Number(input.value) || 1, 0.5, 120);
      scene.duration_hint_s = value;
      input.value = value.toFixed(1);
      renderRender();
      refreshPreview();
      saveProject({ scenes: state.scenes }, { quiet: true });
    });
    els.btnRender.addEventListener("click", () => runRender("render"));

    /* ⑤ */
    $$("#s5TitleLines button").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.titleLines = Number(btn.dataset.lines);
        $$("#s5TitleLines button").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        renderThumbPreview();
        refreshPreview();
      })
    );
    els.s5ThumbScene.addEventListener("change", () => {
      state.thumbSceneId = els.s5ThumbScene.value;
      renderThumbPreview();
    });
    els.btnSaveTitle.addEventListener("click", saveTitle);
    [els.s5TitleKo, els.s5TitleEn].forEach((input) =>
      input.addEventListener("input", () => {
        const ko = els.s5TitleKo.value.trim();
        const en = els.s5TitleEn.value.trim();
        state.titleText = ko || en || state.titleText;
        renderThumbPreview();
        refreshPreview();
      })
    );

    /* ⑥ */
    els.swDryRun.addEventListener("click", () => {
      const next = els.swDryRun.getAttribute("aria-checked") !== "true";
      els.swDryRun.setAttribute("aria-checked", String(next));
      state.renderMode = next ? "dry_run" : "auto";
    });
    els.btnExport.addEventListener("click", () => runRender("export"));
    els.btnMarkDone.addEventListener("click", markDone);
    els.s6Lang.addEventListener("change", renderExport);

    /* 프리뷰 */
    els.subY.addEventListener("input", () => setSubtitleY(els.subY.value, { manual: true }));
    els.subY.addEventListener("change", storeSubY);
    [els.swBlurRail, els.swBlurSide].forEach((sw) =>
      sw.addEventListener("click", () => {
        if (sw.disabled) return;
        state.blur = !state.blur;
        [els.swBlurRail, els.swBlurSide].forEach((other) => other.setAttribute("aria-checked", String(state.blur)));
        refreshPreview();
      })
    );
    els.btnPlay.addEventListener("click", () => {
      if (state.playing) {
        stopClock();
        return;
      }
      startClock();
      els.btnPlay.innerHTML = icon("pause");
      els.btnPlay.setAttribute("aria-label", "일시정지");
    });
    els.scrub.addEventListener("click", (event) => {
      const rect = els.scrub.getBoundingClientRect();
      const ratio = clamp((event.clientX - rect.left) / Math.max(1, rect.width), 0, 1);
      const total = buildTimeline().total;
      state.time = ratio * total;
      refreshPreview();
    });
    els.sentenceList.addEventListener("click", (event) => {
      const btn = event.target.closest(".sentence-item");
      if (!btn) return;
      const item = buildTimeline().items[Number(btn.dataset.index)];
      if (!item) return;
      state.selectedSceneId = item.sceneId;
      jumpToSentence(item);
    });
    bindSubtitleDrag();
    window.addEventListener("resize", () => fitStage(true));

    /* 대화상자 */
    $$("[data-close]").forEach((btn) => btn.addEventListener("click", () => closeDialog(btn.dataset.close)));
    [els.jsonScrim, els.profileScrim].forEach((scrim) =>
      scrim.addEventListener("click", () => closeDialog(scrim === els.jsonScrim ? "json" : "profile"))
    );
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      if (!els.jsonDialog.hidden) closeDialog("json");
      if (!els.profileDialog.hidden) closeDialog("profile");
    });
    els.btnProfileSettings.addEventListener("click", () => openDialog("profile"));
    els.profileList.addEventListener("click", (event) => {
      const card = event.target.closest(".profile-card");
      if (!card) return;
      state.dialogProfile = card.dataset.profile;
      renderProfileDialog();
    });
    els.btnApplyProfile.addEventListener("click", applyProfileToEpisode);
  }

  function bindSubtitleDrag() {
    let dragging = false;
    const move = (event) => {
      if (!dragging) return;
      const rect = els.stage.getBoundingClientRect();
      const value = clamp((event.clientY - rect.top) / Math.max(1, rect.height), 0.06, 0.94);
      setSubtitleY(value, { manual: true });
    };
    const up = () => {
      if (!dragging) return;
      dragging = false;
      els.stage.dataset.dragging = "false";
      storeSubY();
    };
    els.subHandle.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      dragging = true;
      els.stage.dataset.dragging = "true";
      els.subHandle.setPointerCapture(event.pointerId);
    });
    els.subHandle.addEventListener("pointermove", move);
    els.subHandle.addEventListener("pointerup", up);
    els.subHandle.addEventListener("pointercancel", up);
    els.subHandle.addEventListener("keydown", (event) => {
      if (event.key === "ArrowUp") {
        event.preventDefault();
        setSubtitleY(state.subtitleY - 0.02, { manual: true });
        storeSubY();
      }
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setSubtitleY(state.subtitleY + 0.02, { manual: true });
        storeSubY();
      }
    });
  }

  async function changeServer() {
    const answer = window.prompt(
      "API 서버 주소 (예: http://127.0.0.1:8000). 비우면 데모 데이터로 돌아갑니다.",
      state.apiBase || "http://127.0.0.1:8000"
    );
    if (answer == null) return;
    const base = answer.trim().replace(/\/$/, "");
    if (!base) {
      try {
        localStorage.removeItem(LS.api);
      } catch (err) {
        /* 무시 */
      }
      state.online = false;
      state.apiBase = "";
      toast("데모 데이터로 돌아왔습니다.", { tone: "wait" });
      await refreshProfiles();
      await fetchProjects();
      renderAll();
      return;
    }
    const ok = await probe(base);
    if (!ok) {
      toast(`서버가 응답하지 않습니다: ${base}/api/health`, { tone: "danger" });
      return;
    }
    try {
      localStorage.setItem(LS.api, base);
    } catch (err) {
      /* 무시 */
    }
    state.online = true;
    state.apiBase = base;
    toast(`서버 연결됨: ${base}`, { tone: "ok" });
    await refreshProfiles();
    await fetchProjects();
    if (state.project) await loadJobs();
    renderAll();
  }

  function applyTheme(name) {
    const theme = THEMES.includes(name) ? name : "dark";
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem(LS.theme, theme);
    } catch (err) {
      /* 무시 */
    }
    $$("#themeSeg button").forEach((btn) => btn.setAttribute("aria-pressed", String(btn.dataset.theme === theme)));
  }

  /* ── 시작 ──────────────────────────────────────────────────────────── */
  async function init() {
    cacheEls();
    const params = new URLSearchParams(location.search);
    try {
      const savedTheme = localStorage.getItem(LS.theme);
      if (savedTheme) applyTheme(savedTheme);
    } catch (err) {
      /* 무시 */
    }
    if (params.get("theme")) applyTheme(params.get("theme"));
    bind();

    // ?demo=1 로 서버 탐색을 건너뛰고 데모 데이터를 고정할 수 있다(오프라인 확인용).
    if (params.get("demo") === "1") {
      state.online = false;
    } else {
      await detectServer();
    }
    await refreshProfiles();
    let savedProfile = "";
    try {
      savedProfile = localStorage.getItem(LS.profile) || "";
    } catch (err) {
      /* 무시 */
    }
    const preferred = state.profiles.find((p) => p.id === savedProfile) || state.profiles.find((p) => p.id === "myth_papercraft");
    state.profilePick = state.episode.profile || (preferred ? preferred.id : state.profiles[0].id);
    state.draft.profile = state.profilePick;
    els.s1Topic.value = state.draft.topic;

    if (state.online) {
      toast(`API 서버 연결됨 · ${state.apiBase}`, { tone: "ok" });
    } else {
      toast("데모 데이터로 시작합니다 — API 서버(:8000/:8080)를 켜면 실 데이터로 붙습니다.", { tone: "wait", timeout: 5600 });
    }

    try {
      await fetchProjects();
    } catch (err) {
      toast(`목록을 읽지 못했습니다: ${err.message}`, { tone: "danger" });
      state.online = false;
      await fetchProjects();
    }
    renderTop();
    renderHome();
    renderStep();
    renderSidebar();
    refreshPreview();
    setSaved(state.online ? "서버 연결" : "데모 모드", state.online ? "ok" : "wait");

    // 화면을 바로 열 수 있는 주소(?project=…&step=3) — 리뷰·스크린샷·공유용
    const projectId = params.get("project");
    const stepParam = Number(params.get("step") || 0);
    if (projectId) {
      await openProject(projectId);
      if (state.project) {
        if (stepParam >= 1 && stepParam <= 6) setStep(stepParam, { silent: true });
        else goView("step", state.step);
      }
    } else if (stepParam >= 1 && stepParam <= 6) {
      setStep(stepParam, { silent: true });
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
