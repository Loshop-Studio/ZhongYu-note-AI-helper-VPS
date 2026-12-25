"""Import a backup into fresh tablet objects and reconnect its local conversations."""
import datetime
import hashlib
import json
from pathlib import Path
import tempfile
import time
import uuid
import zipfile

import zy_upload
from . import notebook_archive as native, transfer
from .render import Renderer
from .settings import config_revision, load_config, update_config


class Destination:
    def __init__(self, store, channel, source_ids):
        self.store = store
        self.channel = channel
        self.source_ids = source_ids
        self.records = {str(n["fileId"]): n for n in channel.cli.get_all_notes()}

    def allocate(self, parent, key, name, kind):
        # Only locally allocated IDs can be resumed. An uploaded archive supplies no destination IDs.
        token = hashlib.sha256(json.dumps([parent, key], ensure_ascii=False).encode()).hexdigest()
        slot = "rebuild-id:" + token
        previous = self.store.meta(slot)
        row = self.records.get(previous)
        if row and previous not in self.source_ids and native.live(row) and not self.store.meta("disabled:" + ("note:" if kind=="12" else "") + previous):
            if (row.get("shared") or str(row.get("parentId")) != parent or
                    str(row.get("type")) != kind or row.get("fileName") != name):
                raise ValueError("上次导入的项目已被移动或改名，请在平板核对：" + name)
            return previous, True
        fid = uuid.uuid4().hex
        while fid in self.records or fid in self.source_ids or fid == previous:
            fid = uuid.uuid4().hex
        self.store.set_meta(slot, fid)
        return fid, False

    def folder(self, parent, key, name, conversation=False):
        fid, exists = self.allocate(parent, key, name, "0")
        if not exists:
            if conversation:
                self.store.set_meta("rebuild-unbound:" + fid, "1")
            payload = dict(fileId=fid, parentId=parent, fileName=name, type="0", fileUrl="")
            zy_upload._write_index(self.channel.cli, payload)
            self.records[fid] = zy_upload._check_index(self.channel.children(parent), payload)
        return fid

    def bind(self, folder, sid, name):
        existing = self.store.meta("session:" + folder)
        if existing:
            if sid and int(existing) != sid:
                raise ValueError("恢复文件夹已经绑定了另一个会话：" + name)
            self.store.set_meta("rebuild-unbound:" + folder, "")
            return
        with self.store.db as db:
            if not sid:
                sid = db.execute("INSERT INTO sessions(title,created) VALUES (?,?)",
                                 (name, time.time())).lastrowid
            db.execute("INSERT INTO meta VALUES (?,?)", ("session:" + folder, str(sid)))
            db.execute("DELETE FROM meta WHERE key=?", ("rebuild-unbound:" + folder,))

    def note(self, parent, key, name, create, verify=None):
        fid, exists = self.allocate(parent, key, name, "12")
        if exists and self.store.meta("rebuild-verified:" + fid):
            return fid
        # Even a crash between publishing and completing the import must not turn history into a question.
        self.store.set_meta("restored-note:" + fid, "1")
        if exists:
            if str(self.records[fid].get("version")) == "0":
                raise ValueError("上次上传的笔记尚未发布完整，请在平板处理此项后重试：" + name)
            if verify:
                verify(fid)
        else:
            create(fid)
            self.records[fid] = next((n for n in self.channel.children(parent) if n["fileId"] == fid), None)
            if not self.records[fid] or not native.live(self.records[fid]):
                raise ValueError("新笔记尚未出现在目标会话中，请稍后重试：" + name)
        self.store.set_meta("rebuild-verified:" + fid, "1")
        return fid


def restore_native(dest, bundle, manifest, root, resolved, subtree):
    user = zy_upload.get_user_id(dest.channel.cli)
    if not user:
        raise ValueError("无法确认当前登录账号")
    date = datetime.datetime.now().strftime("%Y%m%d")
    nodes = manifest["nodes"]
    parents = {nodes[0]["parentId"] if subtree else nodes[0]["fileId"]: root}
    by_folder = {folder: sid for doc, sid in resolved for folder in doc.get("folders", [])
                 if isinstance(folder, str)}
    by_original_session = {str(doc["session"].get("id")): sid for doc, sid in resolved}
    by_name = {}
    for doc, sid in resolved:
        by_name.setdefault(doc["session"]["title"], set()).add(sid)
    for node in (nodes if subtree else nodes[1:]):
        old, name = node["fileId"], node["fileName"]
        parent = parents[node["parentId"]]
        key = ["native", old]
        if str(node["type"]) == "0":
            folder = dest.folder(parent, key, name, conversation=(parent == root))
            parents[old] = folder
            if parent == root:
                prior = dest.store.meta("session:" + old)
                sid = by_folder.get(old) or by_original_session.get(prior, prior)
                if sid is None and len(by_name.get(name, ())) == 1:
                    sid = next(iter(by_name[name]))
                dest.bind(folder, int(sid) if sid else None, name)
        else:
            fresh = dest.note(parent, key, name, lambda fid: native.restore_note(
                dest.channel, bundle, node, fid, parent, user, date),
                lambda fid: native.verify_resources(dest.channel.cli, fid, node["resources"]))
            if parent == root:
                prior = dest.store.meta("session:note:" + old)
                sid = by_folder.get("note:" + old) or by_original_session.get(prior, prior)
                if sid:
                    dest.bind("note:" + fresh, int(sid), name)


def restore_book(dest, root, sid, doc, renderer, stage):
    """Rebuild a transcript as a single new book, never edit the old note."""
    title = doc["session"]["title"]
    def upload(fid):
        with tempfile.TemporaryDirectory(dir=stage) as tmp:
            paths = []
            rows = dest.store.db.execute("SELECT * FROM exchanges WHERE session_id=? ORDER BY id", (sid,))
            for item, row in zip(doc["exchanges"], rows):
                question = item["question"]
                transcript = item["metadata"].get("page_question")
                if isinstance(transcript, str) and transcript and transcript != question:
                    question += "\n\n" + transcript
                for text, image in ((question, None), (item["answer"], transfer.cached(dest.store.db, row))):
                    if not text:
                        continue
                    renderer.cached_image = image
                    pages = renderer.paginate(text)
                    for number, lines in enumerate(pages, 1):
                        path = Path(tmp) / ("%d.png" % len(paths))
                        renderer.render(lines, path, number, len(pages))
                        paths.append(path)
            if not paths:
                renderer.cached_image = None
                paths.append(Path(tmp) / "title.png")
                renderer.render(renderer.paginate(title)[0], paths[0], 1, 1)
            zy_upload.upload_note_page(dest.channel.cli, paths[0], title, parent_id=root, file_id=fid,
                                       editable_pages=paths, keep_source=True, progress=lambda *_: None)
    fid = dest.note(root, ["notebook", sid], title, upload)
    dest.bind("note:" + fid, sid, title)


def restore_transcripts(dest, resolved, root, config, stage):
    renderer = Renderer(dict(config, reply_images=False))
    for doc, sid in resolved:
        if config["notebook_mode"]:
            restore_book(dest, root, sid, doc, renderer, stage)
            continue
        title = doc["session"]["title"]
        folder = dest.folder(root, ["session", sid], title, conversation=True)
        dest.bind(folder, sid, title)
        rows = dest.store.db.execute("SELECT * FROM exchanges WHERE session_id=? ORDER BY id", (sid,))
        for index, (item, row) in enumerate(zip(doc["exchanges"], rows)):
            question = item["question"]
            topic = " ".join(question.split())[:60] or "提问"
            transcript = item["metadata"].get("page_question")
            body = question + ("\n\n" + transcript if isinstance(transcript, str) and transcript != question else "")
            image = transfer.cached(dest.store.db, row)
            for role, name, text in (("question", topic, body), ("answer", "AI回复-" + topic, item["answer"])):
                if not text and role == "answer":
                    continue
                def upload(fid):
                    renderer.cached_image = image if role == "answer" else None
                    pages = renderer.paginate(text or topic)
                    with tempfile.TemporaryDirectory(dir=stage) as tmp:
                        paths = []
                        for number, lines in enumerate(pages, 1):
                            path = Path(tmp) / ("%d.png" % number)
                            renderer.render(lines, path, number, len(pages))
                            paths.append(path)
                        zy_upload.upload_note_page(dest.channel.cli, paths[0], name, parent_id=folder,
                                                  file_id=fid, editable_pages=paths, keep_source=True,
                                                  progress=lambda *_: None)
                dest.note(folder, ["exchange", index, role], name, upload)


def rebuild(data, stage, store, channel, owner):
    config = load_config(data)
    cloud = stage / "cloud.zip"
    packages = sorted(stage.glob("sessions-*.zip"))
    if (stage / "conversation.json").is_file():
        packages.append(stage / "conversation.json")
    if not cloud.is_file() and not packages:
        raise ValueError("备份中没有可恢复的会话或笔记")
    resolved = []
    for source in packages:
        transfer.restore(store, source, resolved)
    manifest = None
    if cloud.is_file():
        with zipfile.ZipFile(cloud) as bundle:
            manifest = native.validate(bundle, owner)
    parent = config["work_dir"]
    source_ids = {fid for doc, _ in resolved for fid in doc.get("folders", [])}
    source_ids.update(doc.get("source_root", "") for doc, _ in resolved)
    subtree = False
    if manifest:
        first = manifest["nodes"][0]
        subtree = (manifest.get("scope") != "assistant" and str(first["parentId"]) != parent
                   and (first["parentId"] == config["control_dir"] or store.meta("session:" + first["fileId"])
                        or len(resolved) == 1 and resolved[0][0]["session"]["title"] == first["fileName"]))
        name = config["control_subdir"] if subtree else first["fileName"]
        source_root = first["parentId"] if subtree else first["fileId"]
        source_ids.add(source_root)
        source_ids.update(n["fileId"] for n in manifest["nodes"])
    else:
        name = resolved[0][0].get("assistant_name", config["control_subdir"])
        source_root = resolved[0][0].get("source_root") or ["history", sorted(sid for _, sid in resolved)]
    if not isinstance(name, str) or not name.strip() or len(name) > 256:
        raise ValueError("备份中的助手目录名称无效")
    dest = Destination(store, channel, source_ids)
    if parent != "0":
        target = dest.records.get(parent)
        if not target or not native.live(target) or target.get("shared") or str(target.get("type")) != "0":
            raise ValueError("设置中的父文件夹不存在或为共享项目，请核对用户端的父文件夹")
    root = dest.folder(parent, ["assistant", name, source_root], name)
    if manifest:
        with zipfile.ZipFile(cloud) as bundle:
            restore_native(dest, bundle, manifest, root, resolved, subtree)
    else:
        restore_transcripts(dest, resolved, root, config, stage)
    current = load_config(data)
    if any(config[k] != current[k] for k in ("work_dir","control_dir","control_subdir")):
        raise ValueError("导入期间助手目录设置已变化，请核对设置后重试")
    update_config(data, {"control_dir": root, "control_subdir": name}, config_revision(current))
