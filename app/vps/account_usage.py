"""School-verified account allowance. The server owns admission and the calendar."""
import contextlib
import datetime as dt
import hashlib
import sqlite3

from . import registry, student_client as cloud
from .settings import atomic_json, load_config, student_link


def day():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()


def binding(folder):
    link=student_link(folder)
    if link:
        return link
    state=registry.read(folder,"personal-sync.json").get("state")
    if state=="synced":
        return registry.read(folder,"personal-device.json") or {"needs_login":True}
    if state in ("pending","failed"):
        return {"needs_login":True}
    return {}


def cached(folder):
    link=binding(folder)
    usage=registry.read(folder,"account-usage.json")
    if link.get("salt") and usage.get("owner")==link["salt"] and usage.get("day")==day():
        return usage
    return {}


def fingerprint(job):
    return hashlib.sha256(("zy-use-v1:"+job).encode()).hexdigest()


def request(folder,link,limit,**fields):
    if link.get("needs_login") or not link.get("token"):
        raise cloud.TemporaryError("请先在此设备完成学生中心同步")
    if not link.get("activated"):
        cloud.post(cloud.PORTAL+"activate",{},link["token"])
    data=dict(owner=link["salt"],revision=link["revision"],limit=limit,**fields)
    reply=cloud.post(cloud.PORTAL+"usage",data,link["token"],timeout=12)
    if (type(reply.get("used")) is not int or type(reply.get("limit")) is not int
            or not 1<=reply["limit"]<=10000 or reply["used"]<0 or not isinstance(reply.get("day"),str)):
        raise cloud.TemporaryError("未收到有效的账号用量")
    return reply


def sync(folder,job=None):
    link=binding(folder)
    if not link:return None
    limit=load_config(folder)["daily_use_limit"]
    # Migrate today's local admissions once, before allowing the first new job.
    # Send only opaque fingerprints, never note names, content or model keys.
    known=cached(folder)
    if not known:
        today=day()
        with contextlib.closing(sqlite3.connect((folder/"worker.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)) as db:
            ids=[fingerprint(row[0]) for row in db.execute("SELECT job_id FROM daily_uses WHERE day=?",(today,))]
        for offset in range(0,len(ids),400):
            request(folder,link,limit,day=today,previous=ids[offset:offset+400])
    result=request(folder,link,limit,**({"job":fingerprint(job)} if job else {}))
    snapshot={key:result[key] for key in ("day","used","limit")}
    if binding(folder).get("token")==link["token"]:
        from .settings import configuration_lock
        with configuration_lock(folder):
            old=cached(folder)
            snapshot["used"]=max(snapshot["used"],old.get("used",0))
            atomic_json(folder/"account-usage.json",dict(snapshot,owner=link["salt"]))
    if not job:return snapshot
    action=result.get("decision")
    if action=="allow":return result["day"]
    if action in ("full","duplicate"):return False
    raise cloud.TemporaryError("正在等待账号模型同步，请稍后重试")
