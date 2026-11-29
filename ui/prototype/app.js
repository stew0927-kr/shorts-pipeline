/* ==========================================================================
   쇼츠 스튜디오 · 프로토타입
   --------------------------------------------------------------------------
   이 파일은 '데모'다. 실제 파이프라인(파이썬)이나 TTS·렌더러를 호출하지 않는다.
   - 대본 데이터는 examples/myth_zeus_sample.json 과 같은 story.json 규격을 그대로 쓴다.
   - 컷 썸네일/프리뷰 아트는 렌더러 산출물 자리를 대신하는 인라인 SVG(종이 디오라마 풍)다.
   - 다시 뽑기·내보내기는 진행 과정을 흉내 내는 시뮬레이션이며, 끝나면 그 사실을 밝힌다.
   ========================================================================== */
(() => {
  "use strict";

  /* ── 0. 작은 도우미 ─────────────────────────────────────────── */
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const clamp = (n, min, max) => Math.min(max, Math.max(min, n));
  const esc = (v) =>
    String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const icon = (name, cls = "") =>
    `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;

  /* ── 1. story.json (examples/myth_zeus_sample.json 과 동일 규격) ── */
  const STORY = {
    slug: "myth-zeus-birth-of-athena",
    title: {
      ko: "제우스의 머리에서 태어난 여신",
      en: "The Goddess Born from Zeus's Head",
    },
    default_lang: "ko",
    meta: { series: "그리스로마 신화", style: "2.5D papercraft diorama", aspect: "9:16" },
    scenes: [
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
    ],
  };

  // 컷 아트 종류와 프리뷰에서 집을 수 있는 오브젝트 위치 (렌더러 산출물 자리)
  const ART = {
    scene_01: { kind: "olympus", object: { ko: "달", en: "Moon" }, spot: { left: 56, top: 10, width: 32, height: 20 } },
    scene_02: { kind: "head", object: { ko: "불꽃", en: "Flame" }, spot: { left: 56, top: 36, width: 30, height: 24 } },
    scene_03: { kind: "athena", object: { ko: "아테나", en: "Athena" }, spot: { left: 38, top: 24, width: 26, height: 48 } },
  };

  const SUB_COLORS = [
    { name: "크림", hex: "#f6ecd8" },
    { name: "금", hex: "#d9b46a" },
    { name: "흰색", hex: "#ffffff" },
    { name: "하늘", hex: "#bcd6ff" },
    { name: "테라코타", hex: "#f0b28b" },
  ];

  const scenes = STORY.scenes.map((s) => ({ ...s, _edited: false }));
  const state = {
    lang: "ko",
    selectedId: scenes[0].id,
    playing: false,
    time: 0,
    sub: { scale: 1, color: SUB_COLORS[0].hex, colorName: SUB_COLORS[0].name, pos: "bottom", hidden: false },
    obj: { scale: 1, offset: 0, hidden: false },
    bgm: { value: 52, duck: true },
    variants: { scene_01: 1, scene_02: 1, scene_03: 1 },
    regen: {},
    exportRun: 0,
    sheetDraft: null,
  };

  const els = {
    appFrame: $("#appFrame"),
    studio: $("#studio"),
    sceneList: $("#sceneList"),
    strip: $("#strip"),
    stage: $("#stage"),
    stageArt: $("#stageArt"),
    previewScene: $("#previewScene"),
    subtitle: $("#subtitle"),
    subtitleText: $("#subtitleText"),
    objHit: $("#objHit"),
    stageWrap: $("#stageWrap"),
    floatbar: $("#floatbar"),
    floatbarPalette: $("#floatbarPalette"),
    objbar: $("#objbar"),
    objbarLabel: $("#objbarLabel"),
    bgmPop: $("#bgmPop"),
    sheet: $("#sheet"),
    sheetScrim: $("#sheetScrim"),
    sheetText: $("#sheetText"),
    exportDialog: $("#exportDialog"),
    exportScrim: $("#exportScrim"),
    toastLayer: $("#toastLayer"),
  };

  /* ── 2. 데이터 유틸 ─────────────────────────────────────────── */
  const byId = (id) => scenes.find((s) => s.id === id);
  const tr = (v) => {
    if (typeof v === "string") return v;
    if (!v) return "";
    return v[state.lang] || v.ko || v.en || "";
  };
  const narration = (scene) => (scene.narration ? scene.narration[state.lang] || "" : "");
  const heading = (scene) => tr(scene.heading) || scene.id;
  const sceneNo = (id) => String(scenes.findIndex((s) => s.id === id) + 1).padStart(2, "0");
  const objectName = (id) => tr(ART[id]?.object) || "오브젝트";

  function estimateText(text, lang = state.lang) {
    const body = String(text || "").trim();
    if (!body) return 0;
    if (lang === "en") return clamp(body.split(/\s+/).length / 2.9 + 0.3, 1.5, 60);
    return clamp(body.replace(/\s+/g, "").length / 9.2 + 0.4, 2, 60);
  }

  function estimateDuration(scene) {
    return estimateText(narration(scene)) || 5;
  }

  /* 프리뷰 자막은 '한 큐'만 보여 준다. 실제 파이프라인은 문장·타이밍 단위로 큐를 나눈다. */
  function cueText(scene) {
    const text = narration(scene).trim();
    if (!text) return "";
    const max = state.lang === "ko" ? 30 : 58;
    if (text.length <= max) return text;
    const sentences = text.match(/[^.!?。…]+[.!?。…]?/g) || [text];
    let out = "";
    for (const part of sentences) {
      if (out && (out + part).trim().length > max) break;
      out += part;
    }
    out = out.trim() || text;
    if (out.length > max) out = out.slice(0, max).replace(/\s+\S*$/, "") + "…";
    return out;
  }

  function durationOf(scene) {
    if (scene._edited) return Math.round(estimateDuration(scene) * 10) / 10;
    return scene.duration_hint_s || 5;
  }

  const totalDuration = () => scenes.reduce((sum, s) => sum + durationOf(s), 0);
  const sceneStart = (id) => {
    let t = 0;
    for (const s of scenes) {
      if (s.id === id) return t;
      t += durationOf(s);
    }
    return 0;
  };
  const fmt = (t) => {
    const s = Math.max(0, Math.round(t));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };
  const nowLabel = () =>
    new Date().toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false });

  /* ── 3. 종이 디오라마 아트 (렌더러 산출물 대역) ─────────────────
     실제 제품에서는 이 자리에 papercraft 렌더러의 스틸(1080×1920)이 들어간다. */
  function artSVG(scene, key) {
    const uid = `${scene.id.replace(/[^a-z0-9]/gi, "")}-${key}`;
    const v = state.variants[scene.id] || 1;
    const cfg = ART[scene.id];
    if (!cfg) return headArt(uid, v);
    if (cfg.kind === "olympus") return olympusArt(uid, v, heading(scene));
    if (cfg.kind === "athena") return athenaArt(uid, v, heading(scene));
    return headArt(uid, v, heading(scene));
  }

  function olympusArt(uid, v, label) {
    const flip = v % 2 === 0;
    const moonX = flip ? 236 : 268;
    const moonY = flip ? 118 : 140;
    const moonR = flip ? 40 : 46;
    const flecks = [
      [64, 486], [286, 502], [118, 538], [244, 556], [176, 512],
    ];
    return `<svg viewBox="0 0 360 640" preserveAspectRatio="xMidYMid slice" role="img" aria-label="${esc(label)} · 종이 디오라마">
      <defs>
        <linearGradient id="${uid}-sky" x1="0" y1="0" x2="0.25" y2="1">
          <stop offset="0" stop-color="#241d1c"/><stop offset=".5" stop-color="#3a2c25"/><stop offset="1" stop-color="#5b442f"/>
        </linearGradient>
        <radialGradient id="${uid}-glow">
          <stop offset="0" stop-color="#f6ecd8" stop-opacity=".5"/>
          <stop offset=".55" stop-color="#f6ecd8" stop-opacity=".14"/>
          <stop offset="1" stop-color="#f6ecd8" stop-opacity="0"/>
        </radialGradient>
        <filter id="${uid}-sh" x="-25%" y="-25%" width="150%" height="150%">
          <feDropShadow dx="0" dy="7" stdDeviation="7" flood-color="#120b07" flood-opacity=".55"/>
        </filter>
      </defs>
      <rect width="360" height="640" fill="url(#${uid}-sky)"/>
      <g opacity=".055" stroke="#f6ecd8" stroke-width="1">
        <path d="M0 78H360"/><path d="M0 188H360"/><path d="M0 304H360"/><path d="M0 428H360"/><path d="M0 566H360"/>
      </g>
      <g fill="#f6ecd8" opacity=".55">
        <circle cx="44" cy="96" r="1.6"/><circle cx="96" cy="58" r="1.1"/><circle cx="320" cy="72" r="1.4"/>
        <circle cx="300" cy="216" r="1.1"/><circle cx="38" cy="196" r="1.2"/><circle cx="152" cy="120" r="1"/>
      </g>
      <g class="obj">
        <circle cx="${moonX}" cy="${moonY}" r="96" fill="url(#${uid}-glow)"/>
        <circle cx="${moonX}" cy="${moonY}" r="${moonR}" fill="#f0e2c6"/>
        <circle cx="${moonX - 13}" cy="${moonY - 14}" r="7" fill="#e3d2b0" opacity=".75"/>
        <circle cx="${moonX + 15}" cy="${moonY + 11}" r="10" fill="#e3d2b0" opacity=".5"/>
        <circle cx="${moonX + 2}" cy="${moonY + 24}" r="4" fill="#d8c39b" opacity=".6"/>
      </g>
      <path d="M0 392 62 330 128 386 196 336 268 394 330 352 360 372V640H0Z" fill="#43332a" filter="url(#${uid}-sh)"/>
      <path d="M0 392 62 330 128 386 196 336 268 394 330 352 360 372" fill="none" stroke="#7c5f44" stroke-width="2.2" opacity=".5"/>
      <path d="M0 452 74 400 150 446 236 396 318 448 360 430V640H0Z" fill="#584330" filter="url(#${uid}-sh)"/>
      <path d="M0 452 74 400 150 446 236 396 318 448 360 430" fill="none" stroke="#8a6b4a" stroke-width="2" opacity=".45"/>
      <g filter="url(#${uid}-sh)">
        <rect x="98" y="410" width="164" height="12" rx="2" fill="#8a6b4a"/>
        <rect x="104" y="422" width="152" height="8" fill="#6e543c"/>
        ${[112, 140, 168, 196, 224]
          .map(
            (x) =>
              `<rect x="${x}" y="430" width="13" height="52" rx="1.5" fill="#b06a3c"/><rect x="${x}" y="430" width="4" height="52" fill="#c98a5c" opacity=".65"/>`
          )
          .join("")}
        <path d="M100 430 180 392 260 430Z" fill="#a85f36"/>
        <path d="M100 430 180 392 260 430" fill="none" stroke="#d9b46a" stroke-width="2" opacity=".55"/>
        <rect x="104" y="482" width="152" height="9" fill="#7c4526"/>
      </g>
      <g filter="url(#${uid}-sh)">
        <path d="M180 466c-16 0-27 12-30 30l-6 46h72l-6-46c-3-18-14-30-30-30z" fill="#1c1512"/>
        <path d="M180 428c-12 0-20 9-20 21s8 20 20 20 20-8 20-20-8-21-20-21z" fill="#241b15"/>
        <path d="M180 424c-9 0-16 5-19 12l19 6 19-6c-3-7-10-12-19-12z" fill="#3b2b20"/>
        <path d="M205 470l14 74" stroke="#1c1512" stroke-width="6" stroke-linecap="round"/>
        <circle cx="219" cy="547" r="4" fill="#b06a3c"/>
      </g>
      <path d="M0 560c48-20 92-8 132 6 46 16 92 10 132-8 34-15 66-18 96-8v90H0Z" fill="#2a201a" filter="url(#${uid}-sh)"/>
      <path d="M0 560c48-20 92-8 132 6 46 16 92 10 132-8 34-15 66-18 96-8" fill="none" stroke="#6e543c" stroke-width="2" opacity=".4"/>
      <g fill="#d9b46a" opacity=".85">
        ${flecks
          .map(([x, y], i) => `<rect x="${x}" y="${y}" width="7" height="4" rx="1" transform="rotate(${i * 17 - 18} ${x} ${y})"/>`)
          .join("")}
      </g>
    </svg>`;
  }

  function headArt(uid, v, label = "삼킨 예언") {
    const warm = v % 2 === 0 ? 1 : 0.86;
    return `<svg viewBox="0 0 360 640" preserveAspectRatio="xMidYMid slice" role="img" aria-label="${esc(label)} · 종이 디오라마">
      <defs>
        <radialGradient id="${uid}-bg" cx=".5" cy=".42" r=".72">
          <stop offset="0" stop-color="#8a603c"/><stop offset=".55" stop-color="#4a3223"/><stop offset="1" stop-color="#241812"/>
        </radialGradient>
        <radialGradient id="${uid}-warm">
          <stop offset="0" stop-color="#ffd9a8" stop-opacity="${0.5 * warm}"/>
          <stop offset="1" stop-color="#ffd9a8" stop-opacity="0"/>
        </radialGradient>
        <filter id="${uid}-sh" x="-30%" y="-30%" width="160%" height="160%">
          <feDropShadow dx="0" dy="9" stdDeviation="9" flood-color="#100a06" flood-opacity=".6"/>
        </filter>
        <filter id="${uid}-shs" x="-40%" y="-40%" width="180%" height="180%">
          <feDropShadow dx="0" dy="4" stdDeviation="4" flood-color="#100a06" flood-opacity=".55"/>
        </filter>
      </defs>
      <rect width="360" height="640" fill="url(#${uid}-bg)"/>
      <g opacity=".05" stroke="#f6ecd8" stroke-width="1">
        <path d="M0 92H360"/><path d="M0 214H360"/><path d="M0 342H360"/><path d="M0 470H360"/><path d="M0 596H360"/>
      </g>
      <g class="obj">
        <circle cx="180" cy="300" r="150" fill="url(#${uid}-warm)"/>
        <path d="M58 640c8-92 54-146 122-146s114 54 122 146z" fill="#5d331d" filter="url(#${uid}-sh)"/>
        <path d="M156 452h48v64h-48z" fill="#6b3b22"/>
        <ellipse cx="56" cy="304" rx="15" ry="26" fill="#6b3b22" filter="url(#${uid}-shs)"/>
        <ellipse cx="56" cy="304" rx="7" ry="14" fill="#8a5a38" opacity=".7"/>
        <circle cx="180" cy="300" r="132" fill="#7c4526" filter="url(#${uid}-sh)"/>
        <circle cx="180" cy="300" r="132" fill="none" stroke="#a86a44" stroke-width="7" opacity=".45"/>
        <circle cx="180" cy="300" r="122" fill="none" stroke="#5d331d" stroke-width="2" opacity=".6"/>
        <path d="M186 306 304 246A132 132 0 0 1 304 366Z" fill="#c9a97e" opacity=".65"/>
        <path d="M180 300 298 240A132 132 0 0 1 298 360Z" fill="#e3d2b0" filter="url(#${uid}-shs)"/>
        <path d="M180 300 298 240A132 132 0 0 1 298 360Z" fill="none" stroke="#f6ecd8" stroke-width="5"/>
        <path d="M180 300 298 240" stroke="#b06a3c" stroke-width="2" opacity=".5"/>
        <path d="M64 246c30-22 62-24 88-12" fill="none" stroke="#a86a44" stroke-width="3" opacity=".45"/>
        <path d="M84 306c9-7 20-7 28 0" fill="none" stroke="#3f2415" stroke-width="3.4" stroke-linecap="round" opacity=".7"/>
        <path d="M180 300 298 360" stroke="#b06a3c" stroke-width="2" opacity=".5"/>
        <path d="M206 288l13 12-13 12 13 12-13 12" fill="none" stroke="#8a6b4a" stroke-width="5" stroke-linejoin="round" opacity=".9"/>
        <path d="M206 288l13 12-13 12 13 12-13 12" fill="none" stroke="#d9b46a" stroke-width="1.6" stroke-linejoin="round" opacity=".8"/>
        <g transform="rotate(-16 250 268)" filter="url(#${uid}-shs)">
          <rect x="228" y="262" width="46" height="11" rx="3" fill="#8a6b4a"/>
          <rect x="266" y="256" width="13" height="23" rx="2.5" fill="#b06a3c"/>
        </g>
        <path d="M262 336c-16-2-24-13-22-26 1-9 7-14 11-21 2 9 7 12 11 11-2-11 1-19 7-24 4 10 13 15 13 28 0 17-9 30-20 32z" fill="#d9a25e" filter="url(#${uid}-shs)"/>
        <path d="M262 328c-9-2-14-8-13-16 1-6 5-9 8-14 1 6 4 8 7 7-1-7 1-12 4-15 3 7 8 10 8 18 0 11-6 19-14 20z" fill="#f2d08a"/>
        <path d="M180 300 298 240A132 132 0 0 1 298 360Z" fill="none" stroke="#c9b28c" stroke-width="1" stroke-dasharray="4 6" opacity=".55"/>
      </g>
      <g fill="#f6ecd8" opacity=".4">
        <circle cx="52" cy="112" r="1.5"/><circle cx="312" cy="150" r="1.2"/><circle cx="72" cy="500" r="1.3"/><circle cx="296" cy="512" r="1.6"/>
      </g>
      <g fill="#d9b46a" opacity=".8">
        <rect x="66" y="420" width="7" height="4" rx="1" transform="rotate(-14 66 420)"/>
        <rect x="286" y="452" width="7" height="4" rx="1" transform="rotate(22 286 452)"/>
      </g>
      <rect width="360" height="640" fill="url(#${uid}-bg)" opacity=".18"/>
    </svg>`;
  }

  function athenaArt(uid, v, label) {
    const shift = v % 2 === 0 ? 22 : 0;
    return `<svg viewBox="0 0 360 640" preserveAspectRatio="xMidYMid slice" role="img" aria-label="${esc(label)} · 종이 디오라마">
      <defs>
        <linearGradient id="${uid}-bg" x1="0" y1="0" x2=".3" y2="1">
          <stop offset="0" stop-color="#f6ecd8"/><stop offset=".6" stop-color="#f0e2c6"/><stop offset="1" stop-color="#e0cdaa"/>
        </linearGradient>
        <radialGradient id="${uid}-light">
          <stop offset="0" stop-color="#ffe6b8" stop-opacity=".95"/>
          <stop offset=".6" stop-color="#ffd9a8" stop-opacity=".35"/>
          <stop offset="1" stop-color="#ffd9a8" stop-opacity="0"/>
        </radialGradient>
        <filter id="${uid}-sh" x="-30%" y="-30%" width="160%" height="160%">
          <feDropShadow dx="0" dy="8" stdDeviation="8" flood-color="#5a3a1c" flood-opacity=".35"/>
        </filter>
        <filter id="${uid}-shs" x="-40%" y="-40%" width="180%" height="180%">
          <feDropShadow dx="0" dy="3" stdDeviation="3" flood-color="#5a3a1c" flood-opacity=".32"/>
        </filter>
      </defs>
      <rect width="360" height="640" fill="url(#${uid}-bg)"/>
      <g opacity=".07" stroke="#7c4526" stroke-width="1">
        <path d="M0 110H360"/><path d="M0 250H360"/><path d="M0 396H360"/><path d="M0 540H360"/>
      </g>
      <ellipse cx="184" cy="330" rx="150" ry="180" fill="url(#${uid}-light)"/>
      <g class="obj">
        <path d="M${44 + shift} 0H${150 + shift}L${100 + shift} 152H${182 + shift}L${74 + shift} 332L${118 + shift} 168H${44 + shift}Z"
              fill="#d9b46a" filter="url(#${uid}-sh)"/>
        <path d="M${44 + shift} 0H${150 + shift}L${100 + shift} 152H${182 + shift}L${74 + shift} 332L${118 + shift} 168H${44 + shift}Z"
              fill="none" stroke="#f2d08a" stroke-width="3" opacity=".8"/>
        <path d="M0 236 62 208 96 244 44 300 0 292Z" fill="#7c4526" filter="url(#${uid}-sh)"/>
        <path d="M360 214 300 198 268 250 318 306 360 286Z" fill="#7c4526" filter="url(#${uid}-sh)"/>
        <path d="M0 236 62 208 96 244 44 300 0 292Z" fill="none" stroke="#b06a3c" stroke-width="2" opacity=".7"/>
        <path d="M360 214 300 198 268 250 318 306 360 286Z" fill="none" stroke="#b06a3c" stroke-width="2" opacity=".7"/>
        <ellipse cx="184" cy="560" rx="96" ry="16" fill="#b06a3c" opacity=".22"/>
        <path d="M184 214 146 470h76Z" fill="#b06a3c" filter="url(#${uid}-sh)"/>
        <path d="M184 214 168 470h16Z" fill="#c98a5c" opacity=".65"/>
        <path d="M184 214 200 470h-14Z" fill="#7c4526" opacity=".45"/>
        <path d="M184 214 146 470" stroke="#f0e2c6" stroke-width="2" opacity=".55"/>
        <path d="M158 300 122 372" stroke="#b06a3c" stroke-width="9" stroke-linecap="round"/>
        <path d="M214 300 252 366" stroke="#b06a3c" stroke-width="9" stroke-linecap="round"/>
        <path d="M252 366l16 22" stroke="#8a6b4a" stroke-width="5" stroke-linecap="round"/>
        <circle cx="184" cy="196" r="26" fill="#f0e2c6" filter="url(#${uid}-shs)"/>
        <path d="M158 196c0-18 12-30 26-30s26 12 26 30c-6-8-15-12-26-12s-20 4-26 12z" fill="#d9b46a"/>
        <path d="M156 190c-4 14-4 26 2 34l10-6-2-26z" fill="#d9b46a"/>
        <path d="M212 190c4 14 4 26-2 34l-10-6 2-26z" fill="#d9b46a"/>
        <path d="M184 158c8 0 14 4 18 10-10 8-26 8-36 0 4-6 10-10 18-10z" fill="#f2d08a"/>
        <path d="M244 150v330" stroke="#8a6b4a" stroke-width="5" stroke-linecap="round" filter="url(#${uid}-shs)"/>
        <path d="M244 132l10 26h-20z" fill="#d9b46a"/>
        <path d="M150 260l-22 40 22 34" fill="none" stroke="#5b6f4e" stroke-width="5" opacity=".85"/>
      </g>
      <g fill="#d9b46a" opacity=".9">
        <rect x="86" y="392" width="8" height="5" rx="1" transform="rotate(-22 86 392)"/>
        <rect x="268" y="418" width="8" height="5" rx="1" transform="rotate(18 268 418)"/>
        <rect x="112" y="470" width="6" height="4" rx="1" transform="rotate(32 112 470)"/>
      </g>
      <g fill="#f6ecd8" opacity=".7">
        <circle cx="62" cy="150" r="1.6"/><circle cx="304" cy="128" r="1.3"/><circle cx="318" cy="360" r="1.5"/>
      </g>
    </svg>`;
  }

  /* ── 4. 그리기 ─────────────────────────────────────────────── */
  function sceneCardHTML(scene, i) {
    const text = narration(scene);
    const dur = durationOf(scene);
    const selected = scene.id === state.selectedId;
    const regen = Boolean(state.regen[scene.id]);
    const len = text.length;
    const missingEn = !scene.narration?.en;
    return `<article class="scene-card" data-scene-id="${scene.id}" data-selected="${selected}">
      <div class="scene-rail">
        <span class="scene-index">${String(i + 1).padStart(2, "0")}</span>
        <i class="dot ${regen ? "dot--wait" : scene._edited ? "dot--info" : "dot--ok"}" aria-hidden="true"></i>
      </div>
      <div class="scene-thumb" data-regen="${regen}">
        ${artSVG(scene, `card${i}`)}
        <span class="scene-dur">${dur.toFixed(1)}s</span>
      </div>
      <div class="scene-body">
        <div class="scene-head">
          <h3 class="scene-heading">${esc(heading(scene))}</h3>
          <span class="tag tag--${esc(scene.mood || "day")}">${esc(scene.mood || "day")}</span>
          ${state.lang === "en" && missingEn ? '<span class="tag tag--dusk">EN 없음</span>' : ""}
          <span class="scene-id">${scene.id}</span>
        </div>
        <div class="scene-script" contenteditable="true" role="textbox" aria-multiline="true"
             aria-label="${esc(heading(scene))} 대본" spellcheck="false"
             data-scene="${scene.id}" data-placeholder="이 씬의 대본을 입력하세요">${esc(text)}</div>
        <div class="scene-meta">
          <span class="chars" data-warn="${len > 200}">${len}자</span>
          <span aria-hidden="true">·</span>
          <span class="visual" title="${esc(tr(scene.visual))}">${esc(tr(scene.visual))}</span>
          <span class="scene-tools">
            <span class="label">이 컷</span>
            <button class="icon-btn" type="button" data-act="regen" title="이 컷 다시 뽑기" aria-label="이 컷 다시 뽑기">${icon("refresh")}</button>
            <button class="icon-btn" type="button" data-act="delete" title="이 씬 삭제" aria-label="이 씬 삭제">${icon("trash")}</button>
          </span>
        </div>
      </div>
    </article>`;
  }

  function renderScenes() {
    els.sceneList.innerHTML =
      scenes.map(sceneCardHTML).join("") +
      `<button class="add-scene" type="button" data-act="add">
         ${icon("plus")}씬 추가
       </button>`;
  }

  function renderStrip() {
    els.strip.innerHTML =
      scenes
        .map((s, i) => {
          const dur = durationOf(s);
          return `<button class="strip-card" type="button" data-scene-id="${s.id}" aria-pressed="${s.id === state.selectedId}"
                    aria-label="씬 ${i + 1} ${esc(heading(s))} ${dur.toFixed(1)}초">
            <span class="strip-thumb">${artSVG(s, `strip${i}`)}<span class="n">${i + 1}</span></span>
            <span class="t">${esc(heading(s))}</span>
          </button>`;
        })
        .join("") +
      `<button class="strip-add" type="button" id="stripAdd" aria-label="씬 추가">${icon("plus")}</button>`;
  }

  function renderTop() {
    $("#storyTitle").textContent = tr(STORY.title);
    $("#chipScenes").textContent = scenes.length;
    $("#chipDur").textContent = totalDuration().toFixed(1);
    $("#statScenes").textContent = scenes.length;
    $("#statDur").textContent = totalDuration().toFixed(1);
    $("#statLang").textContent = state.lang === "ko" ? "한국어 원본 + 영어" : "English master + 한국어";
    $$("#langSeg button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.lang === state.lang)));
  }

  function renderPreview() {
    const scene = byId(state.selectedId) || scenes[0];
    if (!scene) return;
    els.stageArt.innerHTML = artSVG(scene, "stage");
    const obj = $(".obj", els.stageArt);
    if (obj) {
      obj.style.transform = `translate(0px, ${state.obj.offset}px) scale(${state.obj.scale})`;
      if (state.obj.hidden) obj.style.display = "none";
    }
    const spot = ART[scene.id]?.spot;
    if (spot) {
      els.objHit.style.left = `${spot.left}%`;
      els.objHit.style.top = `${spot.top}%`;
      els.objHit.style.width = `${spot.width}%`;
      els.objHit.style.height = `${spot.height}%`;
      els.objHit.setAttribute("aria-label", `${objectName(scene.id)} 오브젝트 편집`);
    }
    els.objHit.hidden = !spot;
    els.stage.dataset.objHidden = String(state.obj.hidden);

    applySubtitle();
    els.previewScene.textContent = `${sceneNo(scene.id)} · ${heading(scene)}`;
    els.stage.setAttribute("data-sub-pos", state.sub.pos);
    els.subtitle.dataset.pos = state.sub.pos;
    els.stage.dataset.subHidden = String(state.sub.hidden);
    els.stage.style.setProperty("--sub-color", state.sub.color);
    els.stage.style.setProperty("--sub-scale", String(state.sub.scale));
    els.objbarLabel.textContent = objectName(scene.id);
  }

  function applySubtitle() {
    const scene = byId(state.selectedId) || scenes[0];
    if (!scene) return;
    const text = cueText(scene);
    els.subtitleText.textContent = text || "—";
    els.subtitleText.style.opacity = text ? "1" : "0.5";
  }

  function renderActions() {
    const scene = byId(state.selectedId) || scenes[0];
    if (!scene) return;
    $("#actionScene").textContent = `씬 ${sceneNo(scene.id)} · ${heading(scene)}`;
    $("#actLangSub").textContent = state.lang === "ko" ? "KO → EN" : "EN → KO";
    $("#actBgmSub").textContent = `${bgmDb().toFixed(0)} dB · 덕킹 ${state.bgm.duck ? "켜짐" : "끔"}`;
    $("#actExportSub").textContent = `1080×1920 · ${totalDuration().toFixed(1)}초`;
    $("#actCutSub").textContent = `papercraft v${state.variants[scene.id] || 1}`;
    $("#exportSpec").textContent = `1080×1920 · 30fps · H.264 · ${totalDuration().toFixed(1)}초`;
    $("#exportSub").textContent = `${state.lang} · 1080×1920 · 30fps · ${totalDuration().toFixed(1)}초`;
    $("#exportFile").textContent = `output_${state.lang}.mp4`;
    $("#paletteChip").textContent = state.sub.colorName;
    renderTransportMarks();
  }

  function renderPalette() {
    const html = SUB_COLORS.map(
      (c) =>
        `<button class="swatch" type="button" data-color="${c.hex}" data-name="${c.name}" style="background:${c.hex}"
           aria-label="${c.name}" aria-pressed="${state.sub.color === c.hex}" title="${c.name}"></button>`
    ).join("");
    $("#paletteRow").innerHTML = html;
    $("#floatbarSwatches").innerHTML = SUB_COLORS.map(
      (c) =>
        `<button class="swatch" type="button" data-color="${c.hex}" data-name="${c.name}" style="background:${c.hex}"
           aria-label="${c.name}" aria-pressed="${state.sub.color === c.hex}" title="${c.name}"></button>`
    ).join("");
  }

  function renderTransportMarks() {
    const total = totalDuration();
    $("#scrubMarks").innerHTML = scenes
      .map((s) => `<i style="width:${(durationOf(s) / total) * 100}%"></i>`)
      .join("");
    $("#tTotal").textContent = fmt(total);
    $("#scrub").setAttribute("aria-valuemax", total.toFixed(1));
    updateTransport();
  }

  function updateTransport() {
    const total = totalDuration();
    const pct = clamp((state.time / total) * 100, 0, 100);
    $("#scrubFill").style.width = `${pct}%`;
    $("#tNow").textContent = fmt(state.time);
    $("#scrub").setAttribute("aria-valuenow", state.time.toFixed(1));
    $("#scrub").setAttribute("aria-valuetext", `${fmt(state.time)} / ${fmt(total)}`);
  }

  function markSaved() {
    $("#saveState").textContent = `자동 저장됨 · ${nowLabel()}`;
  }

  /* ── 5. 선택 · 재생 ─────────────────────────────────────────── */
  function selectScene(id, opts = {}) {
    if (!byId(id)) return;
    state.selectedId = id;
    $$(".scene-card", els.sceneList).forEach((c) =>
      c.setAttribute("data-selected", String(c.dataset.sceneId === id))
    );
    $$(".strip-card", els.strip).forEach((c) =>
      c.setAttribute("aria-pressed", String(c.dataset.sceneId === id))
    );
    closeBars();
    if (!state.playing && !opts.keepTime) {
      state.time = sceneStart(id);
      updateTransport();
    }
    renderPreview();
    renderActions();
    if (opts.scroll !== false) {
      const card = $(`.scene-card[data-scene-id="${id}"]`, els.sceneList);
      if (card && els.sceneList.scrollHeight > els.sceneList.clientHeight) {
        card.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
      const stripCard = $(`.strip-card[data-scene-id="${id}"]`, els.strip);
      if (stripCard && els.strip.scrollWidth > els.strip.clientWidth) {
        stripCard.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" });
      }
    }
  }

  let raf = null;
  let playBase = 0;
  let playStart = 0;

  function play() {
    if (state.playing) return;
    if (state.time >= totalDuration() - 0.05) state.time = 0;
    state.playing = true;
    playBase = state.time;
    playStart = performance.now();
    $("#btnPlay").innerHTML = icon("pause");
    $("#btnPlay").setAttribute("aria-label", "정지");
    tick();
  }

  function pause() {
    state.playing = false;
    if (raf) cancelAnimationFrame(raf);
    raf = null;
    $("#btnPlay").innerHTML = icon("play");
    $("#btnPlay").setAttribute("aria-label", "재생");
  }

  function tick() {
    if (!state.playing) return;
    const total = totalDuration();
    state.time = playBase + (performance.now() - playStart) / 1000;
    if (state.time >= total) {
      state.time = total;
      updateTransport();
      pause();
      selectScene(scenes[scenes.length - 1].id, { scroll: false, keepTime: true });
      return;
    }
    updateTransport();
    const active = sceneAtTime(state.time);
    if (active && active.id !== state.selectedId) selectScene(active.id, { scroll: false, keepTime: true });
    raf = requestAnimationFrame(tick);
  }

  function sceneAtTime(t) {
    let acc = 0;
    for (const s of scenes) {
      acc += durationOf(s);
      if (t < acc) return s;
    }
    return scenes[scenes.length - 1];
  }

  function seekTo(t) {
    state.time = clamp(t, 0, totalDuration());
    updateTransport();
    const active = sceneAtTime(state.time);
    if (active && active.id !== state.selectedId) selectScene(active.id, { scroll: false, keepTime: true });
  }

  /* ── 6. 대본 편집 ───────────────────────────────────────────── */
  function commitEditor(editor) {
    const scene = byId(editor.dataset.scene);
    if (!scene) return;
    const text = editor.innerText.replace(/\u00a0/g, " ").replace(/\n{3,}/g, "\n\n");
    if (scene.narration[state.lang] === text) return;
    scene.narration[state.lang] = text;
    scene._edited = true;
    const card = editor.closest(".scene-card");
    const len = text.length;
    const chars = $(".chars", card);
    chars.textContent = `${len}자`;
    chars.dataset.warn = String(len > 200);
    $(".scene-dur", card).textContent = `${durationOf(scene).toFixed(1)}s`;
    const dot = $(".scene-rail .dot", card);
    dot.className = "dot dot--info";
    if (state.playing) pause();
    markSaved();
    renderTop();
    renderActions();
    applySubtitle();
  }

  function setLang(lang) {
    if (lang === state.lang) return;
    pause();
    state.lang = lang;
    // 편집 중이던 텍스트를 먼저 확정한다.
    const focused = document.activeElement?.closest?.(".scene-script");
    if (focused) commitEditor(focused);
    renderScenes();
    renderStrip();
    renderTop();
    renderPreview();
    renderActions();
    markSaved();
    toast(
      lang === "en"
        ? "영어 대본으로 전환 · en-US-AndrewMultilingualNeural"
        : "한국어 대본으로 전환 · ko-KR-HyunsuMultilingualNeural",
      { tone: "info" }
    );
  }

  function addScene() {
    const nums = scenes.map((s) => Number(String(s.id).replace(/\D/g, "")) || 0);
    const next = Math.max(0, ...nums) + 1;
    const id = `scene_${String(next).padStart(2, "0")}`;
    const scene = {
      id,
      heading: { ko: "새 씬", en: "New scene" },
      narration: { ko: "", en: "" },
      visual: { ko: "", en: "" },
      mood: "day",
      duration_hint_s: 5,
      _edited: false,
    };
    scenes.push(scene);
    renderScenes();
    renderStrip();
    selectScene(id);
    renderTop();
    renderActions();
    markSaved();
    const editor = $(`.scene-script[data-scene="${id}"]`, els.sceneList);
    if (editor) {
      editor.focus();
      placeCaretEnd(editor);
    }
    toast(`씬 ${String(scenes.length).padStart(2, "0")}을 추가했어요 · 대본을 입력하면 길이가 다시 계산돼요`, { tone: "ok" });
  }

  function deleteScene(id) {
    if (scenes.length <= 1) {
      toast("씬은 하나 이상 있어야 해요", { tone: "wait" });
      return;
    }
    const index = scenes.findIndex((s) => s.id === id);
    const [removed] = scenes.splice(index, 1);
    const nextId = scenes[Math.min(index, scenes.length - 1)].id;
    state.selectedId = nextId;
    renderScenes();
    renderStrip();
    selectScene(nextId);
    renderTop();
    renderActions();
    markSaved();
    toast(`씬 ${String(index + 1).padStart(2, "0")}을 삭제했어요`, {
      tone: "wait",
      action: "되돌리기",
      onAction: () => {
        scenes.splice(index, 0, removed);
        state.selectedId = removed.id;
        renderScenes();
        renderStrip();
        selectScene(removed.id);
        renderTop();
        renderActions();
        markSaved();
        toast("씬을 되돌렸어요", { tone: "ok" });
      },
    });
  }

  function placeCaretEnd(el) {
    const range = document.createRange();
    range.selectNodeContents(el);
    range.collapse(false);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  }

  /* ── 7. 플로팅 툴바 ─────────────────────────────────────────── */
  let openBar = null;

  function positionBar(bar, anchorRect, placeBelow) {
    const wrap = els.stageWrap.getBoundingClientRect();
    const barW = bar.offsetWidth;
    const barH = bar.offsetHeight;
    const center = anchorRect.left + anchorRect.width / 2 - wrap.left;
    const above = anchorRect.top - wrap.top;
    const below = anchorRect.bottom - wrap.top;
    const fitsAbove = above - barH - 12 > 6;
    const goBelow = placeBelow || !fitsAbove;
    bar.dataset.place = goBelow ? "below" : "above";
    bar.style.left = `${clamp(center, barW / 2 + 6, Math.max(barW / 2 + 6, wrap.width - barW / 2 - 6))}px`;
    bar.style.top = `${clamp(goBelow ? below : above, 0, wrap.height)}px`;
  }

  function openTextBar() {
    closeBars();
    els.floatbar.hidden = false;
    els.floatbarPalette.hidden = true;
    els.floatbar.querySelector('[data-act="color"]').setAttribute("aria-expanded", "false");
    positionBar(els.floatbar, els.subtitleText.getBoundingClientRect(), false);
    els.subtitleText.setAttribute("aria-expanded", "true");
    els.floatbar.querySelector('[data-act="font"]').textContent = state.sub.scale < 1 ? "가⁻" : state.sub.scale > 1 ? "가⁺" : "가";
    openBar = "text";
  }

  function openObjBar() {
    closeBars();
    els.objbar.hidden = false;
    const rect = els.objHit.getBoundingClientRect();
    positionBar(els.objbar, rect, false);
    openBar = "obj";
  }

  function closeBars() {
    els.floatbar.hidden = true;
    els.objbar.hidden = true;
    els.subtitleText.setAttribute("aria-expanded", "false");
    openBar = null;
  }

  function cycle(list, current, dir = 1) {
    const i = list.indexOf(current);
    return list[(i + dir + list.length) % list.length];
  }

  function setSubColor(hex, name) {
    state.sub.color = hex;
    state.sub.colorName = name;
    els.stage.style.setProperty("--sub-color", hex);
    $("#paletteChip").textContent = name;
    renderPalette();
  }

  /* ── 8. 다시 뽑기 (시뮬레이션) ───────────────────────────────── */
  async function regenerate(id) {
    if (state.regen[id]) return;
    selectScene(id);
    state.regen[id] = true;
    const card = $(`.scene-card[data-scene-id="${id}"]`);
    if (card) {
      $(".scene-thumb", card).dataset.regen = "true";
      $(".scene-rail .dot", card).className = "dot dot--wait";
    }
    els.stageArt.dataset.regen = "true";
    if (id === state.selectedId) {
      $("#actCut").dataset.busy = "true";
      $("#actCutSub").textContent = "뽑는 중…";
    }
    const bar = $("#actCutBar");
    const started = performance.now();
    const timer = setInterval(() => {
      const p = clamp((performance.now() - started) / 1900, 0, 1);
      bar.style.width = `${Math.round(p * 100)}%`;
      if (id === state.selectedId) $("#actCutSub").textContent = `뽑는 중… ${Math.round(p * 100)}%`;
    }, 80);

    await sleep(1900 + Math.random() * 400);
    clearInterval(timer);
    state.variants[id] = (state.variants[id] || 1) + 1;
    delete state.regen[id];
    bar.style.width = "0%";
    $("#actCut").dataset.busy = "false";
    els.stageArt.dataset.regen = "false";

    const idx = scenes.findIndex((s) => s.id === id);
    const fresh = $(`.scene-card[data-scene-id="${id}"]`);
    if (fresh) {
      const thumb = $(".scene-thumb", fresh);
      thumb.dataset.regen = "false";
      thumb.innerHTML = `${artSVG(byId(id), `card${idx}`)}<span class="scene-dur">${durationOf(byId(id)).toFixed(1)}s</span>`;
      $(".scene-rail .dot", fresh).className = byteDot(byId(id));
    }
    renderStrip();
    renderPreview();
    renderActions();
    toast(`씬 ${sceneNo(id)} 컷을 다시 뽑았어요 · papercraft v${state.variants[id]}`, { tone: "ok" });
  }

  const byteDot = (s) => (s._edited ? "dot dot--info" : "dot dot--ok");

  async function regenerateAll() {
    if (scenes.some((s) => state.regen[s.id])) return;
    scenes.forEach((s) => (state.regen[s.id] = true));
    renderScenes();
    els.stageArt.dataset.regen = "true";
    toast(`컷 ${scenes.length}개를 한 번에 다시 뽑는 중… · 병렬 렌더`, { tone: "info", ms: 1800 });
    await sleep(2200);
    scenes.forEach((s) => {
      state.variants[s.id] = (state.variants[s.id] || 1) + 1;
      delete state.regen[s.id];
    });
    els.stageArt.dataset.regen = "false";
    renderScenes();
    renderStrip();
    renderPreview();
    renderActions();
    toast(`컷 ${scenes.length}개를 새로 뽑았어요 · 6.8초`, { tone: "ok" });
  }

  /* ── 9. 토스트 ──────────────────────────────────────────────── */
  function toast(message, opts = {}) {
    const tone = opts.tone || "ok";
    while (els.toastLayer.children.length >= 2) els.toastLayer.firstElementChild.remove();
    const el = document.createElement("div");
    el.className = "toast";
    el.innerHTML = `<i class="dot dot--${tone}" aria-hidden="true"></i><span>${esc(message)}</span>`;
    if (opts.action) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = opts.action;
      btn.addEventListener("click", () => {
        el.remove();
        opts.onAction?.();
      });
      el.append(btn);
    }
    els.toastLayer.append(el);
    const ms = opts.ms || 3600;
    setTimeout(() => {
      el.style.transition = "opacity .2s, transform .2s";
      el.style.opacity = "0";
      el.style.transform = "translateY(6px)";
      setTimeout(() => el.remove(), 220);
    }, ms);
  }

  /* ── 10. BGM ───────────────────────────────────────────────── */
  const bgmDb = () => -((100 - state.bgm.value) / 100) * 40;

  function syncBgm() {
    const range = $("#bgmRange");
    range.value = String(state.bgm.value);
    range.style.setProperty("--fill", `${state.bgm.value}%`);
    $("#bgmValue").textContent = `${bgmDb().toFixed(1)} dB`;
    $("#bgmDuck").setAttribute("aria-checked", String(state.bgm.duck));
    $("#actBgmSub").textContent = `${bgmDb().toFixed(0)} dB · 덕킹 ${state.bgm.duck ? "켜짐" : "끔"}`;
  }

  function openBgm(anchor) {
    if (!els.bgmPop.hidden) {
      els.bgmPop.hidden = true;
      anchor.setAttribute("aria-expanded", "false");
      return;
    }
    els.bgmPop.hidden = false;
    anchor.setAttribute("aria-expanded", "true");
    syncBgm();
    const s = els.studio.getBoundingClientRect();
    const b = anchor.getBoundingClientRect();
    const w = els.bgmPop.offsetWidth || 240;
    const h = els.bgmPop.offsetHeight || 150;
    els.bgmPop.style.left = `${clamp(b.right - w - s.left, 10, Math.max(10, s.width - w - 10))}px`;
    els.bgmPop.style.top = `${clamp(b.top - s.top - h - 10, 8, s.height - h - 8)}px`;
  }

  function closeBgm() {
    els.bgmPop.hidden = true;
    $("#actBgm").setAttribute("aria-expanded", "false");
  }

  /* ── 11. 대본 시트 (모바일) ─────────────────────────────────── */
  function clearToasts() {
    els.toastLayer.replaceChildren();
  }

  function openSheet() {
    clearToasts();
    const scene = byId(state.selectedId) || scenes[0];
    if (!scene) return;
    state.sheetDraft = { id: scene.id, original: narration(scene) };
    els.sheetText.value = narration(scene);
    $("#sheetTitle").textContent = `씬 ${sceneNo(scene.id)} 대본`;
    $("#sheetNo").textContent = `${scene.id} · ${heading(scene)}`;
    updateSheetCounters();
    els.sheet.dataset.open = "true";
    els.sheetScrim.dataset.open = "true";
    setTimeout(() => els.sheetText.focus(), 240);
  }

  function closeSheet() {
    els.sheet.dataset.open = "false";
    els.sheetScrim.dataset.open = "false";
    state.sheetDraft = null;
  }

  function updateSheetCounters() {
    const text = els.sheetText.value;
    $("#sheetChars").textContent = `${text.length}자`;
    const scene = byId(state.selectedId);
    const d =
      scene && text === narration(scene) && !scene._edited
        ? durationOf(scene)
        : estimateText(text);
    $("#sheetDur").textContent = `${(text.trim() ? d : 0).toFixed(1)}초`;
  }

  function saveSheet() {
    const scene = byId(state.selectedId);
    if (!scene) return;
    const text = els.sheetText.value.replace(/\r/g, "");
    scene.narration[state.lang] = text;
    scene._edited = true;
    closeSheet();
    renderScenes();
    renderStrip();
    renderTop();
    renderPreview();
    renderActions();
    markSaved();
    toast(`씬 ${sceneNo(scene.id)} 대본을 저장했어요`, { tone: "ok" });
  }

  /* ── 12. 내보내기 (시뮬레이션) ───────────────────────────────── */
  const EXPORT_STEPS = [
    { label: "대본 검사 · 씬 / 언어 / 글자 수", ms: 520 },
    { label: "나레이션 TTS · ko-KR-HyunsuMultilingual", ms: 1000 },
    { label: "컷 렌더 · papercraft 2.5D", ms: 1500 },
    { label: "자막 · BGM 합성 · 덕킹", ms: 900 },
    { label: "MP4 마무리 · H.264 / yuv420p", ms: 650 },
  ];

  function renderExportSteps(states) {
    $("#exportSteps").innerHTML = EXPORT_STEPS.map(
      (s, i) =>
        `<div class="export-step" data-state="${states[i] || "idle"}">
           <span class="mark" aria-hidden="true">${states[i] === "done" ? "✓" : states[i] === "active" ? "•" : ""}</span>
           <span>${esc(s.label)}</span>
           <span class="ms">${states[i] === "done" ? `${(s.ms / 1000).toFixed(1)}s` : states[i] === "active" ? "진행 중" : "대기"}</span>
         </div>`
    ).join("");
  }

  async function openExport() {
    pause();
    closeBgm();
    clearToasts();
    const run = ++state.exportRun;
    const states = new Array(EXPORT_STEPS.length).fill("idle");
    renderExportSteps(states);
    $("#exportBar").style.width = "0%";
    $("#exportResult").dataset.ready = "false";
    $("#exportDownload").disabled = true;
    $("#exportDownload").textContent = "폴더 열기";
    els.exportDialog.dataset.open = "true";
    els.exportScrim.dataset.open = "true";
    $("#exportFile").textContent = `output_${state.lang}.mp4`;
    $("#exportSub").textContent = `${state.lang} · 1080×1920 · 30fps · ${totalDuration().toFixed(1)}초`;

    let done = 0;
    for (let i = 0; i < EXPORT_STEPS.length; i++) {
      if (run !== state.exportRun) return;
      states[i] = "active";
      renderExportSteps(states);
      const stepStart = performance.now();
      const duration = EXPORT_STEPS[i].ms;
      $(".export-step[data-state='active']")?.scrollIntoView({ block: "nearest" });
      await new Promise((resolve) => {
        const timer = setInterval(() => {
          if (run !== state.exportRun) {
            clearInterval(timer);
            resolve();
            return;
          }
          const p = clamp((performance.now() - stepStart) / duration, 0, 1);
          $("#exportBar").style.width = `${Math.round(((done + p) / EXPORT_STEPS.length) * 100)}%`;
          if (p >= 1) {
            clearInterval(timer);
            resolve();
          }
        }, 70);
      });
      if (run !== state.exportRun) return;
      states[i] = "done";
      done++;
      renderExportSteps(states);
    }
    $("#exportBar").style.width = "100%";
    $("#exportResult").dataset.ready = "true";
    $("#exportDownload").disabled = false;
    $("#exportSpec").textContent = `1080×1920 · 30fps · H.264 · ${totalDuration().toFixed(1)}초`;
  }

  function closeExport() {
    state.exportRun++;
    els.exportDialog.dataset.open = "false";
    els.exportScrim.dataset.open = "false";
  }

  /* ── 13. 이벤트 연결 ───────────────────────────────────────── */
  function bind() {
    // 씬 카드: 선택 · 인라인 편집 · 컷 다시 뽑기 · 삭제
    els.sceneList.addEventListener("click", (e) => {
      if (e.target.closest('[data-act="add"]')) {
        addScene();
        return;
      }
      const card = e.target.closest(".scene-card");
      if (!card) return;
      const id = card.dataset.sceneId;
      const act = e.target.closest("[data-act]")?.dataset.act;
      if (act === "add") {
        addScene();
        return;
      }
      if (act === "regen") {
        regenerate(id);
        return;
      }
      if (act === "delete") {
        deleteScene(id);
        return;
      }
      if (state.playing) pause();
      if (state.selectedId !== id) selectScene(id, { scroll: false });
    });

    els.sceneList.addEventListener("focusin", (e) => {
      const editor = e.target.closest(".scene-script");
      if (editor && state.selectedId !== editor.dataset.scene) {
        selectScene(editor.dataset.scene, { scroll: false });
      }
    });

    els.sceneList.addEventListener("input", (e) => {
      const editor = e.target.closest(".scene-script");
      if (editor) commitEditor(editor);
    });

    els.sceneList.addEventListener("keydown", (e) => {
      const editor = e.target.closest(".scene-script");
      if (!editor) return;
      if (e.key === "Escape") {
        e.preventDefault();
        editor.blur();
      }
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        e.preventDefault();
        editor.blur();
        toast("대본을 저장했어요", { tone: "ok", ms: 1800 });
      }
    });

    // 스트립
    els.strip.addEventListener("click", (e) => {
      if (e.target.closest("#stripAdd")) {
        addScene();
        return;
      }
      const card = e.target.closest(".strip-card");
      if (!card) return;
      const id = card.dataset.sceneId;
      if (id === state.selectedId) openSheet();
      else {
        if (state.playing) pause();
        selectScene(id);
      }
    });

    $("#btnRegenAll").addEventListener("click", regenerateAll);

    // 언어
    $("#langSeg").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-lang]");
      if (btn) setLang(btn.dataset.lang);
    });
    $("#actLang").addEventListener("click", () => setLang(state.lang === "ko" ? "en" : "ko"));

    // 재생 · 탐색
    $("#btnPlay").addEventListener("click", () => (state.playing ? pause() : play()));
    const scrub = $("#scrub");
    const scrubTo = (clientX) => {
      const r = scrub.getBoundingClientRect();
      const ratio = clamp((clientX - r.left) / r.width, 0, 1);
      seekTo(ratio * totalDuration());
    };
    scrub.addEventListener("pointerdown", (e) => {
      scrub.setPointerCapture(e.pointerId);
      scrubTo(e.clientX);
    });
    scrub.addEventListener("pointermove", (e) => {
      if (e.buttons === 1) scrubTo(e.clientX);
    });
    scrub.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight") seekTo(state.time + 1);
      if (e.key === "ArrowLeft") seekTo(state.time - 1);
    });

    // 프리뷰: 자막 · 오브젝트 · 툴바
    els.subtitleText.addEventListener("click", (e) => {
      e.stopPropagation();
      openBar === "text" ? closeBars() : openTextBar();
    });
    els.subtitleText.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openTextBar();
      }
    });
    els.objHit.addEventListener("click", (e) => {
      e.stopPropagation();
      openBar === "obj" ? closeBars() : openObjBar();
    });

    els.floatbar.addEventListener("click", (e) => {
      e.stopPropagation();
      const btn = e.target.closest("[data-act]");
      if (!btn) return;
      const act = btn.dataset.act;
      if (act === "font") {
        state.sub.scale = cycle([0.9, 1, 1.12], Math.round(state.sub.scale * 100) / 100);
        els.stage.style.setProperty("--sub-scale", String(state.sub.scale));
        btn.textContent = state.sub.scale < 1 ? "가⁻" : state.sub.scale > 1 ? "가⁺" : "가";
        openTextBar();
      }
      if (act === "color") {
        const willOpen = els.floatbarPalette.hidden;
        els.floatbarPalette.hidden = !willOpen;
        btn.setAttribute("aria-expanded", String(willOpen));
        positionBar(els.floatbar, els.subtitleText.getBoundingClientRect(), false);
      }
      if (act === "pos") {
        state.sub.pos = cycle(["bottom", "middle", "top"], state.sub.pos);
        els.subtitle.dataset.pos = state.sub.pos;
        els.stage.setAttribute("data-sub-pos", state.sub.pos);
        openTextBar();
      }
      if (act === "delete") {
        state.sub.hidden = true;
        els.stage.dataset.subHidden = "true";
        closeBars();
        toast("자막을 숨겼어요", {
          tone: "wait",
          action: "되돌리기",
          onAction: () => {
            state.sub.hidden = false;
            els.stage.dataset.subHidden = "false";
            toast("자막을 다시 켰어요", { tone: "ok" });
          },
        });
      }
    });

    els.floatbarPalette.addEventListener("click", (e) => {
      const sw = e.target.closest(".swatch");
      if (!sw) return;
      setSubColor(sw.dataset.color, sw.dataset.name);
      els.floatbarPalette.hidden = true;
      openTextBar();
    });

    els.objbar.addEventListener("click", (e) => {
      e.stopPropagation();
      const btn = e.target.closest("[data-obj-act]");
      if (!btn) return;
      const act = btn.dataset.objAct;
      const obj = $(".obj", els.stageArt);
      if (act === "scale") {
        state.obj.scale = cycle([1, 1.15, 0.86], state.obj.scale);
        if (obj) obj.style.transform = `translate(0px, ${state.obj.offset}px) scale(${state.obj.scale})`;
        openObjBar();
      }
      if (act === "pos") {
        state.obj.offset = cycle([0, -22, 22], state.obj.offset);
        if (obj) obj.style.transform = `translate(0px, ${state.obj.offset}px) scale(${state.obj.scale})`;
        openObjBar();
      }
      if (act === "delete") {
        state.obj.hidden = true;
        els.stage.dataset.objHidden = "true";
        if (obj) obj.style.display = "none";
        closeBars();
        toast(`${objectName(state.selectedId)} 오브젝트를 숨겼어요`, {
          tone: "wait",
          action: "되돌리기",
          onAction: () => {
            state.obj.hidden = false;
            els.stage.dataset.objHidden = "false";
            const fresh = $(".obj", els.stageArt);
            if (fresh) fresh.style.display = "";
            toast("오브젝트를 다시 켰어요", { tone: "ok" });
          },
        });
      }
    });

    // 바깥 클릭 · ESC
    document.addEventListener("click", (e) => {
      if (openBar && !e.target.closest(".floatbar") && !e.target.closest("#subtitleText") && !e.target.closest("#objHit")) {
        closeBars();
      }
      if (!els.bgmPop.hidden && !e.target.closest("#bgmPop") && !e.target.closest("#actBgm")) {
        closeBgm();
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (els.exportDialog.dataset.open === "true") closeExport();
      else if (els.sheet.dataset.open === "true") closeSheet();
      else if (!els.bgmPop.hidden) closeBgm();
      else closeBars();
    });

    // 액션 버튼
    $("#actCut").addEventListener("click", () => regenerate(state.selectedId));
    $("#actBgm").addEventListener("click", (e) => openBgm(e.currentTarget));
    $("#actExport").addEventListener("click", openExport);

    $("#paletteRow").addEventListener("click", (e) => {
      const sw = e.target.closest(".swatch");
      if (sw) setSubColor(sw.dataset.color, sw.dataset.name);
    });

    // BGM 팝오버
    $("#bgmRange").addEventListener("input", (e) => {
      state.bgm.value = Number(e.target.value);
      syncBgm();
    });
    $("#bgmDuck").addEventListener("click", () => {
      state.bgm.duck = !state.bgm.duck;
      syncBgm();
    });

    // 모바일 시트
    $("#btnScriptSheet").addEventListener("click", openSheet);
    $("#sheetClose").addEventListener("click", closeSheet);
    $("#sheetCancel").addEventListener("click", closeSheet);
    $("#sheetScrim").addEventListener("click", closeSheet);
    $("#sheetText").addEventListener("input", updateSheetCounters);
    $("#sheetSave").addEventListener("click", saveSheet);

    // 내보내기
    $("#exportClose").addEventListener("click", closeExport);
    $("#exportCancel").addEventListener("click", closeExport);
    $("#exportScrim").addEventListener("click", closeExport);
    $("#exportDownload").addEventListener("click", () => {
      toast("프로토타입이라 실제 인코딩은 하지 않아요 · CLI: python -m src build --script story.json --lang ko", {
        tone: "info",
        ms: 6000,
      });
    });

    // 웹 / 모바일 미리보기
    $$(".seg-view button").forEach((btn) =>
      btn.addEventListener("click", () => {
        const view = btn.dataset.view;
        els.appFrame.dataset.view = view;
        $$(".seg-view button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === view)));
        closeBars();
        closeBgm();
        if (view === "mobile") toast("모바일 390×844 미리보기", { tone: "info", ms: 1600 });
      })
    );
  }

  /* ── 14. 시작 ──────────────────────────────────────────────── */
  function init() {
    renderScenes();
    renderStrip();
    renderTop();
    renderPalette();
    renderPreview();
    renderActions();
    syncBgm();
    bind();
    selectScene(scenes[0].id, { scroll: false });
    markSaved();
    // 첫 방문에 조작 힌트 한 번
    setTimeout(() => {
      toast("자막이나 오브젝트를 눌러 보세요 · 캔바식 툴바가 떠요", { tone: "info", ms: 5000 });
    }, 900);
  }

  init();
})();
