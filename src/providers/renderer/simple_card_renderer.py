"""의존성 없는 기본 렌더러: Pillow 로 9:16 종이 질감 테스트 컷을 만든다.

목적은 두 가지다.
1. 아트가 아직 없어도 파이프라인 전체(나레이션 길이 -> 장면 길이 -> 자막 -> mp4)를 검증한다.
2. 종이인형 프로필의 색/질감/타이포 방향을 싸게 미리 본다. 이후 ``papercraft`` 어댑터가
   같은 팔레트와 같은 장면 계약을 받아 실제 3D 종이 디오라마로 대체한다.

필요한 것: Pillow (+ 클립까지 만들면 ffmpeg). 폰트는 시스템에서 찾고, 없으면 Pillow 기본 폰트로
떨어진다(한글은 CJK 폰트가 있어야 한다 - README 참고).
"""

from __future__ import annotations

import math
import os
import random
import warnings
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from ...profile import DEFAULT_PALETTE, hex_to_rgb, mix, shade, tint
from .base import RenderRequest, VisualRenderer

FONT_SUFFIXES = (".ttf", ".otf", ".ttc", ".otc")
FONT_DIRS = [
    "/usr/share/fonts",
    "/usr/local/share/fonts",
    "~/.fonts",
    "~/.local/share/fonts",
    "/System/Library/Fonts",
    "/Library/Fonts",
    "C:/Windows/Fonts",
    "~/AppData/Local/Microsoft/Windows/Fonts",
]
SERIF_HINTS = ("notoserifkr", "notoserifcjk", "notoserif", "nanummyeongjo", "maruburi", "applemyungjo", "batang", "sourcehanserif", "dejavuserif", "liberationserif")
SANS_HINTS = ("notosanskr", "notosanscjk", "notosans", "nanumgothic", "applesdgothic", "malgun", "sourcehansans", "dejavusans", "liberationsans", "wqy")
CJK_HINTS = ("kr", "cjk", "gothic", "myeongjo", "batang", "malgun", "nanum", "wqy", "zenhei", "unifont")


class SimpleCardRenderer(VisualRenderer):
    """장면 텍스트를 종이 카드에 얹은 9:16 테스트 컷."""

    name = "simple_card"

    def __init__(self, options: dict | None = None) -> None:
        super().__init__(options)
        self.serif_hint = str(self.options.get("serif_font") or "")
        self.sans_hint = str(self.options.get("sans_font") or "")
        self.footer_text = str(self.options.get("footer_text") or "")
        self.heading_size = int(self.options.get("heading_size", 108))
        self.body_size = int(self.options.get("body_size", 40))
        self.show_narration = bool(self.options.get("show_narration", True))

    def available(self) -> tuple[bool, str]:
        return True, f"Pillow {getattr(Image, '__version__', '')}"

    # ------------------------------------------------------------------ 공개
    def render_still(self, req: RenderRequest) -> Path:
        palette = {**DEFAULT_PALETTE, **req.palette}
        width, height = req.size
        rng = random.Random(f"{req.scene.id}|{req.lang}|{req.index}")
        canvas = self._paper(width, height, palette, rng)
        self._diorama(canvas, palette, rng)
        draw = ImageDraw.Draw(canvas, "RGBA")

        self._header(draw, req, palette)
        card = self._card_box(width, height)
        self._card_sheet(canvas, card, palette)
        draw = ImageDraw.Draw(canvas, "RGBA")

        asset = self._asset_path(req)
        if asset:
            self._card_with_asset(canvas, card, asset, req, palette)
        else:
            self._card_text(draw, card, req, palette)
        draw = ImageDraw.Draw(canvas, "RGBA")
        self._progress(draw, req, palette, card)
        self._footer(draw, req, palette)

        if req.options.get("grain_overlay", True):
            canvas = self._finish_grain(canvas, rng)

        out = req.out_path(".png")
        out.parent.mkdir(parents=True, exist_ok=True)
        canvas.convert("RGB").save(out, "PNG", optimize=True)
        return out

    # ------------------------------------------------------------- 종이 바탕
    def _paper(self, width: int, height: int, palette: dict[str, str], rng: random.Random) -> Image.Image:
        page = palette["page"]
        canvas = Image.new("RGB", (width, height), hex_to_rgb(page))

        # 결(grain): 저주파 노이즈를 아주 옅게 깐다.
        noise = Image.effect_noise((width, height), 18)
        dark = Image.new("RGB", (width, height), hex_to_rgb(shade(page, 0.16, palette["ink"])))
        light = Image.new("RGB", (width, height), hex_to_rgb(tint(page, 0.45)))
        mask = noise.point(lambda v: int(max(0, v - 128) * 0.32))
        canvas = Image.composite(light, canvas, mask)
        mask_dark = noise.point(lambda v: int(max(0, 127 - v) * 0.34))
        canvas = Image.composite(dark, canvas, mask_dark)

        # 섬유: 짧은 선을 흩뿌린다.
        fibers = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        fdraw = ImageDraw.Draw(fibers)
        count = (width * height) // 2600
        for _ in range(count):
            x, y = rng.uniform(0, width), rng.uniform(0, height)
            length = rng.uniform(6, 34)
            angle = rng.uniform(-0.35, 0.35)
            colour = shade(page, rng.uniform(0.05, 0.18)) if rng.random() < 0.6 else tint(page, 0.5)
            alpha = int(rng.uniform(10, 34))
            fdraw.line(
                [(x, y), (x + length * math.cos(angle), y + length * math.sin(angle))],
                fill=(*hex_to_rgb(colour), alpha),
                width=1,
            )
        canvas = Image.alpha_composite(canvas.convert("RGBA"), fibers).convert("RGB")

        # 비네트: 가장자리를 살짝 눌러 종이 위에 빛이 떨어진 느낌.
        radial = Image.radial_gradient("L").resize((width, height), Image.BILINEAR)
        vignette_mask = radial.point(lambda v: int((v / 255.0) ** 2 * 78))
        vignette = Image.new("RGB", (width, height), hex_to_rgb(shade(page, 0.4, palette["ink"])))
        return Image.composite(vignette, canvas, vignette_mask).convert("RGBA")

    def _diorama(self, canvas: Image.Image, palette: dict[str, str], rng: random.Random) -> None:
        """화면 아래쪽에 종이 레이어(언덕)를 겹쳐 디오라마 느낌을 준다."""
        width, height = canvas.size
        draw = ImageDraw.Draw(canvas, "RGBA")

        # 해/달: 카드 뒤 위쪽에 작은 종이 원.
        sun_r = int(width * 0.075)
        sx, sy = int(width * 0.80), int(height * 0.105)
        draw.ellipse(
            [sx - sun_r + 6, sy - sun_r + 10, sx + sun_r + 6, sy + sun_r + 10],
            fill=(*hex_to_rgb(shade(palette["ground_dark"], 0.45, palette["ink"])), 60),
        )
        draw.ellipse([sx - sun_r, sy - sun_r, sx + sun_r, sy + sun_r], fill=hex_to_rgb(palette["leak"]))
        draw.arc(
            [sx - sun_r, sy - sun_r, sx + sun_r, sy + sun_r],
            start=200,
            end=340,
            fill=(*hex_to_rgb(tint(palette["leak"], 0.55)), 190),
            width=max(3, sun_r // 14),
        )

        layers = [
            (0.755, 26, palette["ground_light"]),
            (0.815, 34, mix(palette["ground_light"], palette["ground_dark"], 0.55)),
            (0.885, 30, palette["ground_dark"]),
        ]
        for depth, (baseline_ratio, amplitude, tone) in enumerate(layers):
            baseline = height * baseline_ratio
            phase = rng.uniform(0, math.tau)
            points = [(0, height)]
            for x in range(0, width + 24, 24):
                wave = math.sin(x / width * math.tau * 1.4 + phase) * amplitude
                wave += math.sin(x / width * math.tau * 3.1 + phase * 1.7) * amplitude * 0.32
                points.append((x, baseline + wave))
            points.append((width, height))
            draw.polygon(points, fill=hex_to_rgb(tone))
            draw.line(points[1:-1], fill=(*hex_to_rgb(shade(tone, 0.35, palette["ink"])), 210), width=3 + depth)

    # ------------------------------------------------------------------ 카드
    def _card_box(self, width: int, height: int) -> tuple[int, int, int, int]:
        margin = int(width * 0.076)
        top = int(height * 0.195)
        bottom = int(height * 0.735)
        return (margin, top, width - margin, bottom)

    def _card_sheet(self, canvas: Image.Image, card: tuple[int, int, int, int], palette: dict[str, str]) -> None:
        x0, y0, x1, y1 = card
        radius = int((x1 - x0) * 0.055)
        shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow)
        sdraw.rounded_rectangle(
            [x0 - 4, y0 + 16, x1 + 4, y1 + 26],
            radius=radius,
            fill=(*hex_to_rgb(palette["ink"]), 96),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(28))
        canvas.alpha_composite(shadow)

        draw = ImageDraw.Draw(canvas, "RGBA")
        # 뒤판(살짝 큰 종이) -> 잘린 단면
        draw.rounded_rectangle(
            [x0 - 10, y0 - 10, x1 + 10, y1 + 12],
            radius=radius + 8,
            fill=hex_to_rgb(palette["page_dark"]),
            outline=(*hex_to_rgb(shade(palette["page_dark"], 0.4, palette["ink"])), 220),
            width=2,
        )
        # 앞판
        draw.rounded_rectangle(
            [x0, y0, x1, y1],
            radius=radius,
            fill=hex_to_rgb(palette["ground_light"]),
            outline=(*hex_to_rgb(shade(palette["ground_light"], 0.45, palette["ink"])), 235),
            width=3,
        )
        # 빛 받는 위쪽 모서리 하이라이트
        draw.arc(
            [x0 + 4, y0 + 4, x1 - 4, y0 + radius * 2],
            start=185,
            end=355,
            fill=(*hex_to_rgb(palette["edge_light"]), 150),
            width=3,
        )

    def _card_with_asset(
        self,
        canvas: Image.Image,
        card: tuple[int, int, int, int],
        asset: Path,
        req: RenderRequest,
        palette: dict[str, str],
    ) -> None:
        """장면 아트가 있으면 카드 안을 그림으로 채우고 아래에 종이 라벨을 얹는다."""
        x0, y0, x1, y1 = card
        inset = 18
        box = (x0 + inset, y0 + inset, x1 - inset, y1 - inset)
        radius = int((x1 - x0) * 0.045)
        try:
            image = Image.open(asset).convert("RGB")
            image = ImageOps.fit(image, (box[2] - box[0], box[3] - box[1]), method=Image.LANCZOS)
        except Exception as exc:  # 아트를 못 읽으면 텍스트 레이아웃으로 되돌린다.
            warnings.warn(f"장면 아트를 읽지 못했습니다({asset}): {exc}")
            self._card_text(ImageDraw.Draw(canvas, "RGBA"), card, req, palette)
            return
        mask = Image.new("L", image.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, image.size[0] - 1, image.size[1] - 1], radius=radius, fill=255)
        canvas.paste(image, box[:2], mask)

        draw = ImageDraw.Draw(canvas, "RGBA")
        draw.rounded_rectangle(box, radius=radius, outline=(*hex_to_rgb(palette["ink"]), 160), width=3)

        # 아래쪽 종이 라벨
        label_h = int((box[3] - box[1]) * 0.34)
        label = [box[0] + 26, box[3] - label_h - 26, box[2] - 26, box[3] - 26]
        draw.rounded_rectangle(label, radius=radius // 2, fill=(*hex_to_rgb(palette["page"]), 238))
        draw.line(
            [(label[0] + 24, label[1] + 1), (label[2] - 24, label[1] + 1)],
            fill=(*hex_to_rgb(palette["accent"]), 220),
            width=5,
        )
        heading = req.scene.heading_for(req.lang, req.fallback_lang) or req.script_title
        font = self._font("serif", max(48, int(label_h * 0.34)))
        self._text_wrapped(
            draw,
            heading,
            font,
            (label[0] + 28, label[1] + 34, label[2] - 28, label[3] - 24),
            palette["ink"],
            max_lines=2,
            line_gap=6,
        )

    def _card_text(
        self,
        draw: ImageDraw.ImageDraw,
        card: tuple[int, int, int, int],
        req: RenderRequest,
        palette: dict[str, str],
    ) -> None:
        x0, y0, x1, y1 = card
        pad = int((x1 - x0) * 0.085)
        left, right = x0 + pad, x1 - pad
        ink = palette["ink"]
        accent = palette["accent"]

        # 키커: 장면 번호 + 시리즈 라벨
        kicker_font = self._font("sans", max(22, int((x1 - x0) * 0.032)))
        kicker = f"SCENE {req.index + 1:02d} / {req.total:02d}"
        series = str(req.options.get("series_label") or "").strip()
        cursor_y = y0 + pad
        self._tracked(draw, (left, cursor_y), kicker, kicker_font, accent, tracking=4)
        if series:
            self._tracked(
                draw,
                (right - self._tracked_width(series, kicker_font, 4), cursor_y),
                series.upper(),
                kicker_font,
                shade(palette["ground_light"], 0.55, ink),
                tracking=4,
            )

        # 제목
        heading = req.scene.heading_for(req.lang, req.fallback_lang) or req.script_title
        area_top = cursor_y + int((y1 - y0) * 0.07)
        area_bottom = y1 - int((y1 - y0) * 0.58)
        font, lines, line_h = self._fit_heading(heading, left, right, area_top, area_bottom, ink)
        y = area_top
        for line in lines:
            self._text(draw, (left, y), line, font, ink)
            y += line_h

        # 액센트 규칙선
        rule_y = y + int(line_h * 0.34)
        draw.line([(left, rule_y), (left + (x1 - x0) * 0.16, rule_y)], fill=accent, width=6)
        diamond = int((x1 - x0) * 0.012)
        cx = left + (x1 - x0) * 0.16 + diamond * 2
        draw.polygon(
            [(cx, rule_y - diamond), (cx + diamond, rule_y), (cx, rule_y + diamond), (cx - diamond, rule_y)],
            fill=accent,
        )

        # 나레이션 발췌: 남는 높이에 맞춰 폰트를 줄여 3줄 이상 보이게 한다.
        meta_font = self._font("sans", max(22, int((x1 - x0) * 0.028)))
        meta_y = y1 - pad - max(10, int((x1 - x0) * 0.012))
        body_top = rule_y + int((y1 - y0) * 0.04)
        body_bottom = meta_y - int((y1 - y0) * 0.30)
        body_size = self.body_size
        while body_size > 28 and (body_size * 1.55) * 3 > (body_bottom - body_top):
            body_size -= 2
        body_line_h = int(body_size * 1.55)
        max_body_lines = max(2, int(max(1, body_bottom - body_top) // body_line_h))
        used_lines = 0
        if self.show_narration:
            body_text = _excerpt(
                (req.subtitle_text or req.scene.narration.resolve(req.lang, req.fallback_lang)).strip(),
                limit=160 if req.lang.split("-")[0] in {"ko", "ja", "zh"} else 130,
            )
            body_font = self._font("sans", body_size)
            used_lines = self._text_wrapped(
                draw,
                body_text,
                body_font,
                (left, body_top, right, body_bottom),
                shade(palette["ground_light"], 0.78, ink),
                max_lines=max_body_lines,
                line_gap=body_line_h - body_size,
            )

        # 남는 공간에는 장면 표지(종이 인장)를 놓아 카드가 비어 보이지 않게 한다.
        text_end = body_top + max(0, used_lines) * body_line_h
        emblem_top = text_end + int((y1 - y0) * 0.03)
        emblem_bottom = meta_y - int((y1 - y0) * 0.07)
        if emblem_bottom - emblem_top > (x1 - x0) * 0.14:
            self._emblem(draw, (left, emblem_top, right, emblem_bottom), heading, palette)

        # 카드 하단 메타 줄
        draw.line(
            [(left, meta_y - int((x1 - x0) * 0.05)), (right, meta_y - int((x1 - x0) * 0.05))],
            fill=(*hex_to_rgb(shade(palette["ground_light"], 0.3, ink)), 110),
            width=2,
        )
        chip_text = req.lang.upper()
        chip_w = self._text_width(chip_text, meta_font) + 34
        draw.rounded_rectangle(
            [left, meta_y - 8, left + chip_w, meta_y + 26],
            radius=12,
            fill=accent,
        )
        self._text(draw, (left + 17, meta_y - 4), chip_text, meta_font, palette["page"])
        duration = f"{req.duration_s:05.2f}s"
        self._text(
            draw,
            (right - self._text_width(duration, meta_font), meta_y - 4),
            duration,
            meta_font,
            shade(palette["ground_light"], 0.6, ink),
        )

    # ---------------------------------------------------------------- 장식부
    def _header(self, draw: ImageDraw.ImageDraw, req: RenderRequest, palette: dict[str, str]) -> None:
        width = req.width
        text = (req.script_title or "").strip()
        if not text:
            return
        x = int(width * 0.076)
        max_w = width * 0.54
        size = max(22, int(width * 0.024))
        font = self._font("sans", size)
        tracking = 6.0
        while size > 16 and self._tracked_width(text, font, tracking) > max_w:
            size = int(size * 0.92)
            font = self._font("sans", size)
            tracking = max(3.0, tracking * 0.94)
        if self._tracked_width(text, font, tracking) > max_w:
            text = text[: max(4, int(len(text) * max_w / self._tracked_width(text, font, tracking)) - 1)] + "…"
        y = int(req.height * 0.095)
        self._tracked(draw, (x, y), text, font, shade(palette["page"], 0.55, palette["ink"]), tracking=tracking)
        line_y = y + int(width * 0.05)
        draw.line(
            [(x, line_y), (x + int(width * 0.12), line_y)],
            fill=(*hex_to_rgb(shade(palette["page"], 0.35, palette["ink"])), 160),
            width=2,
        )

    def _emblem(
        self,
        draw: ImageDraw.ImageDraw,
        box: tuple[int, int, int, int],
        text: str,
        palette: dict[str, str],
    ) -> None:
        """장면 제목의 첫 글자를 종이 인장처럼 찍어 빈 공간을 채운다."""
        left, top, right, bottom = box
        cx = (left + right) / 2
        cy = (top + bottom) / 2
        radius = min((right - left) * 0.16, (bottom - top) * 0.44)
        if radius < 40:
            return
        draw.ellipse(
            [cx - radius + 6, cy - radius + 10, cx + radius + 6, cy + radius + 10],
            fill=(*hex_to_rgb(palette["ink"]), 40),
        )
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=hex_to_rgb(palette["page"]))
        draw.ellipse(
            [cx - radius, cy - radius, cx + radius, cy + radius],
            outline=hex_to_rgb(palette["accent"]),
            width=max(2, int(radius * 0.035)),
        )
        draw.ellipse(
            [cx - radius * 0.86, cy - radius * 0.86, cx + radius * 0.86, cy + radius * 0.86],
            outline=(*hex_to_rgb(shade(palette["ground_light"], 0.35, palette["ink"])), 150),
            width=2,
        )
        letter = next((char for char in text.strip() if not char.isspace()), "")
        if not letter:
            return
        size = int(radius * 1.05)
        font = self._font("serif", size, bold=True)
        while self._text_width(letter, font) > radius * 1.35 and size > 30:
            size = int(size * 0.9)
            font = self._font("serif", size, bold=True)
        width = self._text_width(letter, font)
        height = font.size if hasattr(font, "size") else size
        self._text(draw, (cx - width / 2, cy - height * 0.72), letter, font, palette["subject_dark"])

    def _progress(
        self,
        draw: ImageDraw.ImageDraw,
        req: RenderRequest,
        palette: dict[str, str],
        card: tuple[int, int, int, int],
    ) -> None:
        total = max(1, req.total)
        seg_w = min(64, int(req.width * 0.055))
        gap = 14
        widths = [seg_w * (1.7 if i == req.index else 1.0) for i in range(total)]
        width_total = sum(widths) + (total - 1) * gap
        x = (req.width - width_total) / 2
        y = card[3] + int(req.height * 0.022)
        for i in range(total):
            active = i == req.index
            draw.rounded_rectangle(
                [x, y, x + widths[i], y + 10],
                radius=5,
                fill=hex_to_rgb(palette["accent"] if active else mix(palette["ground_dark"], palette["page"], 0.35)),
            )
            x += widths[i] + gap

    def _footer(self, draw: ImageDraw.ImageDraw, req: RenderRequest, palette: dict[str, str]) -> None:
        if not self.footer_text:
            return
        font = self._font("sans", max(20, int(req.width * 0.021)))
        text = self.footer_text.upper()
        self._tracked(
            draw,
            ((req.width - self._tracked_width(text, font, 6)) / 2, int(req.height * 0.945)),
            text,
            font,
            tint(palette["page"], 0.15),
            tracking=6,
        )

    def _finish_grain(self, canvas: Image.Image, rng: random.Random) -> Image.Image:
        """마지막에 아주 옅은 노이즈를 한 겹 더해 인쇄물 느낌을 살린다."""
        rgb = canvas.convert("RGB")
        noise = Image.effect_noise(rgb.size, 9).convert("L")
        overlay = ImageOps.colorize(noise, (18, 12, 8), (255, 250, 238)).convert("RGB")
        return Image.blend(rgb, ImageChops.multiply(rgb, overlay), 0.08)

    # ------------------------------------------------------------------ 텍스트
    def _fit_heading(
        self,
        text: str,
        left: int,
        right: int,
        top: int,
        bottom: int,
        ink: str,
    ) -> tuple[ImageFont.FreeTypeFont, list[str], int]:
        max_w = right - left
        max_h = bottom - top
        size = self.heading_size
        while size > 40:
            font = self._font("serif", size, bold=True)
            lines = self._wrap(text, font, max_w)
            line_h = int(size * 1.22)
            if len(lines) <= 3 and len(lines) * line_h <= max_h:
                return font, lines, line_h
            size = int(size * 0.9)
        font = self._font("serif", 40, bold=True)
        lines = self._wrap(text, font, max_w)[:4]
        return font, lines, int(40 * 1.22)

    def _wrap(self, text: str, font: ImageFont.FreeTypeFont, max_width: float) -> list[str]:
        text = " ".join((text or "").split())
        if not text:
            return [""]
        words = text.split(" ")
        lines: list[str] = []
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if self._text_width(candidate, font) <= max_width or not current:
                if self._text_width(word, font) > max_width and not current:
                    # 공백 없이 긴 토큰(한국어 장문)은 글자 단위로 쪼갠다.
                    chunk = ""
                    for char in word:
                        if self._text_width(chunk + char, font) > max_width and chunk:
                            lines.append(chunk)
                            chunk = char
                        else:
                            chunk += char
                    current = chunk
                else:
                    current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        return lines or [""]

    def _text_wrapped(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        font: ImageFont.FreeTypeFont,
        box: tuple[int, int, int, int],
        colour: str,
        *,
        max_lines: int = 6,
        line_gap: int = 12,
    ) -> int:
        left, top, right, bottom = box
        lines = self._wrap(text, font, right - left)
        line_h = font.size + line_gap if hasattr(font, "size") else 40
        room = max(1, int((bottom - top) // max(1, line_h)))
        limit = min(max_lines, room)
        if len(lines) > limit:
            lines = lines[:limit]
            lines[-1] = lines[-1].rstrip(" ,.;:") + " …"
        y = top
        for line in lines:
            self._text(draw, (left, y), line, font, colour)
            y += line_h
        return len(lines)

    def _text(
        self,
        draw: ImageDraw.ImageDraw,
        xy: tuple[float, float],
        text: str,
        font: ImageFont.FreeTypeFont,
        colour: str | tuple,
    ) -> None:
        fill = (*hex_to_rgb(colour), 255) if isinstance(colour, str) else colour
        try:
            draw.text(xy, text, font=font, fill=fill, anchor="la")
        except TypeError:  # Pillow 기본 비트맵 폰트
            draw.text(xy, text, font=font, fill=fill)

    def _tracked(
        self,
        draw: ImageDraw.ImageDraw,
        xy: tuple[float, float],
        text: str,
        font: ImageFont.FreeTypeFont,
        colour: str,
        *,
        tracking: float = 4,
    ) -> None:
        x, y = xy
        for char in text:
            self._text(draw, (x, y), char, font, colour)
            x += self._text_width(char, font) + tracking

    def _tracked_width(self, text: str, font: ImageFont.FreeTypeFont, tracking: float = 4) -> float:
        if not text:
            return 0.0
        return self._text_width(text, font) + tracking * (len(text) - 1)

    def _text_width(self, text: str, font: ImageFont.FreeTypeFont) -> float:
        try:
            return float(font.getlength(text))
        except AttributeError:  # 아주 오래된 Pillow
            bbox = font.getbbox(text)
            return float(bbox[2] - bbox[0])

    # ------------------------------------------------------------------ 폰트
    def _font(self, kind: str, size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        hint = self.serif_hint if kind == "serif" else self.sans_hint
        path = self._font_file(kind, hint)
        if path is None:
            try:
                return ImageFont.load_default(size=size)  # type: ignore[call-arg]
            except TypeError:
                return ImageFont.load_default()  # type: ignore[return-value]
        try:
            return ImageFont.truetype(str(path), size=size, index=0)
        except Exception:
            return ImageFont.load_default(size=size)  # type: ignore[call-arg]

    @staticmethod
    @lru_cache(maxsize=1)
    def _font_index() -> tuple[Path, ...]:
        found: list[Path] = []
        roots = [Path(os.path.expanduser(d)) for d in FONT_DIRS]
        extra = os.environ.get("SHORTS_FONT_DIR")
        if extra:
            roots.insert(0, Path(os.path.expanduser(extra)))
        for root in roots:
            if not root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                depth = len(Path(dirpath).relative_to(root).parts)
                if depth >= 3:
                    dirnames[:] = []
                for name in filenames:
                    if name.lower().endswith(FONT_SUFFIXES):
                        found.append(Path(dirpath) / name)
        return tuple(found)

    def _font_file(self, kind: str, hint: str) -> Path | None:
        explicit = hint or str(self.options.get("font_file") or "")
        if explicit and Path(os.path.expanduser(explicit)).exists():
            return Path(os.path.expanduser(explicit))
        hints = SERIF_HINTS if kind == "serif" else SANS_HINTS
        files = [p for p in self._font_index()]
        if not files:
            return None
        scored: list[tuple[int, Path]] = []
        for path in files:
            name = path.name.lower().replace("-", "").replace("_", "")
            for rank, token in enumerate(hints):
                if token in name:
                    scored.append((rank, path))
                    break
        if not scored:
            return None
        scored.sort(key=lambda item: (item[0], len(item[1].name)))
        return scored[0][1]

    # ------------------------------------------------------------------ 기타
    def _asset_path(self, req: RenderRequest) -> Path | None:
        raw = req.scene.asset_for(req.lang, req.fallback_lang)
        if not raw:
            return None
        path = Path(raw).expanduser()
        if not path.is_absolute():
            base = Path(str(req.options.get("asset_root") or ".")).expanduser()
            candidate = base / path
            path = candidate if candidate.exists() else path
        return path if path.exists() else None


def _excerpt(text: str, limit: int = 150) -> str:
    """카드에 넣을 발췌. 문장 경계에서 끊고, 넘치면 말줄임을 붙인다."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = ""
    for sentence in _split_sentences(text):
        candidate = f"{cut} {sentence}".strip()
        if len(candidate) > limit:
            break
        cut = candidate
        if len(cut) > limit * 0.6:
            break
    if cut:
        return cut
    return text[: limit - 1].rstrip(" ,.;:") + "…"


def _split_sentences(text: str) -> list[str]:
    out: list[str] = []
    current = ""
    for index, char in enumerate(text):
        current += char
        if char in ".!?。！？…":
            following = text[index + 1] if index + 1 < len(text) else ""
            if following == "" or following.isspace():
                out.append(current.strip())
                current = ""
    if current.strip():
        out.append(current.strip())
    return [item for item in out if item]
