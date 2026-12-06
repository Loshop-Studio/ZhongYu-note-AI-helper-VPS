"""Portable conversation archives. Imported history has no runnable cloud jobs."""
import base64
import datetime
import hashlib
import io
import json
import math
import os
from pathlib import Path
import secrets
import time
import zipfile
from .settings import configuration_lock, load_config

MAX_BYTES = 64 * 1024 * 1024
FIELDS = ("question","answer","created","completed","day","model","images","metadata","outcome","context_epoch")


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS imported_sessions(
        digest TEXT PRIMARY KEY, session_id INTEGER UNIQUE REFERENCES sessions(id) ON DELETE CASCADE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS imported_images(
        exchange_id INTEGER PRIMARY KEY REFERENCES exchanges(id) ON DELETE CASCADE,url TEXT,png BLOB)""")


def cached(db, row):
    image = db.execute("SELECT url,png FROM illustrations WHERE job_id=?", (row["job_id"],)).fetchone()
    if image is None and row["job_id"] is None and db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='imported_images'").fetchone():
        image=db.execute("SELECT url,png FROM imported_images WHERE exchange_id=?", (row["id"],)).fetchone()
    return image


def export_bundle(store, selected, directory):
    if not isinstance(selected,list) or not 1<=len(selected)<=1000 or any(type(n) is not int or n<=0 for n in selected):
        raise ValueError("请选择 1 至 1000 个会话")
    root=Path(directory)/"exports"
    root.mkdir(mode=0o700,exist_ok=True)
    name="sessions-"+secrets.token_hex(12)+".zip"
    stage=root/("."+name)
    size=0
    written=set()
    config=load_config(store.path.parent)
    try:
        with store.db as db, zipfile.ZipFile(stage,"w",compression=zipfile.ZIP_DEFLATED) as z:
            db.execute("BEGIN")
            sessions=[]
            for number in dict.fromkeys(selected):
                s=dict(store.session(number))
                doc={"session":s,"exchanges":[],"assistant_name":config["control_subdir"],
                     "source_root":config["control_dir"]}
                doc["folders"]=[r[0][8:] for r in db.execute(
                    "SELECT key FROM meta WHERE key LIKE 'session:%' AND value=? ORDER BY key",(str(number),))]
                for row in db.execute("SELECT * FROM exchanges WHERE session_id=? ORDER BY id",(number,)):
                    item={k:row[k] for k in FIELDS}
                    for k in ("images","metadata"):
                        item[k]=json.loads(item[k])
                    image=cached(db,row)
                    if image:
                        url,png=image
                        digest=hashlib.sha256(png).hexdigest()
                        item["illustration"]={"url":url,"sha256":digest}
                        if digest not in written:
                            size+=len(png)
                            if size>MAX_BYTES:raise ValueError("会话包超过 64 MiB，请分批导出")
                            z.writestr("images/"+digest+".png",png)
                            written.add(digest)
                    doc["exchanges"].append(item)
                content=json.dumps(doc,ensure_ascii=False).encode()
                size+=len(content)
                if size>MAX_BYTES:raise ValueError("会话包超过 64 MiB，请分批导出")
                path="sessions/%d.json"%number
                z.writestr(path,content)
                sessions.append(path)
            z.writestr("manifest.json",json.dumps({"format":"zhongyu-sessions","version":1,"sessions":sessions}))
        if stage.stat().st_size>MAX_BYTES:raise ValueError("请分批导出")
        os.replace(stage,root/name)
        return name
    finally:
        stage.unlink(missing_ok=True)


def check_doc(doc):
    s=doc["session"]
    rows=doc["exchanges"]
    if ("folders" in doc and (not isinstance(doc["folders"],list) or
            not all(isinstance(fid,str) for fid in doc["folders"])) or
            "source_root" in doc and not isinstance(doc["source_root"],str)):
        raise ValueError("会话的来源目录无效")
    def stamp(v):return type(v) in (int,float) and math.isfinite(v) and 0<=v<=253402300799
    def epoch(v):return type(v) is int and 0<=v<2**31
    if not isinstance(s["title"],str) or not 1<=len(s["title"])<=500 or not stamp(s["created"]) or not epoch(s["context_epoch"]) or not isinstance(rows,list):
        raise ValueError("会话信息无效")
    for r in rows:
        if (not isinstance(r["question"],str) or r["answer"] is not None and not isinstance(r["answer"],str)
                or not stamp(r["created"]) or r["completed"] is not None and not stamp(r["completed"])
                or not epoch(r["context_epoch"]) or not isinstance(r["model"],str)
                or not isinstance(r["metadata"],dict) or not isinstance(r["images"],list)
                or not all(isinstance(u,str) for u in r["images"]) or r["outcome"] not in ("success","pending","failed")):
            raise ValueError("问答记录无效")
        datetime.date.fromisoformat(r["day"])


def snapshot_rows(db,sid):
    rows=[]
    for row in db.execute("SELECT * FROM exchanges WHERE session_id=? ORDER BY id",(sid,)):
        item={k:row[k] for k in FIELDS}
        for key in ("metadata","images"):item[key]=json.loads(item[key])
        image=cached(db,row)
        item["illustration"]=dict(url=image[0],sha256=hashlib.sha256(image[1]).hexdigest()) if image else None
        rows.append(item)
    return rows


def restore(store,source,resolved=None):
    if source.stat().st_size>MAX_BYTES:raise ValueError("文件超过 64 MiB")
    imported=skipped=turns=0
    matches=[]
    try:
        import contextlib,re
        with contextlib.ExitStack() as stack,store.db as db:
            if zipfile.is_zipfile(source):
                z=stack.enter_context(zipfile.ZipFile(source))
                files=z.infolist()
                if len(files)>10000 or sum(f.file_size for f in files)>MAX_BYTES:raise ValueError("会话包过大")
                m=json.loads(z.read("manifest.json"))
                if (m["format"]!="zhongyu-sessions" or m["version"]!=1 or not isinstance(m["sessions"],list)
                        or not 1<=len(m["sessions"])<=1000 or not all(re.fullmatch(r"sessions/[0-9]+\.json",p) for p in m["sessions"])):
                    raise ValueError("未知会话包格式")
                docs=(json.loads(z.read(p)) for p in m["sessions"])
            else:
                z=None
                doc=json.loads(source.read_bytes())
                if doc.get("schema_version")!=2:raise ValueError("请选择会话 ZIP 或旧版 conversation.json")
                docs=[doc]
            db.execute("BEGIN IMMEDIATE")
            schema(db)
            for doc in docs:
                check_doc(doc)
                s=doc["session"]
                normalized=[
                    {k:r.get(k) for k in (*FIELDS,"illustration")} for r in doc["exchanges"]]
                content=[s["title"],s["created"],s["context_epoch"],normalized]
                digest=hashlib.sha256(json.dumps(content,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
                known=db.execute("SELECT session_id FROM imported_sessions WHERE digest=?",(digest,)).fetchone()
                if known:
                    if resolved is not None:matches.append((doc,known[0]))
                    skipped+=1
                    continue
                existing=db.execute("SELECT id FROM sessions WHERE title=? AND created=? AND context_epoch=?",
                                    (s["title"],s["created"],s["context_epoch"])).fetchall()
                same=next((row["id"] for row in existing if snapshot_rows(db,row["id"])[:len(normalized)]==normalized),None)
                if same is not None:
                    if resolved is not None:matches.append((doc,same))
                    skipped+=1
                    continue
                sid=db.execute("INSERT INTO sessions(title,created,context_epoch) VALUES (?,?,?)",
                               (s["title"],s["created"],s["context_epoch"])).lastrowid
                db.execute("INSERT INTO imported_sessions VALUES (?,?)",(digest,sid))
                for r in normalized:
                    values=[json.dumps(r[k],ensure_ascii=False) if k in ("images","metadata") else r[k] for k in FIELDS]
                    eid=db.execute("INSERT INTO exchanges(session_id,"+",".join(FIELDS)+") VALUES ("+
                                   ",".join(["?"]*(len(FIELDS)+1))+")",[sid]+values).lastrowid
                    img=r.get("illustration")
                    if img:
                        h=img["sha256"]
                        if not z or not re.fullmatch("[0-9a-f]{64}",h) or not isinstance(img["url"],str):raise ValueError("图片引用无效")
                        png=z.read("images/"+h+".png")
                        if hashlib.sha256(png).hexdigest()!=h:raise ValueError("配图校验失败")
                        from PIL import Image
                        with Image.open(io.BytesIO(png)) as pic:
                            if pic.format!="PNG" or pic.width*pic.height>8000000:raise ValueError("图片格式无效")
                            pic.verify()
                        db.execute("INSERT INTO imported_images VALUES (?,?,?)",(eid,img["url"],png))
                imported+=1
                turns+=len(normalized)
                if resolved is not None:matches.append((doc,sid))
        if resolved is not None:resolved.extend(matches)
        return dict(imported=imported,skipped=skipped,turns=turns)
    except (KeyError,TypeError,AttributeError,UnicodeError,RuntimeError,zipfile.BadZipFile,OSError,OverflowError,RecursionError) as exc:
        raise ValueError("会话文件无效或损坏，未导入任何会话") from exc


def upload(store,directory,body,owner):
    import re
    root=Path(directory)/"tmp"/"imports"
    root.mkdir(parents=True,mode=0o700,exist_ok=True)
    owner=hashlib.sha256(owner.encode()).hexdigest()[:24]
    with configuration_lock(root):
        if body.get("action")=="begin":
            for old in root.glob("*.part"):
                if time.time()-old.stat().st_mtime>900:old.unlink(missing_ok=True)
            if len(list(root.glob("*.part")))>=12:raise ValueError("导入任务已满，请稍后重试")
            token=secrets.token_hex(16)
            (root/(owner+token+".part")).touch(mode=0o600,exist_ok=False)
            return {"upload":token}
        token=body.get("upload","")
        if not re.fullmatch("[a-f0-9]{32}",token):raise ValueError("导入编号无效")
        path=root/(owner+token+".part")
        if not path.is_file():raise ValueError("导入已结束或超时")
        if body.get("action")=="chunk":
            chunk=base64.b64decode(body["data"],validate=True)
            if body["offset"]!=path.stat().st_size or path.stat().st_size+len(chunk)>MAX_BYTES:raise ValueError("文件大小或分块顺序无效")
            with path.open("ab") as f:f.write(chunk)
            return {"offset":path.stat().st_size}
        try:
            if body.get("action")=="finish":return restore(store,path)
            if body.get("action")=="cancel":return {"ok":True}
            raise ValueError("未知导入操作")
        finally:
            path.unlink(missing_ok=True)
