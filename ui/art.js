/* ==========================================================================
   쇼츠 스튜디오 · 종이 디오라마 아트 (렌더러 산출물 대역)
   --------------------------------------------------------------------------
   실제 제품에서는 이 자리에 papercraft 렌더러의 스틸(1080×1920)이 들어간다.
   정적 UI 검증용으로 같은 팔레트의 인라인 SVG를 만들어 쓴다.

     StudioArt.svg(scene, { lang, variant, profile })
       scene   : { id, heading, visual, mood }
       variant : 1부터. 짝수면 달 위치·번개 위치가 살짝 달라진다(컷 다시 뽑기 흉내).
       profile : "product_promo" 면 상품 스튜디오 아트로 간다.

   외부 의존 없음. index.html 에서 art.js -> studio.js 순서로 부른다.
   ========================================================================== */
(function () {
  "use strict";

  const esc = (v) =>
    String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /* 씬 id 별 아트 종류. 대본 id 가 달라지면 제목 글자로 고른다. */
  const KIND_BY_ID = { scene_01: "olympus", scene_02: "head", scene_03: "athena" };

  function kindOf(scene, profile) {
    // 프로필이 상품·판촉이면 씬 id 와 상관없이 상품 스튜디오 아트를 쓴다.
    if (String(profile || "").indexOf("promo") >= 0) return "promo";
    if (KIND_BY_ID[scene && scene.id]) return KIND_BY_ID[scene.id];
    const seedty = `${(scene && scene.id) || ""}${(scene && scene.heading) || ""}`;
    let hash = 0;
    for (let i = 0; i < seedty.length; i += 1) hash = (hash * 31 + seedty.charCodeAt(i)) % 9973;
    return ["olympus", "head", "athena"][hash % 3];
  }

  const text = (value, lang) => {
    if (typeof value === "string") return value;
    if (!value) return "";
    return value[lang] || value.ko || value.en || Object.values(value)[0] || "";
  };

  function olympusArt(uid, v, label) {
    const flip = v % 2 === 0;
    const moonX = flip ? 236 : 268;
    const moonY = flip ? 118 : 140;
    const moonR = flip ? 40 : 46;
    const flecks = [[64, 486], [286, 502], [118, 538], [244, 556], [176, 512]];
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
        ${flecks.map(([x, y], i) => `<rect x="${x}" y="${y}" width="7" height="4" rx="1" transform="rotate(${i * 17 - 18} ${x} ${y})"/>`).join("")}
      </g>
    </svg>`;
  }

  function headArt(uid, v, label) {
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

  /* 상품·판촉 프로필 — 클립 위에 자막을 얹는 자리를 보여 주는 스튜디오 아트 */
  function promoArt(uid, v, label) {
    const lift = v % 2 === 0 ? 16 : 0;
    return `<svg viewBox="0 0 360 640" preserveAspectRatio="xMidYMid slice" role="img" aria-label="${esc(label)} · 상품 클립">
      <defs>
        <linearGradient id="${uid}-bg" x1="0" y1="0" x2=".4" y2="1">
          <stop offset="0" stop-color="#fbf9f4"/><stop offset=".55" stop-color="#efeae0"/><stop offset="1" stop-color="#dcd5c8"/>
        </linearGradient>
        <radialGradient id="${uid}-key" cx=".34" cy=".22" r=".7">
          <stop offset="0" stop-color="#fff3d1" stop-opacity=".95"/><stop offset="1" stop-color="#fff3d1" stop-opacity="0"/>
        </radialGradient>
        <filter id="${uid}-sh" x="-30%" y="-30%" width="170%" height="170%">
          <feDropShadow dx="0" dy="12" stdDeviation="12" flood-color="#5d5346" flood-opacity=".3"/>
        </filter>
        <filter id="${uid}-shs" x="-40%" y="-40%" width="180%" height="180%">
          <feDropShadow dx="0" dy="5" stdDeviation="5" flood-color="#5d5346" flood-opacity=".26"/>
        </filter>
      </defs>
      <rect width="360" height="640" fill="url(#${uid}-bg)"/>
      <rect width="360" height="640" fill="url(#${uid}-key)"/>
      <g opacity=".5" stroke="#b7b0a3" stroke-width="1">
        <path d="M0 96H360"/><path d="M0 560H360"/>
      </g>
      <ellipse cx="184" cy="${512 + lift}" rx="128" ry="26" fill="#b7b0a3" opacity=".55"/>
      <g filter="url(#${uid}-sh)">
        <rect x="${78 + (v % 2) * 8}" y="${236 - lift}" width="204" height="256" rx="22" fill="#2f3b52"/>
        <rect x="${92 + (v % 2) * 8}" y="${252 - lift}" width="176" height="120" rx="12" fill="#3d4a63"/>
        <rect x="${108 + (v % 2) * 8}" y="${276 - lift}" width="144" height="10" rx="5" fill="#f7f4ee" opacity=".9"/>
        <rect x="${108 + (v % 2) * 8}" y="${298 - lift}" width="104" height="8" rx="4" fill="#f7f4ee" opacity=".55"/>
        <rect x="${108 + (v % 2) * 8}" y="${318 - lift}" width="120" height="8" rx="4" fill="#f7f4ee" opacity=".35"/>
        <rect x="${92 + (v % 2) * 8}" y="${392 - lift}" width="80" height="34" rx="8" fill="#e8503a"/>
        <rect x="${180 + (v % 2) * 8}" y="${392 - lift}" width="88" height="34" rx="8" fill="#1f9d75" opacity=".92"/>
        <rect x="${92 + (v % 2) * 8}" y="${442 - lift}" width="176" height="6" rx="3" fill="#ffffff" opacity=".28"/>
        <rect x="${92 + (v % 2) * 8}" y="${456 - lift}" width="118" height="6" rx="3" fill="#ffffff" opacity=".18"/>
      </g>
      <g filter="url(#${uid}-shs)">
        <circle cx="${298 - (v % 2) * 10}" cy="${206 - lift}" r="34" fill="#ffffff"/>
        <circle cx="${298 - (v % 2) * 10}" cy="${206 - lift}" r="34" fill="none" stroke="#e8503a" stroke-width="3"/>
        <path d="M${284 - (v % 2) * 10} ${206 - lift}h20" stroke="#e8503a" stroke-width="5" stroke-linecap="round"/>
        <path d="M${294 - (v % 2) * 10} ${196 - lift}v20" stroke="#e8503a" stroke-width="5" stroke-linecap="round"/>
      </g>
      <g opacity=".9">
        <rect x="42" y="572" width="276" height="3" rx="1.5" fill="#b7b0a3"/>
        <rect x="42" y="572" width="${120 + (v % 3) * 34}" height="3" rx="1.5" fill="#e8503a"/>
      </g>
    </svg>`;
  }

  function svg(scene, options) {
    const opts = options || {};
    const id = String((scene && scene.id) || "scene") + "-" + (opts.variant || 1);
    const uid = id.replace(/[^a-z0-9]/gi, "");
    const label = text(scene && (scene.heading || scene.title), opts.lang || "ko") || "씬";
    const kind = kindOf(scene, opts.profile);
    const v = Math.max(1, Number(opts.variant) || 1);
    if (kind === "olympus") return olympusArt(uid, v, label);
    if (kind === "athena") return athenaArt(uid, v, label);
    if (kind === "promo") return promoArt(uid, v, label);
    return headArt(uid, v, label);
  }

  window.StudioArt = { svg, kindOf, esc };
})();
