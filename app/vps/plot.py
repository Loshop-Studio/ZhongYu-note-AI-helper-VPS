"""Bounded real function plots. Expressions are interpreted, never executed."""
import ast
import json
import math
import operator
import re

from PIL import Image, ImageDraw

GUIDE = (
    '\n在符合系统规则的前提下，讲解函数图像时必须用 plot 代码块给出绘图数据，'
    '助手会在本地绘制。不要输出绘图代码或图片链接。示例：\n'
    '```plot\n{"functions":["x^2","2*x"],"x":[-3,3]}\n```\n'
    'functions 是 1 到 4 个关于 x 的表达式，必须显式写乘号，'
    '支持 + - * / ^、pi、e、sin、cos、tan、abs、sqrt、exp、ln、log10。'
    '三角函数单位为弧度。x 和可选的 y 是数值范围，按问题选择。'
    '绘图之外请用中文解释。需要流程图可用 flow 代码块，每行一个节点，共 2 到 6 行。'
)
COLORS = ["#6736bc","#d75422","#007e85","#1864bc"]
CALLS = {k:getattr(math,k) for k in ("sin","cos","tan","sqrt","exp","log10","asin","acos","atan")}
CALLS.update(abs=abs,ln=math.log,log=math.log)
OPS = {ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,ast.Pow:math.pow}


def expression(source):
    if not isinstance(source,str) or not 1 <= len(source) <= 64:
        raise ValueError()
    source = re.sub(r"^\s*y\s*=\s*", "", source.strip()).replace("^","**").replace("π","pi")
    source = source.replace("²","**2").replace("³","**3")
    source = re.sub(r"(?<=[0-9])(?=x|pi|\()", "*",source)
    tree = ast.parse(source,mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 64:
        raise ValueError()

    def build(node):
        if isinstance(node,ast.Constant) and type(node.value) in (float,int) and abs(node.value)<=1e9:
            return lambda x: float(node.value)
        if isinstance(node,ast.Name) and node.id in ("x","e","pi"):
            return lambda x: x if node.id=="x" else getattr(math,node.id)
        if isinstance(node,ast.UnaryOp) and type(node.op) in (ast.USub,ast.UAdd):
            f=build(node.operand)
            return (lambda x:-f(x)) if isinstance(node.op,ast.USub) else f
        if isinstance(node,ast.BinOp) and type(node.op) in OPS:
            a,b,op=build(node.left),build(node.right),OPS[type(node.op)]
            return lambda x:op(a(x),b(x))
        if (isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in CALLS
                and not node.keywords and len(node.args)==1):
            f,op=build(node.args[0]),CALLS[node.func.id]
            return lambda x:op(f(x))
        raise ValueError("不支持的函数表达式")
    return build(tree.body)


def bounds(pair):
    if not isinstance(pair,list) or len(pair)!=2:
        raise ValueError()
    a,b=map(float,pair)
    if not -1e9<=a<b<=1e9 or b-a < max(1e-8, max(abs(a),abs(b))*1e-5):
        raise ValueError()
    return a,b


def sample(f,x):
    try:
        y=f(x)
        if math.isfinite(y) and abs(y)<=1e12:
            return y
    except (ValueError, ArithmeticError):
        pass
    return None


def ticks(a,b):
    target=(b-a)/6
    unit=10**math.floor(math.log10(target))
    step=next(t*unit for t in (1,2,5,10) if t*unit>=target)
    for n in range(math.ceil(a/step),math.floor(b/step)+1):
        yield n*step


def plot(renderer,content):
    spec=json.loads(content)
    names=spec["functions"]
    if not isinstance(names,list) or not 1<=len(names)<=4:
        raise ValueError()
    funcs=[expression(s) for s in names]
    lo,hi=bounds(spec.get("x",[-5,5]))
    n=1800
    xs=[lo+(hi-lo)*i/n for i in range(n+1)]
    curves=[[sample(f,x) for x in xs] for f in funcs]
    extents=[]
    for points in curves:
        vals=sorted(y for y in points if y is not None)
        if not vals:
            raise ValueError("区间内无实数值")
        trim=len(vals)//50
        extents.extend([vals[trim],vals[-1-trim]])
    low,high=min(extents),max(extents)
    pad=(high-low)*0.12 if high>low else max(abs(low)*0.1,1)
    bottom,top=bounds(spec.get("y",[low-pad,high+pad]))
    img=Image.new("RGBA",(2360,1300),"white")
    d=ImageDraw.Draw(img)
    font=renderer.regular.font_variant(size=43)
    ink="#283448"
    left,right=310,2190
    up,down=95+len(names)*61,1180

    def px(x): return left+(right-left)*(x-lo)/(hi-lo)
    def py(y): return down-(down-up)*(y-bottom)/(top-bottom)

    for i,name in enumerate(names):
        y=40+i*61
        color=COLORS[i]
        label="y = "+re.sub(r"^\s*y\s*=\s*", "",name).replace("**","^").replace("pi","π")
        d.line((left,y,left+96,y),fill=color,width=9)
        label=re.sub(r"\^([0-9]+)(?![0-9.])",lambda m:m[1].translate(str.maketrans("0123456789","⁰¹²³⁴⁵⁶⁷⁸⁹")),label)
        label=re.sub(r"(?<=[0-9])\*(?=x|π)", "",label).replace("*","·")
        size=min(45,int(43*1750/max(font.getlength(label),1)))
        d.text((left+122,y),label,font=font.font_variant(size=size),fill=color,anchor="lm")
    for x in ticks(lo,hi):
        d.line((px(x),up,px(x),down),fill="#dce1ea",width=3)
        d.text((px(x),down+48),f"{x:.7g}",fill=ink,font=font,anchor="mm")
    for y in ticks(bottom,top):
        d.line((left,py(y),right,py(y)),fill="#dce1ea",width=3)
        d.text((left-20,py(y)),f"{y:.7g}",fill=ink,font=font,anchor="rm")
    d.rectangle((left,up,right,down),outline="#a1afbf",width=3)
    xaxis = py(0) if bottom<=0<=top else down
    yaxis = px(0) if lo<=0<=hi else left
    d.line((left,xaxis,right+23,xaxis),fill=ink,width=5)
    d.polygon([(right+24,xaxis),(right,xaxis-12),(right,xaxis+12)],fill=ink)
    d.line((yaxis,down,yaxis,up-24),fill=ink,width=5)
    d.polygon([(yaxis,up-24),(yaxis-12,up),(yaxis+12,up)],fill=ink)
    d.text((right+60,xaxis),"x",fill=ink,font=font,anchor="mm")
    d.text((yaxis,up-53),"y",fill=ink,font=font,anchor="mm")
    for i,ys in enumerate(curves):
        previous=None
        visible=False
        for x,y in zip(xs,ys):
            if y is None or not bottom<=y<=top:
                previous=None
                continue
            point=(px(x),py(y))
            if previous and abs(point[1]-previous[1]) < (down-up)*0.25:
                d.line([previous,point],fill=COLORS[i],width=8)
                visible=True
            previous=point
        if not visible:
            raise ValueError("请调整坐标范围")
    return img
