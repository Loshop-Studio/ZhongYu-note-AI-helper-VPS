"""One loopback admin, isolated account directories and supervised workers."""
import os
import logging
import hub_boot
from pathlib import Path
import re
import sys
import threading
import secrets
import subprocess
import webbrowser
from waitress import create_server
import ai_worker
from vps import admin, registry, edition, hub_update
from vps.admin import AdminApp, HTTPError
from vps.settings import load_config, update_config, atomic_json, credentials_lock, has_credentials, load_credentials
from vps.state import Store, instance_lock

ORIGIN="http://127.0.0.1:18766"


class Account(AdminApp):
    def __init__(self, hub, folder):
        self.hub=hub
        super().__init__(folder,hub.origin)

    def authenticate(self, env):
        return self.hub.authenticate(env)

    def status(self):
        return dict(super().status(),account=self.hub.names()[self.data_dir.name]["name"])

    def mutate(self,path,body,session):
        if path=="/api/upgrade":
            raise HTTPError(400,"请在一体机管理台的「本机账号」页检查更新。")
        with self.hub.lock:
            if self.hub.names()[self.data_dir.name]["archived"]:
                raise HTTPError(409,"账号已归档")
            if path=="/api/credentials":
                if "nickname" in body:
                    body["nickname"]=self.hub.names()[self.data_dir.name]["name"]
                creds=load_credentials(self.data_dir) if has_credentials(self.data_dir) else {}
                def login(c):
                    return (c.get("apiBase","").rstrip("/").casefold(), c.get("userName","").strip().casefold())
                for other in self.hub.names():
                    other_folder=self.data_dir.parent/other
                    if other!=self.data_dir.name and has_credentials(other_folder) and login(dict(creds,**body))==login(
                            load_credentials(other_folder)):
                        raise HTTPError(409,"此中育账号已存在，请切换账号或恢复已归档账号。")
            return super().mutate(path,body,session)


class Hub(AdminApp):
    def __init__(self,data,origin=ORIGIN):
        super().__init__(data,origin)
        from vps.account_archive import Archives,accounts
        self.archives=Archives(self.data_dir,lambda:accounts(self))
        self.lock=threading.RLock()
        self.student_lock=self.lock
        self.accounts={}
        self.running={}

    def names(self):
        import json
        path=self.data_dir/"accounts.json"
        return json.loads(path.read_text("utf8")) if path.exists() else {}

    def account(self,key):
        with self.lock:
            if key not in self.accounts:
                folder=self.data_dir/"users"/key
                folder.mkdir(parents=True,exist_ok=True)
                Store(folder/"worker.sqlite3").close()
                self.accounts[key]=Account(self,folder)
            return self.accounts[key]

    def status(self):
        return {"hub":True,"version":hub_update.VERSION,"platform":hub_update.TARGET}

    def mutate(self,path,body,session):
        if path.startswith("/api/auth/"):
            return super().mutate(path,body,session)
        if path=="/api/upgrade":
            if "target" in body and self.archives.state["busy"]:
                raise HTTPError(409,"正在备份或恢复，请完成后再更新。")
            return hub_update.prepare(self.data_dir,body),[]
        if path=="/api/archive-upload":return self.archives.upload(body,session),[]
        if path=="/api/archives":
            if not body.get("action"):return self.archives.list(),[]
            return self.archives.start(body["action"],body.get("name")),[]
        if path!="/api/accounts":
            raise HTTPError(404,"请选择账号")
        with self.lock:
            names=self.names()
            action=body.get("action")
            key=body.get("id")
            if action in ("add","rename"):
                name=str(body.get("name","")).strip()
                if not name or len(name)>32 or any(v["name"]==name for v in names.values()):
                    raise ValueError("请填写不重复的昵称，最长 32 字")
                if action=="add":
                    key=secrets.token_hex(16)
                    names[key]=dict(name=name,archived=False)
                    self.account(key)
                else:
                    names[key]["name"]=name
                    folder=self.account(key).data_dir
                    if registry.read(folder,"device.json"):
                        registry.setup(folder,name)
            elif action in ("archive","restore","pause","resume"):
                if key not in names:
                    raise ValueError("账号不存在")
                folder=self.account(key).data_dir
                if action=="archive":
                    try:
                        with credentials_lock(folder,exclusive=True,blocking=False):
                            update_config(folder,{"worker_enabled":False})
                            names[key]["archived"]=True
                    except BlockingIOError:
                        raise HTTPError(409,"正在处理任务，请先暂停，稍后再归档。") from None
                elif action=="restore":
                    names[key]["archived"]=False
                elif not names[key]["archived"]:
                    update_config(folder,{"worker_enabled":action=="resume"})
                    (folder/"wake.request").touch()
            elif action:
                raise ValueError("未知操作")
            if action:
                atomic_json(self.data_dir/"accounts.json",names)
                with self.auth() as db:self.audit(db,action+":"+key)
            rows=[]
            for k,v in names.items():
                a=self.account(k)
                try:
                    rows.append(dict(v,id=k,status=a.status(),dev=edition.developer(a.data_dir),
                                     device=registry.info(a.data_dir)["device"]))
                except Exception:
                    rows.append(dict(v,id=k,error=True))
            return dict(rows=rows,id=key),[]

    def download(self,path):
        if path.startswith("/api/files/updates/"):
            return hub_update.download(self.data_dir,path[len("/api/files/updates/"):])
        prefix="/api/files/archives/"
        if path.startswith(prefix):
            name=self.archives.valid(path[len(prefix):])
            file=self.archives.root/name
            if file.is_symlink() or not file.is_file():raise HTTPError(404,"备份不存在")
            return file,[("Content-Disposition",'attachment; filename="'+name+'"')]
        raise HTTPError(404,"文件不存在")

    def __call__(self,env,start_response):
        path=env["PATH_INFO"]
        if path=="/healthz" and env.get("REQUEST_METHOD")=="GET" and env.get("HTTP_HOST")==self.host:
            start_response("200 OK",[("Content-Type","text/plain"),("Cache-Control","no-store")])
            return [hub_boot.HEALTH]
        m=re.fullmatch("/u/([a-f0-9]{32})(/.*)",path)
        if m and m[1] in self.names() and not self.names()[m[1]]["archived"]:
            if m[2].startswith(("/api/student/","/student","/me/")):
                start_response("404 Not Found",[])
                return [b""]
            env=dict(env,PATH_INFO=m[2])
            if m[2].startswith("/api/auth/"):
                return super().__call__(env,start_response)
            return self.account(m[1])(env,start_response)
        if path in ("/","/admin","/app.js","/app.css","/student","/workspace.js","/workspace.css","/api/status","/api/upgrade","/api/accounts","/api/archives","/api/archive-upload") or path.startswith(("/student/","/api/auth/","/api/files/archives/","/api/files/updates/","/api/student/","/me/")):
            return super().__call__(env,start_response)
        start_response("404 Not Found",[("Content-Type","application/json")])
        return [b'{"error":"Account unavailable"}']

    def supervise(self,stop):
        while not stop.is_set():
            with self.lock:
                try:
                    accounts=self.names()
                except (OSError,ValueError) as exc:
                    logging.error("account list unavailable: %s",type(exc).__name__)
                    accounts={}
                for key,v in accounts.items():
                    try:
                        self.supervise_account(key,v)
                    except Exception as exc:
                        logging.error("worker launch failed: %s",type(exc).__name__)
            stop.wait(5)

    def supervise_account(self,key,v):
        folder=self.data_dir/"users"/key
        child=self.running.get(key)
        if child and child.poll() is None:
            if v["archived"] and not child.stdin.closed:
                child.stdin.close()
            return
        if v["archived"] or not has_credentials(folder):
            return
        cmd=[sys.executable]+([] if getattr(sys,"frozen",False) else [__file__])
        self.running[key]=subprocess.Popen(cmd+["--worker"],stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=0x08000000,
            env=dict(os.environ,ZY_DATA_DIR=str(folder)))


def main():
    os.environ.pop("DEEPSEEK_API_KEY",None)
    if "--cloud-archive" in sys.argv:
        from vps.account_archive import dispatch
        return dispatch(sys.argv)
    if "--check" in sys.argv:
        import windows_ai
        return windows_ai.main()
    if "--worker" in sys.argv:
        stop=threading.Event()
        def watch_parent():
            os.read(0,1)
            stop.set()
        threading.Thread(target=watch_parent,daemon=True).start()
        return ai_worker.main([],stop,classroom=True)
    if "--install-boot" in sys.argv:
        legacy=Path(sys.argv[sys.argv.index("--install-boot")+1])
        return hub_boot.install(legacy)
    boot="--boot-service" in sys.argv
    installed=hub_boot.machine_dir()/"data"
    if "--open" in sys.argv:
        if hub_boot.ensure_started(timeout=15):
            webbrowser.open(ORIGIN)
        else:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,
                "一体机服务未就绪。请检查计划任务 ZhongYuHub 和端口 18766 是否被占用。"
                "如任务缺失，请以管理员身份覆盖安装一体机版。","中育学习助手",0x30)
        return
    data=installed if boot else Path(os.environ.get("ZY_HUB_DIR") or (installed if installed.exists() else Path.home()/".zhongyu-hub"))
    data.mkdir(parents=True,exist_ok=True)
    if boot:
        from logging.handlers import RotatingFileHandler
        logging.basicConfig(handlers=[RotatingFileHandler(data/"hub.log",maxBytes=131072,backupCount=1)],
                            format="%(asctime)s %(levelname)s %(message)s",level=logging.WARNING)
    admin.COOKIE="zy_hub"
    app=Hub(data)
    if "--open-setup" in sys.argv:
        with app.auth() as db: configured=bool(app.setting(db,"password"))
        link=ORIGIN+"/admin" if configured else app.setup_link()
        webbrowser.open(link)
        return
    if "--reset-access" in sys.argv:
        print(app.setup_link(reset=True))
        return
    import ctypes
    with instance_lock(data):
        server=create_server(app,host="127.0.0.1",port=18766,max_request_body_size=65536)
        if not boot:print(ORIGIN,flush=True)
        stop=threading.Event()
        manager=threading.Thread(target=app.supervise,args=(stop,),daemon=True)
        manager.start()
        if not boot and "--background" not in sys.argv:webbrowser.open(ORIGIN)
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        try:
            server.run()
        finally:
            stop.set()
            manager.join()
            for child in app.running.values():child.stdin.close()
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            server.close()


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        if "--boot-service" not in sys.argv:
            raise
        logging.error("hub startup failed: %s code=%s",type(exc).__name__,getattr(exc,"winerror",None))
        raise SystemExit(1)
