import tempfile
import unittest
import zipfile
import base64
import hashlib
import json
import threading
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from test_vps import Base, FakeRenderer
from vps import transfer, notebook_archive
from vps.account_archive import Archives
from vps.rebuild import rebuild
from vps.settings import load_config, update_config
from vps.state import Store
from vps.worker import Worker


class Transfers(unittest.TestCase):
    def test_batch_import_idempotent_and_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            a=Store(root/"source.sqlite3")
            b=Store(root/"target.sqlite3")
            try:
                s=a.active_session()["id"]
                with a.db:
                    a.db.execute("INSERT INTO exchanges(session_id,question,answer,created,day,outcome) VALUES (?,?,?,?,?,?)",
                                 (s,"为什么海洋呈蓝色","海水的光谱吸收",1,"2026-12-05","success"))
                    second=a.db.execute("INSERT INTO sessions(title,created) VALUES ('空会话',2)").lastrowid
                out=root/"exports"/transfer.export_bundle(a,[s,second],root)
                self.assertEqual(transfer.restore(b,out),dict(imported=2,turns=1,skipped=0))
                self.assertEqual(transfer.restore(b,out)["skipped"],2)
                self.assertEqual(b.db.execute("SELECT count(*) FROM jobs").fetchone()[0],0)
                self.assertEqual(b.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],0)
                self.assertEqual(transfer.restore(a,out)["skipped"],2)
                old=a.export_session(s,root)/"conversation.json"
                self.assertEqual(transfer.restore(b,old)["skipped"],1)
                broken=root/"broken.zip"
                with zipfile.ZipFile(out) as src,zipfile.ZipFile(broken,"w") as dest:
                    for f in src.namelist():
                        if f.endswith("/1.json"):dest.writestr(f,src.read(f).replace('海洋'.encode(),'天空'.encode()))
                        elif f.endswith("/2.json"):dest.writestr(f,b"{}")
                        else:dest.writestr(f,src.read(f))
                with self.assertRaises(ValueError):transfer.restore(b,broken)
                self.assertEqual(b.db.execute("SELECT count(*) FROM sessions").fetchone()[0],3)
            finally:a.close();b.close()


class TabletRebuild(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.data = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stage = self.data / "stage"
        self.stage.mkdir()
        self.store = Store(self.data / "worker.sqlite3")
        self.stack.callback(self.store.close)
        self.sid = self.store.active_session()["id"]
        update_config(self.data, {"control_dir": "old-root", "control_subdir":"学习助手", "worker_enabled":False})
        self.records = {}
        self.resources = {}
        self.blobs = {}
        self.cli = self
        self.owner = "a" * 64
        self.add_node("old-root", "0", "学习助手", "0")
        self.add_node("old-folder", "old-root", "光学", "0")
        self.add_node("old-note", "old-folder", "折射", "12")
        self.original = dict(self.records)
        self.store.set_meta("session:old-folder", self.sid)
        with self.store.db as db:
            db.execute("UPDATE sessions SET title='光学' WHERE id=?", (self.sid,))
            db.execute("INSERT INTO exchanges(session_id,question,answer,created,day,outcome) VALUES (?,?,?,?,?,?)",
                       (self.sid,"折射","折射率的定义",2,"2026-12-05","success"))
        name = transfer.export_bundle(self.store,[self.sid],self.data)
        self.pack = (self.data/"exports"/name).replace(self.stage/name)
        self.stack.enter_context(patch("zy_upload._write_index", side_effect=self.write))
        self.stack.enter_context(patch("zy_upload.get_user_id",return_value="tester"))
        self.stack.enter_context(patch("vps.rebuild.Renderer",FakeRenderer))

    def add_node(self, fid, parent, name, kind):
        self.records[fid]=dict(fileId=fid,parentId=parent,fileName=name,type=kind,fileUrl="",version="1",shared=False)

    def write(self, cli, payload):
        self.assertNotIn(payload["fileId"],self.records, "an existing cloud entry was written")
        self.records[payload["fileId"]]=dict(payload,version="1",shared=False)

    def get_all_notes(self):
        return list(self.records.values())

    def children(self, parent):
        return [n for n in self.records.values() if n["parentId"]==parent]

    def get_resources(self,fid):
        return self.resources[fid]

    def resolve(self, cfg):
        return cfg["control_dir"]

    def run_import(self):
        rebuild(self.data,self.stage,self.store,self,self.owner)
        for fid, original in self.original.items():
            self.assertEqual(self.records[fid],original)
        return load_config(self.data)["control_dir"]

    def test_import_one_session_as_one_book_with_followup(self):
        def upload(cli, image, name, **options):
            fid=options["file_id"]
            self.add_node_checked(fid, options["parent_id"],name)
            self.resources[fid]=[dict(fileId=fid,id=str(i),pageName="p"+str(i),pageIndex=i,
                                   resourceType=2,ossImageUrl=f"https://example.invalid/{i}.png")
                                 for i in range(len(options["editable_pages"]))]
        with patch("zy_upload.upload_note_page",side_effect=upload) as publish:
            root=self.run_import()
            note,=self.children(root)
            fid=note["fileId"]
            self.assertEqual(note["fileName"],"光学")
            self.assertEqual(len(self.resources[fid]),2)
            self.assertEqual(self.store.meta("session:note:"+fid),str(self.sid))
            self.assertEqual(self.run_import(),root)
            publish.assert_called_once()
            update_config(self.data, {"worker_enabled":True})
            creds={"apiBase":"https://example.invalid","userName":"test","password":"example"}
            (self.data/"zy_credentials.json").write_text(json.dumps(creds))
            worker=Worker(self.data,self.store,threading.Event(),lambda c:self,renderer_factory=FakeRenderer)
            with patch("vps.worker.load_key",return_value="unused"),patch.object(worker,"prepare") as prepare:
                self.assertTrue(worker.cycle())
                prepare.assert_not_called()
                self.resources[fid].append(dict(self.resources[fid][0],id="2",pageIndex=2,pageName="p2"))
                self.assertTrue(worker.cycle())
                prepare.assert_called_once()
                self.assertEqual(prepare.call_args.args[0]["note_id"],fid)

    def test_session_file_new_ids_same_names_retry_and_rebuild_after_deletion(self):
        update_config(self.data, {"notebook_mode":False})
        def upload(cli, image, name, **options):
            self.assertTrue(image.is_file())
            self.add_node_checked(options["file_id"],options["parent_id"],name)
        with patch("zy_upload.upload_note_page",side_effect=upload) as publish:
            root=self.run_import()
            self.assertNotEqual(root,"old-root")
            self.assertFalse(load_config(self.data)["worker_enabled"])
            self.assertEqual(self.records[root]["fileName"],"学习助手")
            folder,=self.children(root)
            self.assertEqual(folder["fileName"],"光学")
            self.assertEqual(self.store.meta("session:"+folder["fileId"]),str(self.sid))
            self.assertEqual([r["fileName"] for r in self.children(folder["fileId"])],["折射","AI回复-折射"])
            self.assertEqual(self.run_import(),root)
            self.assertEqual(publish.call_count,2)
            update_config(self.data, {"worker_enabled":True})
            creds={"apiBase":"https://example.invalid","userName":"test","password":"example"}
            (self.data/"zy_credentials.json").write_text(json.dumps(creds))
            worker=Worker(self.data,self.store,threading.Event(),lambda c:self,renderer_factory=FakeRenderer)
            with patch("vps.worker.load_key",return_value="unused"):
                self.assertTrue(worker.cycle())
            self.assertEqual(self.store.db.execute("SELECT count(*) FROM jobs").fetchone()[0],0)
            self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],0)
            self.add_node("tablet-followup",folder["fileId"],"继续提问","12")
            with patch("vps.worker.load_key",return_value="unused"),patch.object(worker,"prepare") as prepare:
                self.assertTrue(worker.cycle())
                self.assertEqual(prepare.call_args[0][0]["note_id"],"tablet-followup")
            previous=set(self.records)-set(self.original)
            for fid in previous: del self.records[fid]
            self.assertNotEqual(self.run_import(),root)
            self.assertTrue(previous.isdisjoint(self.records))
            self.assertEqual(publish.call_count,4)

    def add_node_checked(self,fid,parent,name):
        self.write(self,dict(fileId=fid,parentId=parent,fileName=name,type="12",fileUrl=""))

    def test_native_editable_resources_copy_and_retry(self):
        blob=b"original editable resource"
        md5=hashlib.md5(blob).hexdigest()
        sha=hashlib.sha256(blob).hexdigest()
        rows=[dict(remote="123/screenshot.png",local="screenshot.png",page="123",index=0,type=2,md5=md5,sha=sha)]
        nodes=[dict(n) for n in self.records.values()]
        nodes[-1]["resources"]=rows
        manifest=dict(format="zhongyu-native-v1",owner=self.owner,pack="b"*32,nodes=nodes)
        with zipfile.ZipFile(self.stage/"cloud.zip","w") as z:
            z.writestr("native.json",json.dumps(manifest));z.writestr("blobs/"+sha,blob)
        def put(sts,name,content,**kwargs):
            self.blobs["http://bucket.aliyuncs.com/"+name]=content
        def save(cli,entries):
            fid=entries[0]["fileId"]
            self.assertNotIn(fid,self.original)
            self.resources[fid]=entries
        with patch("zy_upload.generate_sts_token",return_value=({"endpoint":"https://bucket.aliyuncs.com","bucket":"bucket"},None)), \
             patch("zy_upload.oss_put",side_effect=put) as writes,patch("zy_upload.save_resource_list",side_effect=save), \
             patch.object(notebook_archive,"read_blob",side_effect=lambda url,md5:self.blobs[url]):
            root=self.run_import()
            folder,=self.children(root)
            note,=self.children(folder["fileId"])
            self.assertEqual(note["fileName"],"折射")
            self.assertEqual(self.resources[note["fileId"]][0]["md5"].lower(),md5)
            self.assertEqual(self.run_import(),root)
            self.assertEqual(writes.call_count,1)

    def test_legacy_folder_only_and_backup_of_a_previous_restoration(self):
        def package(nodes,scope=None):
            manifest=dict(format="zhongyu-native-v1",owner=self.owner,pack="b"*32,nodes=nodes)
            if scope:manifest["scope"]=scope
            with zipfile.ZipFile(self.stage/"cloud.zip","w") as z:
                z.writestr("native.json",json.dumps(manifest))
        package([self.records["old-folder"]])
        root=self.run_import()
        folder,=self.children(root)
        self.assertEqual((self.records[root]["fileName"],folder["fileName"]),("学习助手","光学"))
        self.assertEqual(self.run_import(),root)
        package([self.records[root],folder],"assistant")
        before=set(self.records)
        second=self.run_import()
        other,=self.children(second)
        self.assertNotIn(second,before)
        self.assertNotIn(other["fileId"],before)

    def test_personal_upload_wraps_session_and_legacy_json(self):
        archives=Archives(self.data,lambda:{self.owner:self.data},personal=True)
        session={"token":"local-only"}
        for source in [self.pack,self.store.export_session(self.sid,self.data)/"conversation.json"]:
            key=archives.upload({"action":"begin"},session)["key"]
            archives.upload(dict(action="chunk",offset=0,key=key,data=base64.b64encode(source.read_bytes()).decode()),session)
            name=archives.upload(dict(action="finish",key=key,purpose="rebuild"),session)["name"]
            with zipfile.ZipFile(archives.root/name) as z:
                m=json.loads(z.read("accounts.json"))
                self.assertEqual(m["accounts"],[self.owner])
                entry,=m["files"]
                self.assertEqual(z.read(entry),source.read_bytes())
