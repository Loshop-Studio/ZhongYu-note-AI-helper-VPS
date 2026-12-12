"""On-device enrollment, account selection, and presence for the actual worker."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import time

from . import registry, student_client as cloud
from .settings import (atomic_json, credentials_lock, has_credentials, load_credentials,
                       load_config, student_link, update_config)
from .state import Store


def selection(root):
    path=root/"student-active.json"
    if not path.exists():
        return root
    key=json.loads(path.read_text("utf8"))["workspace"]
    if key=="original":
        return root
    if not re.fullmatch("[a-f0-9]{64}",key):
        raise ValueError("本机账号目录无效")
    return root/"student-users"/key


def machine(root):
    path=root/"student-machine.json"
    if not path.exists():
        atomic_json(path,{"instance":secrets.token_hex(16)})
    return json.loads(path.read_text("utf8"))["instance"]


def device_name(app):
    kind="教室一体机" if hasattr(app,"names") else "Windows 个人端" if os.name=="nt" else "VPS"
    return (kind+" · "+socket.gethostname())[:64]


def matches(folder,school,name):
    if not has_credentials(folder):
        return False
    c=load_credentials(folder)
    return (c["apiBase"].rstrip("/"),c["userName"])==(school,name)


def remote_access(app,env,school,name):
    if not app.secure:
        return
    # An Internet-facing private VPS must not let an unrelated student displace its owner.
    from .admin import HTTPError
    if matches(selection(app.data_dir),school,name):
        return
    from http.cookies import SimpleCookie, CookieError
    try:
        cookie=SimpleCookie(env.get("HTTP_COOKIE","")).get("__Host-zy_switch")
        proof,expiry=getattr(app,"student_switch",("",0))
        if cookie and expiry>time.time() and secrets.compare_digest(proof,cookie.value):
            return
    except CookieError:
        pass
    try:
        app.authenticate(env)
    except HTTPError:
        raise HTTPError(403,"此 VPS 已限制账号切换。请从已登录的本机管理台切换，或用当前绑定的中育账号登录。") from None


def connect(app,env,body):
    school=str(body.get("school","")).strip().rstrip("/")
    if school in ("http://sxz.school.zykj.org","http://sxz.api.zykj.org:80"):
        school=cloud.SXZ
    name=str(body.get("username","")).strip()
    password=body.get("password")
    label=str(body.get("device","")).strip() or device_name(app)
    if not name or len(name)>256 or not isinstance(password,str) or not 1<=len(password)<=256 or len(label)>64:
        raise ValueError("请填写有效的中育账号、密码和设备名称。")
    with app.student_lock:
        remote_access(app,env,school,name)
        instance=machine(app.data_dir)
    auth=cloud.login(school,name,password,instance,label,body.get("allow_http") is True)
    profile,token=auth["profile"],auth["token"]
    if not profile["verified"] or profile["username"].casefold()!=name.casefold():
        raise ValueError("学生中心未确认此中育账号。")
    if body.get("settings") is not None:
        if not isinstance(body["settings"],dict):
            raise ValueError("模型设置格式无效。")
        profile=cloud.save_model(profile,password,token,body["settings"])
    link=cloud.binding(profile,password,token,label)
    school,name=profile["school"],profile["username"]
    with app.student_lock:
        remote_access(app,env,school,name)
        root=app.data_dir
        if hasattr(app,"names"):
            names=app.names()
            key=next((k for k in names if matches(root/"users"/k,school,name)),None)
            if key and names[key]["archived"]:
                raise ValueError("此账号已归档，请先在一体机管理台恢复账号。")
            key=key or secrets.token_hex(16)
            folder=app.account(key).data_dir
        else:
            key=hashlib.sha256(json.dumps([school,name]).encode()).hexdigest()
            folder=root if matches(root,school,name) else root/"student-users"/key
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        with credentials_lock(folder,exclusive=True), contextlib.closing(Store(folder/"worker.sqlite3")) as store:
            store.bind_account(link["credentials"])
            changes={"worker_enabled":True}
            if folder!=root and not (folder/"ai_config.json").exists():
                host_config=load_config(root)
                for field in ("font_regular","font_bold","font_symbols"):
                    if host_config[field]:
                        changes[field]=host_config[field]
            atomic_json(folder/"student-link.json",link)
            registry.setup(folder,registry.read(folder,"device.json").get("name") or name)
            update_config(folder,changes)
            (folder/"wake.request").touch()
        if hasattr(app,"names"):
            names.setdefault(key,dict(name=name,archived=False))
            atomic_json(root/"accounts.json",names)
        else:
            atomic_json(root/"student-active.json",{"workspace":"original" if folder==root else key})
        headers=[]
        if app.secure:
            switch=secrets.token_urlsafe(32)
            app.student_switch=(switch,time.time()+900)
            headers.append(("Set-Cookie","__Host-zy_switch="+switch+"; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=900"))
    return dict(username=name,device=label,provider=profile["active"],model=link["model"]["model"]),headers


def heartbeat(folder):
    link=student_link(folder)
    if not link or link.get("needs_login"):
        return
    with contextlib.closing(sqlite3.connect(str(folder/"worker.sqlite3"))) as db:
        row=db.execute("SELECT value FROM meta WHERE key='worker_phase'").fetchone()
    phase=row[0] if row and row[0] in ("idle","processing","paused","error") else "signed_in"
    if not load_config(folder)["worker_enabled"]:
        phase="paused"
    if not link.get("activated"):
        cloud.post(cloud.PORTAL+"activate",{},link["token"])
    reply=cloud.post(cloud.PORTAL+"heartbeat",dict(phase=phase,revision=link["revision"]),link["token"])
    updated=link
    profile=reply.get("profile")
    if profile:
        creds=link["credentials"]
        if (profile["salt"],profile["school"],profile["username"])!=(link["salt"],creds["apiBase"],creds["userName"]):
            raise ValueError("账号绑定发生变化，请重新登录。")
        try:
            updated=cloud.binding(profile,creds["password"],link["token"],link["label"])
        except ValueError:
            cloud.post(cloud.PORTAL+"heartbeat",{"phase":"error"},link["token"])
            raise
    if profile or not link.get("activated"):
        with credentials_lock(folder,exclusive=True,blocking=False):
            current=student_link(folder)
            if current.get("token")==link["token"] and current["revision"]==link["revision"]:
                updated["activated"]=True
                atomic_json(folder/"student-link.json",updated)
                if profile:
                    (folder/"wake.request").touch()


def presence(folder,stop):
    import logging
    while not stop.is_set():
        previous=student_link(folder)
        try:
            heartbeat(folder)
        except cloud.SessionExpired:
            with credentials_lock(folder,exclusive=True):
                current=student_link(folder)
                if current and current["token"]==previous.get("token"):
                    atomic_json(folder/"student-link.json",dict(current,needs_login=True))
                    (folder/"wake.request").touch()
        except BlockingIOError:
            pass
        except Exception as exc:
            logging.warning("student_sync_failed %s",type(exc).__name__)
        stop.wait(60 if (folder/"student-link.json").exists() else 3)
    link=student_link(folder)
    if link:
        try:
            cloud.post(cloud.PORTAL+"offline",{},link["token"],timeout=3)
        except ValueError:
            pass
