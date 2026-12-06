"""Serialize all-account backups, run each cloud client in its own process."""
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from vps import notebook_archive as native, transfer
from vps.settings import credentials_lock, load_config,load_credentials


def run_account(mode,stage):
    from vps.channel import Channel
    from vps.state import Store
    data=Path(os.environ["ZY_DATA_DIR"])
    if mode == "rebuild":
        from .rebuild import rebuild
        with credentials_lock(data, exclusive=True), contextlib.closing(Store(data/"worker.sqlite3")) as store:
            creds=load_credentials(data)
            if native.account_id(creds)!=stage.name:raise ValueError("导入期间账号已变化，请重新选择备份")
            store.bind_account(creds)
            rebuild(data,stage,store,Channel(creds),native.account_id(creds))
        return
    creds=load_credentials(data)
    owner=native.account_id(creds)
    channel=Channel(creds)
    with contextlib.closing(Store(data/"worker.sqlite3")) as store:
        if mode=="capture":
            cfg=load_config(data)
            nodes=[n for n in channel.children(cfg["work_dir"]) if native.live(n) and str(n["type"])=="0"]
            roots=[n for n in nodes if n["fileId"]==cfg["control_dir"]] if cfg["control_dir"] else [
                n for n in nodes if n["fileName"]==cfg["control_subdir"]]
            if len(roots)>1 or cfg["control_dir"] and not roots:
                raise ValueError("当前助手目录不明确或已移动，请核对账号设置")
            if roots:native.capture(channel,roots[0],owner,stage/"cloud.zip",scope="assistant")
            numbers=[r[0] for r in store.db.execute("SELECT id FROM sessions ORDER BY id")]
            def save(group):
                try:
                    name=transfer.export_bundle(store,group,stage)
                except ValueError:
                    if len(group)==1:raise
                    mid=len(group)//2
                    save(group[:mid])
                    save(group[mid:])
                else:(stage/"exports"/name).replace(stage/name)
            for i in range(0,len(numbers),1000):save(numbers[i:i+1000])
        else:
            if (stage/"cloud.zip").exists():native.restore(channel,stage/"cloud.zip",owner)
            for f in sorted(stage.glob("sessions-*.zip")):transfer.restore(store,f)


def accounts(hub):
    matched={}
    for key in hub.names():
        data=hub.data_dir/"users"/key
        if not (data/"zy_credentials.json").is_file():continue
        identity=native.account_id(load_credentials(data))
        if identity in matched:raise ValueError("配置中存在重复中育账号")
        matched[identity]=data
    return matched


def work(data,mode,stage):
    cmd=[sys.executable]+([] if getattr(sys,"frozen",False) else [str(Path(__file__).resolve().parents[1]/"ai_worker.py")])
    child=subprocess.run(cmd+["--cloud-archive",mode,str(stage)],env=dict(os.environ,ZY_DATA_DIR=str(data)),
                         creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),capture_output=True)
    if child.returncode:
        raise ValueError("账号任务失败，请检查云连接、磁盘空间及助手目录。"+child.stdout.decode("utf8","ignore")[-220:])


class Archives:
    def __init__(self,data_dir,resolve_accounts,personal=False):
        self.resolve_accounts=resolve_accounts
        self.personal=personal
        self.root=Path(data_dir)/"archives"
        self.root.mkdir(exist_ok=True)
        self.lock=threading.Lock()
        self.task=None
        self.state={"busy":False,"message":""}

    @staticmethod
    def valid(name):
        if not re.fullmatch(r"notebooks-[0-9a-f]{24}\.zip",str(name)):raise ValueError("备份名称无效")
        return name

    def list(self):
        return dict(self.state,files=[p.name for p in sorted(self.root.glob("notebooks-*.zip"),key=lambda f:f.stat().st_mtime,reverse=True)])

    def upload(self,b,session):
        owner=hashlib.sha256(session["token"].encode()).hexdigest()[:20]
        with self.lock:
            if b["action"]=="begin":
                for p in self.root.glob("*.part"):
                    if time.time()-p.stat().st_mtime>3600:p.unlink(missing_ok=True)
                if len(list(self.root.glob("*.part")))>=5:raise ValueError("请等待当前上传结束")
                key=secrets.token_hex(12)
                (self.root/(owner+key+".part")).touch(exist_ok=False)
                return {"key":key}
            key=b["key"]
            if not re.fullmatch("[a-f0-9]{24}",key):raise ValueError("无效上传编号")
            p=self.root/(owner+key+".part")
            if not p.is_file():raise ValueError("上传不存在")
            if b["action"]=="chunk":
                blob=base64.b64decode(b["data"],validate=True)
                if p.stat().st_size!=b["offset"] or shutil.disk_usage(p.parent).free<len(blob)+16*1024**2:
                    raise ValueError("分块顺序错误或空间不足")
                with p.open("ab") as f:f.write(blob)
                return {"ok":True}
            if b["action"]=="finish":
                if self.personal and b.get("purpose")=="rebuild":
                    inner = "conversation.json"
                    if zipfile.is_zipfile(p):
                        with zipfile.ZipFile(p) as z:
                            if "accounts.json" in z.namelist(): inner = None
                            elif "manifest.json" in z.namelist(): inner = "sessions-"+key+".zip"
                            else: raise ValueError("请选择笔记备份包或会话包")
                    if inner:
                        if p.stat().st_size>transfer.MAX_BYTES:raise ValueError("会话文件超过 64 MiB")
                        owner_id, = self.resolve_accounts()
                        member=owner_id+"/"+inner
                        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                            wrapped=Path(tmp)/"archive.zip"
                            with zipfile.ZipFile(wrapped,"w") as z:
                                z.write(p,member)
                                z.writestr("accounts.json",json.dumps(dict(format="zhongyu-hub-v1",
                                    accounts=[owner_id],files={member:p.stat().st_size})))
                            wrapped.replace(p)
                with zipfile.ZipFile(p) as z:
                    if z.getinfo("accounts.json").file_size>1024*1024:raise ValueError("无效整机备份")
                    if json.loads(z.read("accounts.json"))["format"]!="zhongyu-hub-v1":raise ValueError("无效整机备份")
                name="notebooks-"+key+".zip"
                p.replace(self.root/name)
                return {"name":name}
            if b["action"]=="cancel":p.unlink();return {"ok":True}
            raise ValueError("无效操作")

    def start(self,mode,name=None):
        with self.lock:
            if self.task and self.task.is_alive():raise ValueError("已有任务在运行")
            users=self.resolve_accounts()
            if not users:raise ValueError("请先配置中育账号")
            if mode=="restore" and self.personal:raise ValueError("请刷新用户端，使用「导入并在平板新建」")
            if mode=="restore" or mode=="rebuild" and self.personal:name=self.valid(name)
            elif mode!="capture":raise ValueError("未知操作")
            self.state=dict(busy=True,message="准备中")
            def run():
                try:
                    with tempfile.TemporaryDirectory(dir=self.root) as t:
                        stage=Path(t)
                        if mode=="capture":
                            pack=stage/"complete.zip"
                            inventory={}
                            with zipfile.ZipFile(pack,"w",allowZip64=True) as z:
                                for i,(identity,data) in enumerate(users.items()):
                                    self.state=dict(busy=True,message=f"正在备份第 {i+1}/{len(users)} 个账号")
                                    folder=stage/identity
                                    folder.mkdir()
                                    work(data,mode,folder)
                                    for file in folder.glob("*.zip"):
                                        name_in_pack=identity+"/"+file.name
                                        inventory[name_in_pack]=file.stat().st_size
                                        z.write(file,name_in_pack)
                                    shutil.rmtree(folder)
                                z.writestr("accounts.json",json.dumps(dict(format="zhongyu-hub-v1",accounts=list(users),files=inventory)))
                            name_out="notebooks-"+secrets.token_hex(12)+".zip"
                            pack.replace(self.root/name_out)
                        else:
                            with zipfile.ZipFile(self.root/name) as z:
                                if z.getinfo("accounts.json").file_size>1024*1024:raise ValueError("备份清单过大")
                                m=json.loads(z.read("accounts.json"))
                                ids=m["accounts"]
                                if m["format"]!="zhongyu-hub-v1" or not ids or len(set(ids))!=len(ids) or not set(ids)<=set(users):
                                    raise ValueError("请先连接包中对应的中育账号；多账号包请在一体机还原")
                                expected=m["files"]
                                actual={f.filename:f.file_size for f in z.infolist() if f.filename!="accounts.json"}
                                if actual!=expected:raise ValueError("备份内容缺失或大小与清单不符")
                                for identity in ids:(stage/identity).mkdir()
                                for member in z.infolist():
                                    if member.filename=="accounts.json":continue
                                    match=re.fullmatch(r"([0-9a-f]{64})/(cloud\.zip|sessions-[a-f0-9]{24}\.zip|conversation\.json)",member.filename)
                                    if not match or match[1] not in ids or member.file_size>shutil.disk_usage(stage).free:raise ValueError("无效文件或磁盘空间不足")
                                    target=stage/member.filename
                                    with target.open("xb") as out,z.open(member) as src:shutil.copyfileobj(src,out,1024**2)
                                for identity in ids:
                                    cloud=stage/identity/"cloud.zip"
                                    if cloud.exists():
                                        with zipfile.ZipFile(cloud) as inner:native.validate(inner,identity)
                                for i,identity in enumerate(ids):
                                    self.state=dict(busy=True,message=f"正在恢复第 {i+1}/{len(ids)} 个账号")
                                    work(users[identity],mode,stage/identity)
                    messages={"capture":"可下载完整备份包。","restore":"请在各账号平板根目录同步查看恢复副本。",
                              "rebuild":"已恢复用户端会话并绑定助手目录。请在平板同步后查看。"}
                    self.state=dict(busy=False,message="已完成。"+messages[mode])
                except Exception as exc:
                    self.state=dict(busy=False,message="操作中断。"+(str(exc) if isinstance(exc,ValueError) else type(exc).__name__)+" 可重试同一份备份。")
            self.task=threading.Thread(target=run,daemon=True)
            self.task.start()
            return self.list()

def personal(data_dir):
    def resolve():
        return {native.account_id(load_credentials(data_dir)):Path(data_dir)}
    return Archives(data_dir,resolve,personal=True)


def dispatch(argv):
    try:
        mode,folder=argv[-2:]
        if mode not in ("capture","restore","rebuild"):raise ValueError("未知任务")
        from . import locks
        data=Path(os.environ["ZY_DATA_DIR"])
        with (data/"cloud-archive.lock").open("a+b") as handle:
            try:locks.flock(handle,locks.LOCK_EX|locks.LOCK_NB)
            except BlockingIOError:raise ValueError("此账号正在备份或恢复，请稍后再试")
            try:run_account(mode,Path(folder))
            finally:locks.flock(handle,locks.LOCK_UN)
    except Exception as exc:
        print(str(exc)[:180] if isinstance(exc,ValueError) else type(exc).__name__)
        return 1
    return 0
