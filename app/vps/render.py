"""Fixed readable type size, pixel-aware pagination, no display or subprocess."""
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
        regular = pick_font(config["font_regular"], [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/unifont/unifont.otf",
            "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyh.ttf", "C:/Windows/Fonts/simsun.ttc",
        ])
        bold = pick_font(config["font_bold"], [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyhbd.ttf", regular,
        ])
        symbols = pick_font(config["font_symbols"], [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/seguisym.ttf", regular,
        ])
        self.regular = ImageFont.truetype(regular, FONT_SIZE)
        self.symbols = ImageFont.truetype(symbols, FONT_SIZE)
        self.title = ImageFont.truetype(bold, 72)
        self.footer = ImageFont.truetype(regular, 30)
        self.font_path = regular
        self.hosts = config["image_hosts"].lower().replace(",", " ").split() if config["reply_images"] else []

    def font_for(self, ch):
        cp = ord(ch)
        return self.symbols if 0x2000 <= cp <= 0x2BFF or 0x370 <= cp <= 0x3FF else self.regular

    @lru_cache(maxsize=8192)
    def char_width(self, ch):
        return self.font_for(ch).getlength(ch)

    def paginate(self, text):
        if any(c in str(text) for c in "*_#$|~[\\>`-\n"):
            from .rich import layout
            return layout(self, str(text))
        return self.paginate_plain(text)

    def paginate_plain(self, text):
        """Literal text only. Never follow links or evaluate rich markup in notices."""
        lines = []
        for paragraph in str(text).replace("\r\n", "\n").replace("\r", "\n").expandtabs(4).split("\n"):
            buf, width = "", 0
            for ch in paragraph:
                # Remove non-printing controls but preserve ordinary Unicode and line breaks.
                if ord(ch) < 32:
                    continue
                w = self.char_width(ch)
                if buf and width + w > RIGHT - LEFT:
                    lines.append(buf)
                    buf, width = "", 0
                buf += ch
                width += w
            lines.append(buf)
        return [lines[i:i + LINES_PER_PAGE] for i in range(0, len(lines), LINES_PER_PAGE)]

    def render(self, lines, path, page=1, total=1):
        if len(lines) > LINES_PER_PAGE:
            raise ValueError("页面超出行数，请先分页")
        with Image.new("RGB", (WIDTH, HEIGHT), "white") as img:
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle((LEFT, 80, LEFT + 14, 154), radius=7, fill="#1a94a0")
            draw.text((LEFT + 44, 69), "中育 AI 助手", font=self.title, fill="#262a30")
            draw.line((LEFT, 195, RIGHT, 195), fill="#dee4ea", width=3)
            if lines and isinstance(lines[0], dict):
                from .rich import paint
                paint(self, img, draw, lines)
                lines = []
            for i, line in enumerate(lines):
                x, y = LEFT, TOP + i * LINE_HEIGHT
                for ch in line:
                    draw.text((x, y), ch, font=self.font_for(ch), fill="#262a30")
                    x += self.char_width(ch)
            draw.line((LEFT, HEIGHT - 125, RIGHT, HEIGHT - 125), fill="#dee4ea", width=2)
            draw.text((LEFT, HEIGHT - 100), "云笔记 AI 助手", font=self.footer, fill="#78808a")
            draw.text((RIGHT, HEIGHT - 100), f"{page} / {total}", anchor="ra", font=self.footer, fill="#78808a")
            img.save(path, "PNG")
