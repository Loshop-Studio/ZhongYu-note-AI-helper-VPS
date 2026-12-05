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
URL = "https://zyai.spacy.top/api/device-sync"
TTL = 86400
STATES = ("idle","paused","processing","error","unknown")


def read(data, name):
    try:
        return json.loads((Path(data)/name).read_text("utf8"))
    except (ValueError,OSError):
        return {}


def identity(secret):
    return hashlib.sha256(secret.encode()).hexdigest()[:32]


def message(device, dev, expires):
    return ("zy-device-v1:%s:%d:%d" % (device, dev, expires)).encode()


def verified(data, lease=None):
    reg=read(data,"device.json")
    if not reg:
        return {}
    if lease is None:
        lease=read(data,"device-lease.json")
    try:
        key=eddsa.import_public_key(bytes.fromhex(PUBLIC))
        eddsa.new(key,"rfc8032").verify(message(identity(reg["secret"]),lease["dev"],lease["expires"]),
                                         bytes.fromhex(lease["sig"]))
        if type(lease["dev"]) is bool and type(lease["expires"]) is int and lease["expires"]<=time.time()+TTL+300:
            return lease
    except (ValueError,TypeError,KeyError):
        pass
    return {}


def operator(data):
    return (Path(data)/"registry.key").is_file()


def info(data):
    reg=read(data,"device.json")
    return dict(operator=operator(data), name=reg.get("name",""), device=identity(reg["secret"]) if reg else "",
                synced=verified(data).get("expires",TTL)-TTL)


def setup(data, nickname):
    from .settings import atomic_json
    reg=read(data,"device.json") or dict(secret=secrets.token_hex(32))
    reg["name"]=nickname.strip()[:32] or "助手-"+identity(reg["secret"])[:6]
    atomic_json(Path(data)/"device.json",reg)


def sync(data):
    from .provider import NoRedirect
    from .admin import AdminApp
    from .upgrade import VERSION
    from .settings import atomic_json
    from .edition import offline
    reg=read(data,"device.json")
    if not reg or offline(data):
        return
    s=AdminApp(data,"http://127.0.0.1").status()
    old=verified(data)
    payload=dict(name=reg["name"],version=VERSION,uses=s["daily_uses"],limit=s["daily_use_limit"],
                 active=bool(old.get("dev") and old["expires"]>time.time()),
                 phase=s["phase"] if s["phase"] in STATES else "unknown")
    request=Request(URL,json.dumps(payload).encode(),headers={"Content-Type":"application/json",
                     "User-Agent":"ZhongYuNoteAI/"+VERSION,"X-ZY-Device":reg["secret"]})
    with build_opener(NoRedirect()).open(request,timeout=12) as res:
        lease=json.loads(res.read(2048))
    if not verified(data,lease) or lease["expires"]<=time.time():
        raise ValueError("登记响应无效")
    atomic_json(Path(data)/"device-lease.json",lease)
    if not old or old["dev"]!=lease["dev"]:
        (Path(data)/"wake.request").touch()


def pulse(data,stop):
    import logging
    while not stop.is_set():
        try:
            sync(data)
        except Exception as exc:
            logging.warning("device_sync_failed %s",type(exc).__name__)
        stop.wait(60 if (Path(data)/"device.json").exists() else 5)


def database(data):
    if not operator(data):
        raise ValueError("此节点没有用户管理权限")
    db=sqlite3.connect(str(Path(data)/"devices.sqlite3"),timeout=10)
    db.row_factory=sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS devices(
        id TEXT PRIMARY KEY, name TEXT, version TEXT, phase TEXT, uses INTEGER, quota INTEGER,
        first INTEGER, seen INTEGER, dev INTEGER DEFAULT 0, active INTEGER DEFAULT 0)""")
    return db


def receive(data, secret, body):
    if not re.fullmatch("[a-f0-9]{64}",secret):
        raise ValueError("无效客户端")
    device=identity(secret)
    now=int(time.time())
    if (set(body)!={"name","version","phase","uses","limit","active"}
            or not isinstance(body["name"],str) or not 1<=len(body["name"])<=32
            or not re.fullmatch(r"v[0-9.]{3,16}",str(body["version"])) or body["phase"] not in STATES
            or type(body["active"]) is not bool
            or any(type(body[k]) is not int or not 0<=body[k]<=10000 for k in ("uses","limit"))):
        raise ValueError("登记字段无效")
    with closing(database(data)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT dev,seen FROM devices WHERE id=?",(device,)).fetchone()
        if row and now-row["seen"]<5:
            raise ValueError("请稍后同步")
        if not row:
            if db.execute("SELECT count(*) FROM devices WHERE first>?",(now-3600,)).fetchone()[0]>=300:
                raise ValueError("登记频繁，请稍后重试")
            db.execute("INSERT INTO devices(id,first) VALUES (?,?)",(device,now))
        db.execute("UPDATE devices SET name=?,version=?,phase=?,uses=?,quota=?,seen=?,active=? WHERE id=?",
                   (body["name"],body["version"],body["phase"],body["uses"],body["limit"],now,body["active"],device))
        dev=bool(row and row["dev"])
    key=eddsa.import_private_key((Path(data)/"registry.key").read_bytes())
    sig=eddsa.new(key,"rfc8032").sign(message(device,dev,now+TTL))
    return dict(dev=dev,expires=now+TTL,sig=sig.hex())


def manage(data,body):
    with closing(database(data)) as db,db:
        if "id" in body:
            if type(body.get("dev")) is not bool or not db.execute(
                    "UPDATE devices SET dev=? WHERE id=?",(body["dev"],body["id"])).rowcount:
                raise ValueError("账号或版本无效")
        term=str(body.get("q",""))[:64]
        page=max(1,min(int(body.get("page",1)),100000))
        where=" FROM devices WHERE instr(name,?) OR instr(id,?)"
        args=(term,term)
        total=db.execute("SELECT count(*)"+where,args).fetchone()[0]
        rows=db.execute("SELECT *"+where+" ORDER BY first DESC,id LIMIT 50 OFFSET ?",args+(50*(page-1),))
        return dict(total=total,rows=[dict(r) for r in rows],now=int(time.time()))
