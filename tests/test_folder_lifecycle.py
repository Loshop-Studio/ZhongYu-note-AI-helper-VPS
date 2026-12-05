import contextlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from vps import folder_lifecycle as lifecycle
from vps.settings import atomic_json, update_config
from vps.state import Store


class Folder:
    def __init__(self):
        self.cli=self
        self.rows={}
        for fid,name,parent in [("mother","助手","0"),("conversation","力学","mother"),("outside","新建文件夹","0")]:
            self.rows[fid]=dict(fileId=fid,fileName=name,parentId=parent,type="0",fileUrl="",shared=False)
        self.deleted=[]

    def children(self,parent):
        return [r.copy() for r in self.rows.values() if r["parentId"]==parent]

    def get_all_notes(self):
        return list(self.rows.values())

    def enc(self,data):
        return data

    def post(self,cli,route,body):
        assert route=="/CloudNotes/api/Notes/Delete"
        fid,=json.loads(body)
        self.deleted.append(fid)
        del self.rows[fid]
        return 200,'{"code":0}'

    def write(self,cli,row):
        self.rows[row["fileId"]]=dict(row,shared=False)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        clean=self.addCleanup
        temp=tempfile.TemporaryDirectory()
        clean(temp.cleanup)
        self.data=Path(temp.name)
        update_config(self.data,dict(control_dir="mother",work_dir="0",control_subdir="助手"))
        atomic_json(self.data/"zy_credentials.json",dict(apiBase="https://school.invalid",userName="sample",password="sample"))
        with contextlib.closing(Store(self.data/"worker.sqlite3")) as store:
            store.set_meta("session:conversation",store.active_session()["id"])
        self.cloud=Folder()
        for target,value in [("Channel",lambda creds:self.cloud),("zy_upload._post_raw",self.cloud.post),
                             ("zy_upload._write_index",self.cloud.write),("zy_upload.get_user_id",lambda cli:"fixture")]:
            handler=patch("vps.folder_lifecycle."+target,value)
            handler.start()
            clean(handler.stop)

    def test_roundtrip_rebinds_session_without_touching_same_named_sibling(self):
        messages=[]
        lifecycle.transition(self.data,"depart",messages.append)
        self.assertTrue(any("回读校验" in m for m in messages))
        self.assertTrue(any("第 2/2 项" in m for m in messages))
        self.assertEqual(self.cloud.deleted,["conversation","mother"])
        self.assertEqual(set(self.cloud.rows),{"outside"})
        self.assertTrue((self.data/"folder-away.json").exists())
        lifecycle.transition(self.data,"return")
        new_root=next(n for n in self.cloud.rows.values() if n["fileName"]=="助手")["fileId"]
        new_sub=next(n for n in self.cloud.rows.values() if n["fileName"]=="力学")
        self.assertEqual(new_sub["parentId"],new_root)
        with contextlib.closing(Store(self.data/"worker.sqlite3")) as store:
            self.assertEqual(store.meta("session:"+new_sub["fileId"]),str(store.active_session()["id"]))
        self.assertFalse((self.data/"folder-away.json").exists())

    def test_archive_failure_prevents_rename_and_removal(self):
        with patch("vps.folder_lifecycle.write_backup",side_effect=OSError("disk full")),self.assertRaises(OSError):
            lifecycle.transition(self.data,"depart")
        self.assertEqual(self.cloud.deleted,[])
        self.assertEqual(self.cloud.rows["mother"]["fileName"],"助手")

    def test_interrupted_removal_and_retry_after_name_conflict(self):
        original=self.cloud.post
        def fail(cli,route,body):
            if self.cloud.deleted:raise OSError("offline")
            return original(cli,route,body)
        with patch("vps.folder_lifecycle.zy_upload._post_raw",fail),self.assertRaises(OSError):
            lifecycle.transition(self.data,"depart")
        self.assertEqual(self.cloud.rows["mother"]["fileName"],"新建文件夹")
        self.cloud.rows["outside"]["fileName"]="助手"
        with self.assertRaisesRegex(ValueError,"同名"):
            lifecycle.transition(self.data,"return")
        self.assertTrue((self.data/"folder-away.json").exists())
        self.cloud.rows["outside"]["fileName"]="其他"
        lifecycle.transition(self.data,"return")
        self.assertEqual(self.cloud.rows["mother"]["fileName"],"助手")
        self.assertTrue(any(n["fileName"]=="力学" and n["parentId"]=="mother" for n in self.cloud.rows.values()))
