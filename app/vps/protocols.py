"""Native text and vision request/response adapters. Ignore reasoning blocks."""
import base64
import io
import re
from urllib.parse import urlsplit

from .catalog import PROVIDERS


def headers(kind, key):
    h = {"Content-Type":"application/json", "User-Agent":"ZhongYuAI/2.1"}
    if kind == "gemini":
        h["x-goog-api-key"] = key
    elif kind == "claude":
        h.update({"x-api-key":key, "anthropic-version":"2023-06-01"})
    elif kind == "mimo":
        h["api-key"] = key
    else:
        h["Authorization"] = "Bearer " + key
    return h


def jpeg(url):
    from .rich import fetch
    p = urlsplit(url)
    if p.scheme not in ("http","https") or not (p.hostname or "").endswith(".aliyuncs.com"):
        raise ValueError("unsupported_note_host")
    # fetch pins a public IP, checks TLS, bounds the response and refuses redirects.
    img = fetch(p._replace(scheme="https").geturl(), [p.hostname], size=(2048,2048))
    from PIL import Image
    flat = Image.new("RGB",img.size,"white")
    flat.paste(img,mask=img.getchannel("A"))
    buf = io.BytesIO()
    flat.save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def encode(cfg, prompt, urls, history, chat):
    kind, model = cfg["provider"], cfg["model"]
    protocol = PROVIDERS[kind][3]
    system, limit = cfg["system_prompt"], cfg["max_tokens"]
    if protocol == "messages":
        parts = [{"type":"image","source":{"type":"base64","media_type":"image/jpeg","data":jpeg(u)}} for u in urls]
        parts.append({"type":"text","text":prompt})
        return "/messages", dict(model=model, system=system, max_tokens=limit,
                                 messages=history+[dict(role="user",content=parts)])
    if protocol == "generateContent":
        model = model[7:] if model.startswith("models/") else model
        if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9._-]*",model):
            raise ValueError("invalid_model")
        turns = [dict(role="model" if h["role"]=="assistant" else "user",
                      parts=[dict(text=h["content"])]) for h in history]
        parts = [{"inlineData":{"mimeType":"image/jpeg","data":jpeg(u)}} for u in urls]
        turns.append(dict(role="user",parts=parts+[dict(text=prompt)]))
        return "/models/"+model+":generateContent", dict(systemInstruction=dict(parts=[dict(text=system)]),
            contents=turns, generationConfig=dict(maxOutputTokens=limit))
    if protocol == "responses":
        parts = [dict(type="input_text", text=prompt)]
        parts.extend(dict(type="input_image",image_url="data:image/jpeg;base64,"+jpeg(u)) for u in urls)
        return "/responses", dict(model=model,store=False,max_output_tokens=limit,
            input=[dict(role="system",content=system)]+history+[dict(role="user",content=parts)])
    if kind in ("kimi","mimo") and urls:
        for block in chat["messages"][-1]["content"][1:]:
            image = block["image_url"]
            image["url"] = "data:image/jpeg;base64," + jpeg(image["url"])
    prefix = "/v1" if kind=="deepseek" and not cfg["deepseek_base_url"].rstrip("/").endswith("/v1") else ""
    return prefix+"/chat/completions", chat


def decode(kind, result):
    protocol = PROVIDERS[kind][3]
    usage = result.get("usage") or {}
    if protocol == "chat":
        return result
    if protocol == "messages":
        texts = [p["text"] for p in result["content"] if p.get("type")=="text"]
        limited = result.get("stop_reason")=="max_tokens"
        if "input_tokens" in usage and "output_tokens" in usage:
            usage["total_tokens"] = sum(usage.get(k,0) for k in (
                "input_tokens","output_tokens","cache_creation_input_tokens","cache_read_input_tokens"))
    elif protocol == "generateContent":
        choice = result["candidates"][0]
        texts = [p["text"] for p in choice["content"]["parts"] if "text" in p and not p.get("thought")]
        limited = choice.get("finishReason")=="MAX_TOKENS"
        raw = result.get("usageMetadata") or {}
        usage = dict(input_tokens=raw.get("promptTokenCount"),output_tokens=raw.get("candidatesTokenCount"),
                     total_tokens=raw.get("totalTokenCount"))
    else:
        texts = [p.get("text") or p.get("refusal","") for item in result["output"]
                 if item.get("type")=="message" for p in item["content"]
                 if p.get("type") in ("output_text","refusal")]
        limited = result.get("status")=="incomplete"
    return {"choices":[{"message":{"content":"\n".join(texts)},"finish_reason":"length" if limited else "stop"}],
            "usage":usage}


def sources(kind, result):
    """Collect only citations returned by the service, never URLs guessed from prose."""
    if not isinstance(result, dict):
        return []
    try:
        if kind == "openai":
            entries = [a for o in result["output"] if o.get("type")=="message"
                       for p in o.get("content",[]) for a in p.get("annotations",[])
                       if a.get("type")=="url_citation"]
        elif kind == "gemini":
            entries = [c["web"] for c in result["candidates"][0]["groundingMetadata"]["groundingChunks"]
                       if "web" in c]
        else:
            entries = result["search_info"]["search_results"]
        found = {}
        for r in entries:
            url = str(r.get("url") or r.get("uri") or "")
            if url.startswith(("https://","http://")) and len(url)<=2048:
                found[url] = dict(url=url,title=str(r.get("title") or "")[:250])
        return list(found.values())[:5]
    except (KeyError, IndexError, TypeError, AttributeError):
        return []
