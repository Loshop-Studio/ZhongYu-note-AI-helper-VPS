"""Themeable, pixel-aware note page renderer. Drawing only; no display or subprocess."""
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


WIDTH, HEIGHT = 2880, 1800
LEFT, TOP, RIGHT, BOTTOM = 150, 220, WIDTH - 150, HEIGHT - 160
FONT_SIZE, LINE_HEIGHT = 64, 90
LINES_PER_PAGE = (BOTTOM - TOP) // LINE_HEIGHT


def pick_font(explicit, candidates):
    if explicit:
        if not Path(explicit).is_file():
            raise ValueError("配置的字体文件不存在")
        return explicit
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    raise ValueError("缺少中文字体；请安装 fonts-noto-cjk 或配置 font_regular")


class Renderer:
    def __init__(self, config):
        regular = pick_font(config["font_cjk"] or config["font_regular"], [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/unifont/unifont.otf",
            "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyh.ttf", "C:/Windows/Fonts/simsun.ttc",
        ])
        latin = pick_font(config["font_latin"], [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf", regular,
        ])
        bold = pick_font(config["font_bold"], [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyhbd.ttf", regular,
        ])
        symbols = pick_font(config["font_symbols"], [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/seguisym.ttf", regular,
        ])
        self.body_size = config.get("theme_body_size", FONT_SIZE)
        self.title_size = config.get("theme_title_size", 72)
        self.regular = ImageFont.truetype(regular, self.body_size)
        self.latin = ImageFont.truetype(latin, self.body_size)
        self.symbols = ImageFont.truetype(symbols, self.body_size)
        title_source = bold if config.get("theme_title_bold", True) else regular
        self.title = ImageFont.truetype(title_source, self.title_size)
        self.footer = ImageFont.truetype(regular, 30)
        self.font_path = regular
        self.left, self.right = LEFT, RIGHT
        self.top, self.bottom = (TOP if config.get("theme_show_header", True) else 100), BOTTOM
        self.line_height = max(36, int(self.body_size * 1.4))
        self.background = config.get("theme_background", "#ffffff")
        self.text = config.get("theme_text", "#262a30")
        self.accent = config.get("theme_accent", "#613ba8")
        self.muted = config.get("theme_muted", "#78808a")
        self.title_align = config.get("theme_title_align", "left")
        self.body_align = config.get("theme_body_align", "left")
        self.title_bold = bool(config.get("theme_title_bold", True))
        self.show_header = bool(config.get("theme_show_header", True))
        self.brand_position = config.get("theme_brand_position", "bottom-right")
        self.brand_text = str(config.get("theme_brand_text") or "deepseek")
        self.hosts = config["image_hosts"].lower().replace(",", " ").split() if config["reply_images"] else []

    def font_for(self, ch):
        cp = ord(ch)
        if 0x2000 <= cp <= 0x2BFF or 0x370 <= cp <= 0x3FF:
            return self.symbols
        if (0x2E80 <= cp <= 0x9FFF or 0xAC00 <= cp <= 0xD7AF
                or 0xF900 <= cp <= 0xFAFF or 0xFE30 <= cp <= 0xFE4F):
            return self.regular
        return self.latin

    @lru_cache(maxsize=8192)
    def char_width(self, ch):
        return self.font_for(ch).getlength(ch)

    def _x(self, width, total, align=None):
        align = align or self.body_align
        if align == "center":
            return self.left + max(0, (total - width) // 2)
        if align == "right":
            return self.right - width
        return self.left

    def paginate(self, text):
        if any(c in str(text) for c in "*_#$|~[\\>`-\n"):
            from .rich import layout
            return layout(self, str(text))
        lines = []
        for paragraph in str(text).replace("\r\n", "\n").replace("\r", "\n").expandtabs(4).split("\n"):
            buf, width = "", 0
            for ch in paragraph:
                if ord(ch) < 32:
                    continue
                w = self.char_width(ch)
                if buf and width + w > self.right - self.left:
                    lines.append(buf)
                    buf, width = "", 0
                buf += ch
                width += w
            lines.append(buf)
        per_page = max(1, (self.bottom - self.top) // self.line_height)
        return [lines[i:i + per_page] for i in range(0, len(lines), per_page)]

    def _brand(self, draw):
        if self.brand_position == "hidden":
            return
        label = self.brand_text[:32]
        size = 30
        margin = 60
        y = 80 if self.brand_position.startswith("top") else HEIGHT - 180
        tw = draw.textlength(label, font=self.footer)
        x = self.right - tw - size - 12 if self.brand_position.endswith("right") else self.left + size + 12
        ix = x - size - 12 if self.brand_position.endswith("right") else self.left
        draw.rounded_rectangle((ix, y - size + 4, ix + size, y + 4), radius=7, fill="#5786fe")
        draw.text((ix + 7, y - size + 8), "D", font=self.footer, fill="white")
        draw.text((x, y), label, font=self.footer, fill="#5786fe")

    def render(self, lines, path, page=1, total=1):
        per_page = max(1, (self.bottom - self.top) // self.line_height)
        if len(lines) > per_page:
            raise ValueError("页面超出行数，请先分页")
        with Image.new("RGB", (WIDTH, HEIGHT), self.background) as img:
            draw = ImageDraw.Draw(img)
            if self.show_header:
                draw.rounded_rectangle((self.left, 80, self.left + 14, 154), radius=7, fill=self.accent)
                title = "中育 AI 助手"
                tw = draw.textlength(title, font=self.title)
                draw.text((self._x(tw, self.right - self.left, self.title_align), 69),
                          title, font=self.title, fill=self.text)
                draw.line((self.left, 195, self.right, 195), fill=self.muted, width=3)
            if lines and isinstance(lines[0], dict):
                from .rich import paint
                paint(self, img, draw, lines)
                lines = []
            for i, line in enumerate(lines):
                y = self.top + i * self.line_height
                width = sum(self.char_width(ch) for ch in line)
                x = self._x(width, self.right - self.left)
                for ch in line:
                    draw.text((x, y), ch, font=self.font_for(ch), fill=self.text)
                    x += self.char_width(ch)
            draw.line((self.left, HEIGHT - 125, self.right, HEIGHT - 125), fill=self.muted, width=2)
            draw.text((self.left, HEIGHT - 100), "云笔记 AI 助手", font=self.footer, fill=self.muted)
            draw.text((self.right, HEIGHT - 100), f"{page} / {total}", anchor="ra",
                      font=self.footer, fill=self.muted)
            self._brand(draw)
            img.save(path, "PNG")
