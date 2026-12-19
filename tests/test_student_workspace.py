import io
import json
import re
import time
from urllib.parse import urlencode
from unittest.mock import patch
from test_student_device import AdminApp,cloud,device,saved,Store,contextlib
from vps.settings import atomic_json


class Browser:
    def __init__(self,app):
        self.app,self.cookies=app,{}

    def req(self,path,data=None):
        path,_,query=path.partition("?")
        raw=urlencode(data or {}).encode()
        env=dict(HTTP_HOST=self.app.host,PATH_INFO=path,QUERY_STRING=query,REQUEST_METHOD="POST" if data is not None else "GET",
                 CONTENT_TYPE="application/x-www-form-urlencoded",CONTENT_LENGTH=str(len(raw)),
                 HTTP_COOKIE="; ".join(k+"="+v for k,v in self.cookies.items()))
        env["wsgi.input"]=io.BytesIO(raw)
        meta=[]
        body=b"".join(self.app(env,lambda status,headers:meta.extend([int(status[:3]),headers]))).decode()
        for k,v in meta[1]:
            if k=="Set-Cookie":
                name,_,value=v.split(";")[0].partition("=")
                self.cookies[name]=value
        return meta[0],body

    def login(self,name,**kwargs):
        _,body=self.req("/")
        if 'name="username"' not in body:
            self.req("/me/logout",dict(csrf=csrf(body)))
            _,body=self.req("/")
        return self.req("/",dict(csrf=csrf(body),school=cloud.SXZ,username=name,password="fixture-password-"+name,**kwargs))[0]


def csrf(body):
    return re.search('name="csrf" value="([^"]+)"',body)[1]


import unittest
class StudentWorkspace(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.app=AdminApp(self.root,"https://device.example",personal_vps=False)
        self.a,self.b=Browser(self.app),Browser(self.app)
        def login(school,name,password,*args):
            if password!="fixture-password-"+name:
                raise ValueError("学校未确认身份")
            return dict(profile=self.profile(name),token="token-"+name)
        stub=patch.object(cloud,"login",side_effect=login)
        stub.start()
        self.addCleanup(stub.stop)

    def profile(self,name):
        return saved(name)

    def test_hub_restart_with_poll_in_progress(self):
        from windows_hub import Hub
        from vps.settings import credentials_lock,student_link
        profile=saved("A")
        self.profile=lambda name:profile
        first=Hub(self.root)
        self.assertEqual(Browser(first).login("A"),303)
        key=next(iter(first.names()))
        folder=self.root/"users"/key
        old=student_link(folder)
        atomic_json(folder/"student-link.json",dict(old,needs_login=True,token="expired"))
        restarted=Hub(self.root)
        b=Browser(restarted)
        with credentials_lock(folder):
            self.assertEqual(b.login("A"),303)
            self.assertIn("A-model",b.req("/")[1])
            self.assertEqual(student_link(folder),old)
            self.assertEqual(list(restarted.names()),[key])
            self.profile=lambda name:saved(name,revision=2)
            self.assertEqual(b.login("A"),409)
            self.assertEqual(student_link(folder),old)
        self.assertEqual(b.login("A"),303)
        self.assertEqual(student_link(folder)["revision"],2)

    def test_hub_boot_health_and_recovery(self):
        import hub_boot
        import xml.etree.ElementTree as ET
        from windows_hub import Hub
        xml=ET.fromstring(hub_boot.task_xml("C:\\ZhongYuHub.exe"))
        def value(path):
            return xml.findtext(path,namespaces={"":hub_boot.NS})
        self.assertEqual(value("Triggers/BootTrigger/Repetition/Interval"),"PT5M")
        self.assertEqual(value("Triggers/LogonTrigger/Enabled"),"true")
        self.assertEqual(value("Settings/MultipleInstancesPolicy"),"IgnoreNew")
        self.assertEqual(value("Principals/Principal/UserId"),"S-1-5-19")
        self.assertEqual(Browser(Hub(self.root)).req("/healthz"),(200,hub_boot.HEALTH.decode()))
        with patch.object(hub_boot.subprocess,"run") as run,patch.object(hub_boot,"ready",side_effect=[True,False,True,False]):
            self.assertTrue(hub_boot.ensure_started())
            run.assert_not_called()
            self.assertTrue(hub_boot.ensure_started())
            run.assert_called_once()
            self.assertFalse(hub_boot.ensure_started(timeout=0))

    def test_one_public_login(self):
        for path in ("/student","/student/","/api/student/connect","/admin","/api/auth/login"):
            self.assertEqual(self.a.req(path)[0],410)
        self.assertEqual(self.a.req("/me/sessions")[0],303)
        self.assertEqual(self.a.req("/me/api/files")[0],401)
        self.assertIn('action="/"',self.a.req("/")[1])
        self.assertNotIn("zyid.spacy.top",self.a.req("/")[1])

    def test_concurrent_browsers_can_only_manage_their_own_records(self):
        cookies=[]
        for browser,name in [(self.a,"A"),(self.b,"B")]:
            self.assertEqual(browser.login(name),303)
            folder=self.root/"student-users"/device.account_key(cloud.SXZ,name)
            with contextlib.closing(Store(folder/"worker.sqlite3")) as store, store.db:
                store.db.execute("INSERT OR REPLACE INTO sessions(id,title,created) VALUES(123,?,?)",("private-"+name,time.time()))
            cookies.append(dict(browser.cookies))
        self.assertIn("private-A",self.a.req("/me/sessions")[1])
        self.assertNotIn("private-B",self.a.req("/me/sessions")[1])
        self.assertEqual(self.a.req("/me/console")[0],200)
        status,records=self.a.req("/me/api/sessions")
        self.assertEqual(status,200)
        self.assertIn("private-A",records)
        self.assertNotIn("private-B",records)
        self.assertEqual(self.b.req("/me/api/auth/password",{})[0],403)
        old=csrf(self.a.req("/me/session?id=123")[1])
        rename=dict(csrf=old,id=123,title="A-only",action="rename")
        self.assertEqual(self.b.req("/me/session",rename)[0],403)
        self.assertEqual(self.a.req("/me/session",rename)[0],303)
        self.assertIn("private-B",self.b.req("/me/sessions")[1])
        self.assertEqual(self.a.req("/api/auth/me")[0],401)
        self.assertEqual(self.a.login("B"),303)
        self.assertEqual(self.a.req("/me/session",rename)[0],403)
        self.a.cookies=cookies[0]
        self.assertNotIn("A-only",self.a.req("/me/sessions")[1])
        with self.app.auth() as db:
            self.assertNotIn("fixture-password",str(list(db.iterdump())))

    def test_legacy_login_without_cloud_key_and_owner_migration(self):
        def empty(name):
            return dict(salt="11"*16,verified=True,school=cloud.SXZ,username=name,active="",keys=[],revision=0)
        self.profile=empty
        old_school="http://SXZ.api.zykj.org:80/"
        atomic_json(self.root/"zy_credentials.json",dict(apiBase=old_school,userName="A",password="old-fixture"))
        (self.root/"deepseek_key.txt").write_text("local-owned-key-for-testing","utf8")
        with contextlib.closing(Store(self.root/"worker.sqlite3")) as store,store.db:
            store.bind_account(dict(apiBase=old_school,userName="A"))
            store.db.execute("INSERT OR REPLACE INTO sessions(id,title,created) VALUES(125,'legacy-A',1)")
        with patch.object(cloud,"save_model",return_value=saved("A")) as save:
            self.assertEqual(self.b.login("B",import_legacy="1"),303)
            self.assertNotIn("legacy-A",self.b.req("/me/sessions")[1])
            self.assertEqual(self.a.login("A"),303)
            self.assertIn("legacy-A",self.a.req("/me/sessions")[1])
            save.assert_not_called()
            self.assertEqual(self.a.login("A",import_legacy="1"),303)
            self.assertEqual(save.call_args.args[-1]["key"],"local-owned-key-for-testing")
            self.assertNotIn("local-owned-key",self.a.req("/")[1])
