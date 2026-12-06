"""Layout Markdown and TeX as durable text/image runs on native tablet pages."""
import base64
import http.client
import io
import ipaddress
import re
import socket
from urllib.parse import urlsplit

from PIL import Image, ImageDraw
from markdown_it import MarkdownIt

from .render import LEFT, TOP, RIGHT, BOTTOM, LINE_HEIGHT

W, H = RIGHT - LEFT, BOTTOM - TOP
MATH = re.compile(r"(\x60+).*?\1|~~~.*?~~~|\$\$(.+?)\$\$|\\\[(.+?)\\\]|\\\((.+?)\\\)|(?<!\\)\$([^\n$]+?)\$", re.S)


def fetch(url, hosts, size=(W, 880)):
    p = urlsplit(url)
    if (p.scheme != 'https' or p.hostname not in hosts or p.port not in (443, None)
            or p.username or p.password or len(url) > 2048):
        raise ValueError()
    ip = socket.gethostbyname(p.hostname)
    address = ipaddress.ip_address(ip)
    if not address.is_global or address.is_multicast:
        raise ValueError()
    conn = http.client.HTTPSConnection(p.hostname, timeout=6)
    # Keep hostname verification and pin the checked IP. Never follow redirects.
    conn._create_connection = lambda *args: socket.create_connection((ip, 443), 6)
    try:
        conn.request("GET", (p.path or "/") + ("?" + p.query if p.query else ""),
                     headers={"User-Agent":"ZhongYuNoteAI/2.3 (https://github.com/nickfox395/ZhongYu-note-AI-helper-VPS)"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise ValueError()
        raw = resp.read(4000001)
        if len(raw) > 4000000:
            raise ValueError()
        with Image.open(io.BytesIO(raw), formats=["PNG","JPEG","WEBP"]) as img:
            if img.width * img.height > 12000000:
                raise ValueError()
            img.thumbnail(size)
            return img.convert("RGBA")
    finally:
        conn.close()


def formula(expr, display, face=None):
    import ziamath
    try:
        import resvg_py
    except ImportError:
        from . import legacy_math as resvg_py
    if len(expr) > 1500 or re.search(r"\\(?:def|newcommand|renewcommand|href|include|color|style|hspace|vspace|rule|kern)", expr):
        raise ValueError()
    from .math_cjk import CJK, MixedLatex
    options = dict(size=70,inline=not display,margin=5)
    if CJK.search(expr):
        if face is None:
            from .render import Renderer
            from .settings import DEFAULTS
            face = Renderer(DEFAULTS).regular
        m = MixedLatex(expr.strip(),face,**options)
    else:
        m = ziamath.Latex(expr.strip(),**options)
    w, h = m.getsize()
    if not (0 < w < 50000 and 0 < h < 30000):
        raise ValueError()
    scale = min(1, W / (w+12), (H-32) / (h+12))
    png = resvg_py.svg_to_bytes(svg_string=m.svg(), zoom=scale, skip_system_fonts=True)
    with Image.open(io.BytesIO(png)) as img:
        return img.convert('RGBA')


def diagram(renderer, content):
    nodes = [line.strip() for line in content.splitlines() if line.strip()]
    if not 2 <= len(nodes) <= 6 or any(len(s) > 28 for s in nodes):
        raise ValueError()
    img = Image.new("RGBA", (2140, len(nodes)*180-50))
    draw = ImageDraw.Draw(img)
    for i, label in enumerate(nodes):
        y = i*180
        draw.rounded_rectangle((16,y,2124,y+122), radius=25, fill="#f2edff", outline="#7654b8", width=4)
        draw.text((1070,y+62), label, font=renderer.regular, anchor="mm", fill="#392561")
        if i:
            draw.line((1070,y-58,1070,y-22), fill="#7654b8",width=8)
            draw.polygon([(1050,y-26),(1090,y-26),(1070,y-5)],fill="#7654b8")
    return img


def layout(renderer, source):
    LEFT, TOP, RIGHT, BOTTOM = renderer.left, renderer.top, renderer.right, renderer.bottom
    LINE_HEIGHT = renderer.line_height
    W, H = RIGHT - LEFT, BOTTOM - TOP
    head, notice, tail = source.partition("（本次达到输出上限")
    if notice:
        from .provider import trim_formula
        source = trim_formula(head).rstrip()+"\n\n"+notice+tail
    pages, row, formulas = [[]], [], {}
    width = used = pictures = 0
    height = LINE_HEIGHT
    graphs = 0
    hosts = renderer.hosts

    def replace(m):
        expr = next((s for s in m.groups()[1:] if s is not None), None)
        if expr is None:
            return m[0]
        key = f"\ue000{len(formulas)}\ue001"
        formulas[key] = (expr, bool(m[2] or m[3]))
        return key

    def flush():
        nonlocal row, used, height, width
        if not row:
            return
        if used + height > H:
            pages.append([])
            used = 0
        pages[-1].append(dict(runs=row, height=height))
        used += height
        width, height, row = 0, LINE_HEIGHT, []

    def picture(img):
        nonlocal width, height
        img.thumbnail((W, H-20))
        if width + img.width > W:
            flush()
        buf = io.BytesIO()
        img.save(buf, "PNG")
        row.append(["png", base64.b64encode(buf.getvalue()).decode("ascii")])
        width += img.width
        height = max(height, img.height + 20)

    def words(value, style="normal"):
        nonlocal width
        for ch in value.expandtabs(4):
            if ch == "\n":
                flush()
                continue
            if ord(ch) < 32:
                continue
            size = renderer.char_width(ch)
            if width + size > W-6:
                # Carry the preceding character so closing punctuation does not
                # end up on a line (or a new page) by itself.
                if ch in "，。？！：；、”’）】》" and row and row[-1][0] != "png":
                    previous, chunk = row.pop()
                    if chunk[:-1]:
                        row.append([previous,chunk[:-1]])
                    flush()
                    row.append([previous,chunk[-1]])
                    width = renderer.char_width(chunk[-1])
                else:
                    flush()
            if row and row[-1][0] == style:
                row[-1][1] += ch
            else:
                row.append([style, ch])
            width += size

    source = MATH.sub(replace, source.replace("\ue000", ""))
    tokens = MarkdownIt("commonmark", {"html": False}).enable(["table","strikethrough"]).parse(source)
    heading, cell, lists = False, 0, []
    for token in tokens:
        kind = token.type
        if kind in ("heading_open","th_open"):
            heading = True
        if kind in ("heading_close","th_close"):
            heading = False
        if kind == "tr_open":
            cell = 0
        if kind in ("td_open","th_open"):
            if cell:
                words("  │  ")
            cell += 1
        if kind in ("ordered_list_open","bullet_list_open"):
            lists.append(int(token.attrGet("start") or 1) if kind.startswith("ordered") else None)
        elif kind in ("ordered_list_close","bullet_list_close"):
            lists.pop()
        elif kind == "list_item_open":
            words("  " * (len(lists)-1) + ("• " if lists[-1] is None else f"{lists[-1]}. "))
            if lists[-1] is not None:
                lists[-1] += 1
        elif kind == "blockquote_open":
            words("│ ", "accent")
        elif kind == "hr":
            words("────────", "accent")
            flush()
        elif kind == "fence" and token.info.strip().lower() == "plot":
            from .plot import plot
            flush()
            graphs += 1
            try:
                if graphs > 4:
                    raise ValueError()
                picture(plot(renderer, token.content))
            except (ValueError,TypeError,ArithmeticError,SyntaxError,KeyError,RecursionError):
                words("〔未能绘图，请检查表达式或坐标范围〕")
            flush()
        elif kind == "fence" and token.info.strip() == "flow":
            flush()
            try:
                picture(diagram(renderer, token.content))
            except ValueError:
                words(token.content)
            flush()
        elif kind in ("fence","code_block"):
            words(re.sub("\ue000[0-9]+\ue001", lambda m: formulas[m[0]][0], token.content), "code")
            flush()
        elif kind in ("paragraph_close","heading_close","tr_close"):
            flush()
        elif kind == "inline":
            emphasis = 0
            for t in token.children:
                if t.type in ("softbreak","hardbreak"):
                    flush()
                elif t.type == "image":
                    flush()
                    pictures += 1
                    try:
                        if pictures > 3:
                            raise ValueError()
                        src = t.attrGet("src")
                        cached = getattr(renderer, "cached_image", None)
                        if cached and cached[0] == src:
                            with Image.open(io.BytesIO(cached[1])) as img:
                                picture(img.convert("RGBA"))
                        else:
                            picture(fetch(src, hosts))
                        flush()
                        pages[-1][-1]["photo"] = True
                        words(t.content, "accent")
                    except Exception:
                        words("〔配图未加载〕" + t.content)
                    flush()
                elif t.nesting:
                    emphasis += t.nesting
                else:
                    for part in re.split("(\ue000[0-9]+\ue001)", t.content):
                        if part not in formulas:
                            style = "accent" if heading or emphasis else "code" if t.type == "code_inline" else "normal"
                            # CommonMark may leave **提示：**中文 as literal text.
                            if t.type=="text" and "**" in part:
                                for i,piece in enumerate(re.split(r"\*\*([^*\n]+[：，。！？])\*\*",part)):
                                    words(piece,"accent" if i%2 else style)
                            else:
                                words(part,style)
                            continue
                        expr, display = formulas[part]
                        if display:
                            flush()
                        try:
                            picture(formula(expr, display, renderer.regular))
                        except Exception:
                            words(expr, "code")
                        if display:
                            flush()
    flush()
    return pages


def paint(renderer, img, draw, lines):
    y = renderer.top
    for row in lines:
        row_width = 0
        for kind, value in row["runs"]:
            if kind == "png":
                with Image.open(io.BytesIO(base64.b64decode(value))) as block:
                    row_width += block.width
            else:
                row_width += sum(renderer.char_width(ch) for ch in value)
        x = renderer._x(row_width, renderer.right - renderer.left)
        center = y + row["height"] // 2
        for kind, value in row["runs"]:
            if kind == "png":
                with Image.open(io.BytesIO(base64.b64decode(value))) as block:
                    img.paste(block, (round(x), center-block.height//2), block)
                    x += block.width
            else:
                for ch in value:
                    color = renderer.accent if kind == "accent" else renderer.text
                    draw.text((x,center), ch, font=renderer.font_for(ch), anchor="lm",
                              fill=color, stroke_width=2 if kind=="accent" else 0)
                    x += renderer.char_width(ch)
        y += row["height"]
