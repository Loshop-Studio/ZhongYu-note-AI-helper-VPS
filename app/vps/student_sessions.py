"""Browser sessions scoped to one verified identity and its local notebook database."""
import json
import re
import secrets
import time
from http.cookies import SimpleCookie, CookieError
from Crypto.Cipher import AES
from . import admin
from .admin import HTTPError, digest

LIFETIME=8*3600


def name(app,kind):
    return ("__Host-" if app.secure else "")+"zy_student_device_"+kind


def cookie(app,kind,value,age):
    return ("Set-Cookie","%s=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d%s" %
            (name(app,kind),value,age,"; Secure" if app.secure else ""))


def read_cookie(app,env,kind):
    try:
        item=SimpleCookie(env.get("HTTP_COOKIE","")).get(name(app,kind))
        if item and re.fullmatch("[0-9a-f]{64}",item.value):
            return item.value
    except CookieError:
        pass
    return ""


def issue(app,env,folder,context):
    token=secrets.token_hex(32)
    csrf=secrets.token_hex(32)
    relative=folder.relative_to(app.data_dir).as_posix()
    aes=AES.new(bytes.fromhex(token),AES.MODE_GCM,nonce=secrets.token_bytes(12))
    aes.update(relative.encode())
    ciphertext,tag=aes.encrypt_and_digest(json.dumps(context).encode())
    previous=read_cookie(app,env,"session")
    try:
        operator=SimpleCookie(env.get("HTTP_COOKIE","")).get(admin.COOKIE)
    except CookieError:
        operator=None
    with app.auth() as db:
        if operator:
            db.execute("DELETE FROM sessions WHERE token=?",(digest(operator.value),))
        db.execute("DELETE FROM student_web WHERE token=? OR expires<=?",(digest(previous),time.time()))
        db.execute("INSERT INTO student_web VALUES (?,?,?,?,?)",
                   (digest(token),csrf,relative,aes.nonce+tag+ciphertext,time.time()+LIFETIME))
    headers=[cookie(app,"session",token,LIFETIME),cookie(app,"challenge","",0)]
    if operator:
        headers.append(("Set-Cookie",app.cookie(age=0)))
    return headers


def current(app,env):
    token=read_cookie(app,env,"session")
    if not token:
        return None
    with app.auth() as db:
        row=db.execute("SELECT * FROM student_web WHERE token=? AND expires>?",(digest(token),time.time())).fetchone()
    if row is None:
        return None
    scope=row["scope"]
    if not re.fullmatch(r"(?:\.|student-users/[a-f0-9]{64}|users/[a-f0-9]{32})",scope):
        raise HTTPError(403,"账号目录无效。")
    folder=(app.data_dir/scope).resolve()
    if folder!=app.data_dir/scope or not folder.is_dir():
        raise HTTPError(403,"账号目录不可用。")
    if hasattr(app,"names") and app.names().get(folder.name,{}).get("archived",True):
        raise HTTPError(403,"此账号已归档。")
    blob=row["context"]
    aes=AES.new(bytes.fromhex(token),AES.MODE_GCM,nonce=blob[:12])
    aes.update(scope.encode())
    ctx=json.loads(aes.decrypt_and_verify(blob[28:],blob[12:28]))
    # A restored/reassigned data directory must never inherit an old browser session.
    from contextlib import closing
    from .state import Store
    expected=digest(json.dumps([ctx["local_school"].rstrip("/"),ctx["name"]]))
    with closing(Store(folder/"worker.sqlite3",readonly=True)) as store:
        if store.meta("account")!=expected:
            raise HTTPError(403,"此账号目录的归属已变化，请重新登录。")
    return folder,ctx,row["csrf"]


def logout(app,env):
    with app.auth() as db:
        db.execute("DELETE FROM student_web WHERE token=?",(digest(read_cookie(app,env,"session")),))
    return cookie(app,"session","",0)
