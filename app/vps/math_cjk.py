"""Supply CJK glyph metrics and artwork to ZiaMath without changing its shared fonts."""
import base64
from functools import lru_cache
import io
import re
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw
from ziafont.fonttypes import BBox
from ziafont.glyph import SimpleGlyph
import ziamath

CJK = re.compile(r"[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff\uff01-\uff60]")


class ChineseGlyph(SimpleGlyph):
    def __init__(self, char, face, math_font):
        em = math_font.info.layout.unitsperem
        scale = em / face.size
        left, top, right, bottom = face.getbbox(char, anchor="ls")
        box = BBox(left*scale, right*scale, -bottom*scale, -top*scale)
        super().__init__(0, (), box, math_font)
        self.id = "han" + str(ord(char))
        self.width = face.getlength(char)*scale
        self.uri = None
        if right>left and bottom>top:
            img = Image.new("RGBA",(right-left,bottom-top))
            ImageDraw.Draw(img).text((-left,-top),char,font=face,anchor="ls",fill="black")
            data = io.BytesIO()
            img.save(data,"PNG")
            self.uri = "data:image/png;base64," + base64.b64encode(data.getvalue()).decode("ascii")

    def advance(self, nextchr=None):
        return self.width

    def place(self, x, y, point_size):
        if not self.uri:
            return None
        scale = point_size / self.font.info.layout.unitsperem
        box = self.bbox
        return ET.Element("image",href=self.uri, x=str(x+box.xmin*scale), y=str(y-box.ymax*scale),
                          width=str((box.xmax-box.xmin)*scale),height=str((box.ymax-box.ymin)*scale))


class MixedFont:
    def __init__(self, font, face):
        self.font = font
        self.han = lru_cache(maxsize=256)(lambda char: ChineseGlyph(char,face,font))

    def __getattr__(self, name):
        return getattr(self.font,name)

    def findglyph(self, char, variant):
        if CJK.fullmatch(char):
            return self.han(char)
        return self.font.findglyph(char,variant)


class MixedLatex(ziamath.Latex):
    def __init__(self, expr, face, **kwargs):
        self.face = face.font_variant(size=112)
        super().__init__(expr, **kwargs)

    @property
    def font(self):
        return self._mixed

    @font.setter
    def font(self, value):
        self._mixed = MixedFont(value,self.face)
