"""Native student portal protocol. Only send a school password to a resolved school login."""
import base64
import hashlib
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener
from urllib.parse import urlsplit

from Crypto.Cipher import AES
from .catalog import PROVIDERS
from .provider import NoRedirect

PORTAL = "https://zyid.spacy.top/api/client/"
SXZ = "http://sxz.api.zykj.org"


class SessionExpired(ValueError):
    pass


class TemporaryError(ValueError):
    pass


def post(url, body, token=None, timeout=22):
    headers = {"Accept":"application/json", "Content-Type":"application/json"}
    if url.startswith(PORTAL):
        from .upgrade import VERSION
        headers["User-Agent"] = "ZhongYuNoteAI/"+VERSION
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request(url, json.dumps(body).encode(), headers)
    try:
        with build_opener(NoRedirect()).open(request, timeout=timeout) as res:
            raw = res.read(262145)
            if len(raw) > 262144:
                raise ValueError()
            reply = json.loads(raw)
            if not isinstance(reply, dict):
                raise ValueError()
            return reply
    except HTTPError as exc:
        source = "学生中心" if url.startswith(PORTAL) else "学校登录服务"
        message = f"{source}返回 HTTP {exc.code}，请稍后重试。"
        if url.startswith(PORTAL):
            try:
                payload = json.loads(exc.read(4096))
                if isinstance(payload.get("error"), str):
                    message = payload["error"]
                elif exc.code == 403 and "1010" in str(payload.get("title", "")):
                    message = "学生中心的 Cloudflare 网关拒绝了设备请求（1010），请联系部署者检查设备接口规则。"
            except (ValueError, AttributeError):
                pass
        if token and exc.code==401:
            raise SessionExpired("本机学生登录已过期，请重新登录中育账号。") from None
        if exc.code == 429 or exc.code >= 500:
            raise TemporaryError(message) from None
        raise ValueError(message) from None
    except (OSError, URLError, ValueError):
        raise TemporaryError("无法连接学生中心或学校，请稍后重试。") from None


def login(school, username, password, machine, label, allow_http):
    options = post(PORTAL+"issuer", {"school":school})
    origin = options["origin"]
    body = dict(school=school, username=username, name=label, instance=machine,
                include_settings=True, prepare=True)
    if options["mode"] == "school-http" and origin == SXZ:
        if not allow_http:
            raise ValueError("请确认锡中使用 HTTP 登录。")
        body.update(school=origin,password=password,allowSchoolHttp=True)
        return post(PORTAL+"http-login",body)
    if options["mode"] != "direct" or urlsplit(origin).scheme != "https":
        raise ValueError("无法确认学校登录入口。")
    reply = post(origin+"/api/TokenAuth/Login",dict(userName=username,password=password,clientType=1))
    result = reply.get("result") or {}
    challenges=("needSmsVerification","needSmsVerify","needChangePwd","requiresTwoFactorVerification","shouldChangePasswordOnNextLogin")
    if (reply.get("success") is not True or str(result.get("roleType"))!="1" or
            not result.get("accessToken") or any(result.get(k) for k in challenges)):
        raise ValueError("学校未确认学生登录，请核对密码或完成学校验证。")
    body["accessToken"]=result["accessToken"]
    return post(PORTAL+"school-login",body)


def cipher(password,salt,provider,base,iv):
    key=hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),600000,32)
    aes=AES.new(key,AES.MODE_GCM,nonce=iv)
    aes.update(json.dumps(["zy-student-key-v1",salt,provider,base],ensure_ascii=False,separators=(",",":")).encode())
    return aes


def model_key(binding):
    item=binding["model"]
    try:
        binary=base64.b64decode(item["ciphertext"],validate=True)
        iv=base64.b64decode(item["iv"],validate=True)
        aes=cipher(binding["credentials"]["password"],binding["salt"],item["provider"],item["base"],iv)
        key=aes.decrypt_and_verify(binary[:-16],binary[-16:]).decode("ascii")
        if not re.fullmatch(r"[!-~]{20,1024}",key):
            raise ValueError()
        return key
    except (ValueError, KeyError, TypeError):
        raise ValueError("无法用当前中育密码解开已保存的密钥，请为该厂商重新保存 API Key。") from None


def binding(profile,password,token,label):
    provider=profile["active"]
    item=next((dict(i) for i in profile["keys"] if i["provider"]==provider),None)
    if not item or provider not in PROVIDERS:
        raise ValueError("账号还没有模型配置。请展开「设置模型」填写，或在学生中心保存后再登录。")
    if item["base"]!=PROVIDERS[provider][1]:
        # Self-service users may supply a hosted model endpoint on a shared device.
        import ipaddress
        import socket
        url=urlsplit(item["base"])
        if url.scheme!="https" or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("模型地址须是有效的 HTTPS 服务地址。")
        try:
            addresses=socket.getaddrinfo(url.hostname,url.port or 443,type=socket.SOCK_STREAM)
        except OSError:
            raise ValueError("这台设备无法解析模型服务地址。") from None
        if not addresses or any(not ipaddress.ip_address(entry[4][0]).is_global for entry in addresses):
            raise ValueError("共享设备的自定义模型地址须指向公网 HTTPS 服务。")
    item["model"]=item["model"] or PROVIDERS[provider][2]
    if not item["model"]:
        raise ValueError("此厂商需要具体的模型 ID，请在模型设置中填写。")
    result=dict(token=token,label=label,salt=profile["salt"],revision=profile["revision"],model=item,
                credentials=dict(apiBase=profile["school"],userName=profile["username"],password=password))
    model_key(result)
    if profile.get("account_prompt"):
        result["initial_prompt"]=profile["account_prompt"]
    return result


def save_model(profile,password,token,fields):
    import secrets
    provider=fields.get("provider")
    if provider not in PROVIDERS:
        raise ValueError("请选择模型厂商。")
    raw=str(fields.get("base","")).strip()
    url=urlsplit(raw)
    if (url.scheme!="https" or not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment or re.search(r"[\s\\\x00-\x1f]",raw)):
        raise ValueError("请填写有效的 HTTPS 模型地址。")
    base=url._replace(netloc=url.netloc.lower(),path=url.path.rstrip("/")).geturl()
    model=str(fields.get("model","")).strip() or PROVIDERS[provider][2]
    from .catalog import MINIMAX_HINT, unsupported_chat_model
    if unsupported_chat_model(provider, model):
        raise ValueError(MINIMAX_HINT)
    if not model or len(model)>256 or urlsplit(base).scheme!="https":
        raise ValueError("请填写模型 ID 和有效的 HTTPS 模型地址。")
    body=dict(school=profile["school"],username=profile["username"],revision=profile["revision"],
              owner=profile["salt"],provider=provider,base=base,model=model)
    key=fields.get("key","").strip()
    if key:
        if not re.fullmatch(r"[!-~]{20,1024}",key):
            raise ValueError("模型密钥格式无效。")
        iv=secrets.token_bytes(12)
        encrypted,tag=cipher(password,profile["salt"],provider,base,iv).encrypt_and_digest(key.encode())
        body["sealed"]=dict(iv=base64.b64encode(iv).decode(),ciphertext=base64.b64encode(encrypted+tag).decode())
    return post(PORTAL+"settings",body,token)
