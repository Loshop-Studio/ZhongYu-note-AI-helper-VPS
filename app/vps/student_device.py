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
from urllib.parse import urlsplit

from . import registry, student_client as cloud
from .settings import (atomic_json, configuration_lock, credentials_lock, has_credentials, load_credentials,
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
    return (school_origin(c["apiBase"]),c["userName"])==(school_origin(school),name)


def school_origin(value):
    parsed=urlsplit(value.rstrip("/"))
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path:
        return value.rstrip("/")
    default=80 if parsed.scheme=="http" else 443
    return (parsed.scheme,parsed.hostname,parsed.port or default)


def workspace(app,school,name):
    root=app.data_dir
    if hasattr(app,"names"):
        names=app.names()
        owner=account_key(school,name)
        for key,row in names.items():
            folder=root/"users"/key
            if row.get("student_owner")==owner or matches(folder,school,name):
                if row["archived"]:
                    raise ValueError("此账号已归档，请先在一体机管理台恢复账号。")
                return folder
        key=secrets.token_hex(16)
        folder=app.account(key).data_dir
        names[key]=dict(name=name,archived=False,student_owner=owner)
        atomic_json(root/"accounts.json",names)
        return folder
    if matches(root,school,name):
        return root
    return root/"student-users"/account_key(school,name)


def account_key(school,name):
    return hashlib.sha256(json.dumps([school,name]).encode()).hexdigest()


def refresh_session(folder,link):
    # Login and model decryption have already succeeded. Only rotate session
    # metadata if the running worker will see identical credentials and model.
    with configuration_lock(folder):
        current=student_link(folder)
        if not current or any(current.get(k)!=link[k] for k in ("credentials","salt","model","revision")):
            return False
        atomic_json(folder/"student-link.json",{k:v for k,v in link.items() if k!="initial_prompt"})
        return True


def apply_prompt(folder,link):
    initial=link.pop("initial_prompt",None)
    if initial:
        from . import account_prompt
        packet,stamp=account_prompt.prepare(folder,link["salt"])
        if initial.get("revision") and ("text" not in packet or packet["revision"]==0):
            account_prompt.apply(folder,stamp,initial)


def apply_link(app,folder,link):
    root=app.data_dir
    identity=link["credentials"]
    if matches(folder,identity["apiBase"],identity["userName"]):
        identity["apiBase"]=load_credentials(folder)["apiBase"]
    hub=hasattr(app,"names")
    if hub and refresh_session(folder,link):
        apply_prompt(folder,link)
        if not load_config(folder)["worker_enabled"]:
            update_config(folder,{"worker_enabled":True})
        (folder/"wake.request").touch()
        return
    with credentials_lock(folder,exclusive=True,blocking=not hub):
        changes={"worker_enabled":True}
        if folder!=root and not (folder/"ai_config.json").exists():
            host_config=load_config(root)
            changes.update({k:host_config[k] for k in ("font_regular","font_bold","font_symbols") if host_config[k]})
        apply_prompt(folder,link)
        with configuration_lock(folder):
            atomic_json(folder/"student-link.json",link)
        registry.setup(folder,registry.read(folder,"device.json").get("name") or link["credentials"]["userName"])
        update_config(folder,changes)
        (folder/"wake.request").touch()
    if not hasattr(app,"names"):
        key="original" if folder==root else folder.name
        atomic_json(root/"student-active.json",{"workspace":key})


def connect(app,env,body):
    from . import student_sessions
    if app.personal_vps:
        raise ValueError("个人端只使用设置中保存的中育账号。")
    school=str(body.get("school","")).strip().rstrip("/")
    name=str(body.get("username","")).strip()
    password=body.get("password")
    label=str(body.get("device","")).strip() or device_name(app)
    allow_http=body.get("allow_http") is True
    if not name or len(name)>256 or not isinstance(password,str) or not 1<=len(password)<=256 or len(label)>64:
        raise ValueError("请填写有效的中育账号、密码和设备名称。")
    with app.student_lock:
        instance=machine(app.data_dir)
    auth=cloud.login(school,name,password,instance,label,allow_http)
    profile,token=auth["profile"],auth["token"]
    if not profile["verified"] or profile["username"].casefold()!=name.casefold():
        raise ValueError("学生中心未确认此中育账号。")
    school,name=profile["school"],profile["username"]
    with app.student_lock:
        folder=workspace(app,school,name)
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        local_school=load_credentials(folder)["apiBase"] if matches(folder,school,name) else school
        with contextlib.closing(Store(folder/"worker.sqlite3")) as store:
            store.bind_account(dict(apiBase=local_school,userName=name))
        fields=body.get("settings")
        if fields is None and body.get("import_legacy") is True and not profile["keys"] and matches(folder,school,name):
            from .settings import load_key
            config=load_config(folder)
            fields=dict(provider=config["provider"],base=config["deepseek_base_url"],model=config["model"],
                        key=load_key(folder,allow_environment=False))
        if fields is not None:
            if not isinstance(fields,dict):
                raise ValueError("模型设置格式无效。")
            profile=cloud.save_model(profile,password,token,fields)
        problem=""
        link=None
        if profile["active"]:
            try:
                link=cloud.binding(profile,password,token,label)
            except ValueError as exc:
                problem=str(exc)
        if link:
            apply_link(app,folder,link)
        context=dict(school=school,name=name,password=password,label=label,allow_http=allow_http,
                     salt=profile["salt"],revision=profile["revision"],problem=problem,provider=profile["active"],token=token,local_school=local_school)
        headers=student_sessions.issue(app,env,folder,context)
    return dict(username=name,device=label,provider=profile["active"],model=link["model"]["model"] if link else "",
                configured=bool(link),workspace="/"),headers


def save_student_model(app,env,folder,ctx,data):
    from . import student_sessions
    fields={k:data.get(k,"") for k in ("provider","base","model","key")}
    profile=dict(salt=ctx["salt"],school=ctx["school"],username=ctx["name"],revision=int(data["revision"]))
    password=ctx["password"]
    with app.student_lock:
        link=student_link(folder)
        token=link["token"] if link and not ctx.get("problem") and not link.get("needs_login") else ctx["token"]
        try:
            saved=cloud.save_model(profile,password,token,fields)
        except cloud.SessionExpired:
            auth=cloud.login(ctx["school"],ctx["name"],password,machine(app.data_dir),ctx["label"],ctx["allow_http"])
            fresh=auth["profile"]
            if not fresh["verified"] or (fresh["school"],fresh["username"],fresh["salt"])!=(ctx["school"],ctx["name"],ctx["salt"]):
                raise ValueError("账号已变化，请重新登录。")
            token=auth["token"]
            saved=cloud.save_model(profile,password,token,fields)
        new_link=cloud.binding(saved,password,token,ctx["label"])
        apply_link(app,folder,new_link)
        return student_sessions.issue(app,env,folder,dict(ctx,revision=saved["revision"],provider=saved["active"],problem="",token=token))


def heartbeat(folder):
    link=student_link(folder)
    if not link or link.get("needs_login"):
        return
    with contextlib.closing(sqlite3.connect(str(folder/"worker.sqlite3"))) as db:
        row=db.execute("SELECT value FROM meta WHERE key='worker_phase'").fetchone()
    phase=row[0] if row and row[0] in ("idle","processing","paused","error") else "idle"
    if not load_config(folder)["worker_enabled"]:
        phase="paused"
    if not link.get("activated"):
        cloud.post(cloud.PORTAL+"activate",{},link["token"])
    from . import account_prompt
    reply=account_prompt.heartbeat(folder,link,phase,
        lambda body: cloud.post(cloud.PORTAL+"heartbeat",body,link["token"]))
    updated=link
    profile=reply.get("profile")
    if profile:
        creds=link["credentials"]
        if (profile["salt"],school_origin(profile["school"]),profile["username"])!=(link["salt"],school_origin(creds["apiBase"]),creds["userName"]):
            raise ValueError("账号绑定发生变化，请重新登录。")
        try:
            updated=cloud.binding(profile,creds["password"],link["token"],link["label"])
            updated.pop("initial_prompt",None)
            updated["credentials"]["apiBase"]=creds["apiBase"]
        except ValueError:
            cloud.post(cloud.PORTAL+"heartbeat",{"phase":"error"},link["token"])
            raise
    if profile or not link.get("activated"):
        with credentials_lock(folder,exclusive=True,blocking=False), configuration_lock(folder):
            current=student_link(folder)
            if current.get("token")==link["token"] and current["revision"]==link["revision"]:
                updated["activated"]=True
                atomic_json(folder/"student-link.json",updated)
                if profile:
                    (folder/"wake.request").touch()


def presence(folder,stop):
    import logging
    next_personal = next_usage = 0
    while not stop.is_set():
        previous=student_link(folder)
        try:
            if (folder/"personal-sync.json").is_file():
                from .personal_sync import publish_pending, refresh
                publish_pending(folder)
                if time.monotonic() >= next_personal:
                    refresh(folder)
                    next_personal = time.monotonic() + 20
            heartbeat(folder)
            if time.monotonic()>=next_usage:
                from . import account_usage
                next_usage=time.monotonic()+30
                link=account_usage.binding(folder)
                if link.get("activated") and not link.get("needs_login"):
                    account_usage.sync(folder)
        except cloud.SessionExpired:
            with configuration_lock(folder):
                current=student_link(folder)
                if current and current["token"]==previous.get("token"):
                    atomic_json(folder/"student-link.json",dict(current,needs_login=True))
                    (folder/"wake.request").touch()
        except BlockingIOError:
            pass
        except Exception as exc:
            logging.warning("student_sync_failed %s",type(exc).__name__)
        stop.wait(20 if (folder/"student-link.json").exists() else 3)
    link=student_link(folder)
    if link:
        try:
            cloud.post(cloud.PORTAL+"offline",{},link["token"],timeout=3)
        except ValueError:
            pass
