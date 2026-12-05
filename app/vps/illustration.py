"""Optional one-image search. The model suggests a subject, never a fetch endpoint."""
import io
import json
import logging
import re
from html.parser import HTMLParser
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, ProxyHandler, build_opener

HOST = "upload.wikimedia.org"
AGENT = "ZhongYuNoteAI/2.4 (https://github.com/nickfox395/ZhongYu-note-AI-helper-VPS)"
GUIDE = (
    "\n请判断是否需要实物照片或科学示意图。适合配图或用户要求图片且未提供网址时，"
    "请在回答正文合适位置单独一行写 [[配图:英文检索词]]，例如 [[配图:Earth Apollo 17]]，"
    "程序将检索维基共享资源并插图。只用简短公共知识主题词，不含私人信息、账号、"
    "原始问题、网址或人名。科学示意图检索词加 diagram，正文不预告具体图片内容。不猜图片链接，不声称看过搜索结果。最多一次。"
    "拒答、不需配图或需画函数时不要使用此标记，函数使用 plot。"
)
MARK = re.compile(r"^[ \t]*\[\[配图[:：]([^\]\r\n]*)\]\][ \t]*$",re.M)
BLOCK = re.compile(r"\b(?:nude|nudity|porn|sex|genitals|gore|corpse|password|phone|email|account|address|key|token)\b|裸|色情|血腥|手机|账号|密码|学校|姓名|住址",re.I)


class Plain(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts=[]

    def handle_data(self,data):
        self.parts.append(data)


def plain(html):
    p=Plain()
    p.feed(html)
    value=" ".join(" ".join(p.parts).split())
    return re.sub(r"[\[\]<>*#\x60\\$|]", "",value)


def search(query):
    from .provider import NoRedirect
    if (not re.fullmatch(r"[a-zA-Z\u3400-\u9fff][a-zA-Z\u3400-\u9fff0-9 -]{1,47}",query)
            or BLOCK.search(query) or re.search(r"\d{5}|[a-zA-Z0-9]{24}",query)):
        return []
    params=dict(action="query",generator="search",gsrnamespace=6,gsrsearch=query,gsrlimit=10,
                prop="imageinfo",iiprop="url|extmetadata|mime",iiurlwidth=960,
                iiextmetadatafilter="Artist|LicenseShortName|LicenseUrl|Attribution",format="json",formatversion=2)
    req=Request("https://commons.wikimedia.org/w/api.php?"+urlencode(params),headers={"User-Agent":AGENT})
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=8) as res:
        payload=res.read(512001)
    if len(payload)>512000:
        return []
    rows=json.loads(payload).get("query",{}).get("pages",[])
    return sorted(rows,key=lambda row:row["index"])[:10]


def candidate(row,query):
    info=row["imageinfo"][0]
    if info["mime"] not in ("image/jpeg","image/png","image/webp","image/svg+xml"):
        raise ValueError()
    p=urlsplit(info["thumburl"])
    if (p.scheme!="https" or p.netloc not in (HOST,"thumb.wikimedia.org") or
            not p.path.startswith("/wikipedia/commons/") or ".." in p.path):
        raise ValueError()
    url="https://"+HOST+quote(p.path,safe="/%._-")
    name=plain(re.sub("^File:", "", row["title"]))
    title=name.rsplit(".",1)[0].replace("_"," ")
    terms=[t.lower() for t in query.split() if len(t)>1 and t.lower() not in
           ("diagram","image","photo","the","of","and","from","in")]
    if not any(t in title.lower() for t in terms) or BLOCK.search(title) or len(title)>120:
        raise ValueError()
    if "diagram" in query.lower() and not (info["mime"]=="image/svg+xml" or
            re.search(r"diagram|schem|illustration|示意",title,re.I)):
        raise ValueError()
    attrs=info["extmetadata"]
    def attr(k):return plain(attrs.get(k,{}).get("value",""))
    lic=attr("LicenseShortName")
    author=attr("Attribution") or attr("Artist")
    if len(author)>120 or not author:
        raise ValueError()
    if lic.lower() in ("public domain","cc0","cc0 1.0"):
        terms=lic
    else:
        match=re.fullmatch(r"CC BY(-SA)? ([1-4]\.\d)",lic,re.I)
        if not match:raise ValueError()
        path="by-sa" if match[1] else "by"
        terms=f"{lic} https://creativecommons.org/licenses/{path}/{match[2]}/"
    source=f"https://commons.wikimedia.org/?curid={int(row['pageid'])}"
    caption=f"![{title}]({url})\n\n{author} · {terms} · 缩放展示\n{source}"
    return url,caption


def illustrate(answer,enabled):
    answer=answer.replace("\r\n","\n")
    match=MARK.search(answer)
    if not match:return answer, None
    before=answer[:match.start()]
    after=MARK.sub("",answer[match.end():])
    clean=(before+after).strip()
    if not enabled or len(re.findall(r"^\s*(?:\x60{3,}|~{3,})",before,re.M))%2 or "![" in clean or re.search(r"(?:\x60{3}|~~~)plot",clean,re.I):
        return clean,None
    from .rich import fetch
    query=match[1].strip()
    tries=0
    try:
        for row in search(query):
            try:
                url,caption=candidate(row,query)
            except (KeyError,ValueError,IndexError,TypeError):
                continue
            tries+=1
            if tries>3:break
            try:
                picture=fetch(url,[HOST],size=(1600,800))
                buf=io.BytesIO()
                picture.save(buf,"PNG")
                return (before.rstrip()+"\n\n"+caption+"\n\n"+after.lstrip()).strip(), (url,buf.getvalue())
            except Exception:
                continue
    except Exception:
        logging.getLogger(__name__).warning("illustration_search_unavailable")
    return clean or "未找到可用配图，请补充具体主题。",None
