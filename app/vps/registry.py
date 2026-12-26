"""Opt-in at credential setup. Only the operator host holds the signing seed."""
import hashlib
import json
import os
import re
import secrets
import time
from contextlib import closing
import sqlite3
from pathlib import Path
from urllib.request import Request, build_opener
from Crypto.Signature import eddsa

PUBLIC = "2bca256f2646f635eea770919d53412707665e73fb040d46e1fbd1a348b1838d"
URL = "https://zyadmin.spacy.top/api/device-sync"
TTL = 86400
STATES = ("idle","paused","processing","error","unknown")


def read(data, name):
    try:
        return json.loads((Path(data)/name).read_text("utf-8-sig"))
    except (ValueError,OSError):
        return {}


def identity(secret):
    return hashlib.sha256(secret.encode()).hexdigest()[:32]


def message(device, dev, expires):
    return ("zy-device-v1:%s:%d:%d" % (device, dev, expires)).encode()


def policy_payload(device, lease):
    fields=("account","revision","dev","expires","banned","quota","prompt")
    return json.dumps(["zy-policy-v2",device]+[lease[k] for k in fields],ensure_ascii=False,
                      separators=(",",":")).encode()


def policy(data):
    lease=verified(data)
    return {k:lease[k] for k in ("banned","quota","prompt","revision") if k in lease}


def verified(data, lease=None):
    reg=read(data,"device.json")
    if not reg:
        return {}
    if lease is None:
        lease=read(data,"device-lease.json")
    try:
        key=eddsa.import_public_key(bytes.fromhex(PUBLIC))
        device=identity(reg["secret"])
        if "account" in lease and lease["account"]!=reg.get("account"):return {}
        signed=policy_payload(device,lease) if "account" in lease else message(device,lease["dev"],lease["expires"])
        eddsa.new(key,"rfc8032").verify(signed,bytes.fromhex(lease["sig"]))
        if type(lease["dev"]) is bool and type(lease["expires"]) is int and lease["expires"]<=time.time()+TTL+300:
            return lease
    except (ValueError,TypeError,KeyError):
        pass
    return {}


def info(data):
    reg=read(data,"device.json")
    return dict(name=reg.get("name",""), device=identity(reg["secret"]) if reg else "",
                synced=verified(data).get("expires",TTL)-TTL)


def account_fields(credentials):
    school=credentials["apiBase"].strip().rstrip("/")
    username=credentials["userName"].strip()
    account=hashlib.sha256(json.dumps([school,username],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    return dict(account=account,school=school,username=username)


def registration(data):
    """Complete legacy opt-in registrations without changing their device identity."""
    from .settings import atomic_json, credentials_lock, load_credentials, student_link
    from .state import account_identity
    data=Path(data)
    reg=read(data,"device.json")
    if not reg or not isinstance(reg,dict):
        return {}
    if all(reg.get(k) for k in ("account","school","username")):
        return reg
    # Recheck after locking: the settings form may have switched accounts meanwhile.
    with credentials_lock(data,exclusive=True):
        reg=read(data,"device.json")
        if not isinstance(reg,dict) or not isinstance(reg.get("secret"),str) or not re.fullmatch("[a-f0-9]{64}",reg["secret"]):
            return {}
        try:
            if (student_link(data) or {}).get("needs_login"):
                return {}
            creds=load_credentials(data)
            fields=account_fields(creds)
        except (KeyError,TypeError,AttributeError,ValueError):
            return {}
        if not all(fields.values()):
            return {}
        if any(reg.get(k) and reg[k]!=v for k,v in fields.items()):
            raise ValueError("旧设备与当前账号不一致")
        prior=read(data,"device-lease.json").get("account")
        if prior and prior!=fields["account"]:
            raise ValueError("设备授权属于其他账号")
        db=data/"worker.sqlite3"
        if db.exists():
            with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)) as conn:
                row=conn.execute("SELECT value FROM meta WHERE key='account'").fetchone()
            if row and row[0] and row[0]!=account_identity(creds):
                raise ValueError("历史记录属于其他账号")
        reg.update(fields)
        if not reg.get("name"):
            reg["name"]="助手-"+identity(reg["secret"])[:6]
        atomic_json(data/"device.json",reg)
        return reg


def setup(data, nickname):
    from .settings import atomic_json
    reg=read(data,"device.json") or dict(secret=secrets.token_hex(32))
    from .settings import load_credentials
    try:
        credentials=load_credentials(data)
    except ValueError:
        credentials={}
    if credentials:
        fields=account_fields(credentials)
        if reg.get("account",fields["account"])!=fields["account"]:
            reg=dict(secret=secrets.token_hex(32))
        reg.update(fields)
    reg["name"]=nickname.strip()[:32] or "助手-"+identity(reg["secret"])[:6]
    atomic_json(Path(data)/"device.json",reg)


def runtime_info(data):
    from . import edition
    from .settings import load_config, load_key, ConfigError
    cfg = load_config(data)
    try:
        key = load_key(data)
    except (ConfigError, ValueError, OSError):
        key = ""
    def clean(value):
        if key:
            value = value.replace(key, "[已隐藏]")
        return re.sub(r"(?i)(?:sk-|bearer\s+|api[_ -]?key\s*[:=]\s*)[!-~]{8,}", "[已隐藏]", value)
    prompt = cfg["system_prompt"]
    if policy(data).get("prompt") is not None:
        source = "admin"
    elif prompt == edition.PROMPT:
        source = "preset"
    elif cfg["share_custom_prompt"]:
        source = "custom"
    else:
        source = "private"
    info = dict(provider=cfg["provider"], model=clean(cfg["model"])[:256],
                key_set=bool(key), source=source,
                prompt=clean(prompt)[:12000] if source != "private" else None)
    last = read(data, "model-call.json")
    if (isinstance(last,dict) and last.get("provider")==cfg["provider"] and last.get("model")==cfg["model"]
            and re.fullmatch(r"ok|http_[1-5]\d\d|minimax_\d{4}|invalid_model|unsupported_model|network_error|invalid_json|empty_answer|daily_limit", str(last.get("result")))
            and type(last.get("at")) is int):
        info.update(result=last["result"], at=last["at"])
    return info


def client_type(classroom=False):
    if classroom:
        return "classroom"
    return "windows" if os.name=="nt" else "vps"


def sync(data, classroom=False):
    from .provider import NoRedirect
    from .admin import AdminApp
    from .upgrade import VERSION
    from .settings import atomic_json
    from .edition import offline
    reg=registration(data)
    if not reg:
        return
    s=AdminApp(data,"http://127.0.0.1").status()
    old=verified(data)
    payload=dict(name=reg["name"],version=VERSION,uses=s["daily_uses"],limit=s["daily_use_limit"],
                 active=bool(old.get("dev") and old["expires"]>time.time()),
                 phase=s["phase"] if s["phase"] in STATES else "unknown")
    payload.update(school=reg["school"],username=reg["username"],local_dev=offline(data))
    payload["applied"]=old.get("revision",0)
    payload["runtime"]=runtime_info(data)
    if payload["local_dev"]:
        from .edition import grant
        proof=grant(data)
        payload["offline_proof"]={k:proof[k] for k in ("code","signature")}
    raw = json.dumps(payload, ensure_ascii=False).encode()
    if len(raw)>65536:
        payload["runtime"].update(prompt=None, source="private")
        raw = json.dumps(payload, ensure_ascii=False).encode()
    ack=read(data,"notice-receipt.json")
    inbox="v1"
    if isinstance(ack,dict) and ack.get("account")==reg["account"] and re.fullmatch("[0-9a-f]{32}",str(ack.get("id",""))):
        inbox+=":"+ack["id"]
    request=Request(URL,raw,headers={"Content-Type":"application/json",
                     "X-ZY-Notices":inbox if s.get("enabled",True) and s["phase"]!="paused" else "",
                     "User-Agent":"ZhongYuNoteAI/"+VERSION,"X-ZY-Device":reg["secret"],
                     "X-ZY-Client-Type":client_type(classroom)})
    with build_opener(NoRedirect()).open(request,timeout=12) as res:
        lease=json.loads(res.read(100000))
    if not verified(data,lease) or lease["expires"]<=time.time():
        raise ValueError("登记响应无效")
    if read(data,"device.json").get("secret")!=reg["secret"]:
        return
    atomic_json(Path(data)/"device-lease.json",lease)
    if lease.get("notice") and (old or {}).get("notice")!=lease["notice"]:
        (Path(data)/"wake.request").touch()
    if not old or old.get("revision")!=lease.get("revision") or old["dev"]!=lease["dev"]:
        (Path(data)/"wake.request").touch()
        return True
    return False


def wait_policy(data, stop, deadline):
    from .provider import NoRedirect
    from .upgrade import VERSION
    reg=read(data,"device.json")
    lease=verified(data)
    if not reg.get("account") or not lease:
        stop.wait(5 if not reg else 60)
        return
    raw=json.dumps({"revision":lease.get("revision",0)}).encode()
    req=Request(URL.rsplit("/",1)[0]+"/device-policy",raw,
                headers={"Content-Type":"application/json","X-ZY-Device":reg["secret"],
                         "User-Agent":"ZhongYuNoteAI/"+VERSION})
    while not stop.is_set():
        remaining=deadline-time.monotonic()
        if remaining<10:
            stop.wait(max(0,remaining))
            return
        try:
            with build_opener(NoRedirect()).open(req,timeout=32) as res:
                result=json.loads(res.read(1024))
            if result.get("changed") is True:
                return
            if result.get("busy"):
                stop.wait(4)
            elif result.get("changed") is not False:
                raise ValueError()
        except Exception:
            # Older servers and networks blocking long polls retain periodic sync.
            stop.wait(max(0,deadline-time.monotonic()))
            return


def pulse(data,stop,classroom=False):
    import logging
    while not stop.is_set():
        try:
            if sync(data,classroom):
                # Confirm the signed revision and report the newly effective settings.
                sync(data,classroom)
            wait_policy(data,stop,time.monotonic()+60)
        except Exception as exc:
            logging.warning("device_sync_failed %s",type(exc).__name__)
            stop.wait(60 if (Path(data)/"device.json").exists() else 5)
