"""Rasterize ZiaMath's own SVG primitives on Windows x86 without resvg."""
import base64
import io
import math
import re
import xml.etree.ElementTree as ET
import aggdraw
from PIL import Image


def svg_to_bytes(svg_string, zoom, skip_system_fonts=True):
    svg=ET.fromstring(svg_string)
    vx,vy,w,h=map(float,svg.attrib["viewBox"].split())
    im=Image.new("RGBA",(max(1,math.ceil(w*zoom)),max(1,math.ceil(h*zoom))))
    symbols={s.get("id"):s for s in svg.iter() if s.get("id")}
    brush=aggdraw.Brush("black")

    def paint(node,scale,dx,dy):
        name=node.tag.rsplit("}",1)[-1]
        def val(key):return float(node.get(key,0))*scale
        x,y=dx+val("x"),dy+val("y")
        w,h=val("width"),val("height")
        if name in ("svg","g"):
            for child in node:paint(child,scale,dx,dy)
        elif name=="use":
            sym=symbols[node.get("href")[1:]]
            a,b,c,d=map(float,sym.get("viewBox").split())
            if c and d:
                factor=min(w/c,h/d)
                for child in sym:paint(child,factor,x-a*factor,y-b*factor)
        elif name=="image":
            src=node.get("href")
            if not src.startswith("data:image/png;base64,"):raise ValueError()
            with Image.open(io.BytesIO(base64.b64decode(src.split(",",1)[1]))) as img:
                im.alpha_composite(img.convert("RGBA").resize((max(1,round(w)),max(1,round(h)))),
                                   (round(x),round(y)))
        elif name=="rect":
            ctx=aggdraw.Draw(im)
            ctx.rectangle((x,y,x+w,y+h),brush)
            ctx.flush()
        elif name=="path":
            ctx=aggdraw.Draw(im)
            path=aggdraw.Path()
            it=iter(re.findall(r"[A-Za-z]|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?",node.get("d","")))
            def point():return dx+float(next(it))*scale,dy+float(next(it))*scale
            for op in it:
                if op=="M":
                    x,y=point()
                    path.moveto(x,y)
                elif op=="L":
                    x,y=point()
                    path.lineto(x,y)
                elif op=="Q":
                    a,b=point()
                    c,d=point()
                    path.curveto((x+2*a)/3,(y+2*b)/3,(c+2*a)/3,(d+2*b)/3,c,d)
                    x,y=c,d
                elif op=="C":
                    a,b=point()
                    c,d=point()
                    x,y=point()
                    path.curveto(a,b,c,d,x,y)
                elif op=="Z":path.close()
                else:raise ValueError("Unsupported glyph")
            ctx.path(path,brush)
            ctx.flush()
        elif name not in ("symbol","defs","title"):
            raise ValueError("Unsupported math primitive")
    paint(svg,zoom,-vx*zoom,-vy*zoom)
    buf=io.BytesIO()
    im.save(buf,"PNG")
    return buf.getvalue()
