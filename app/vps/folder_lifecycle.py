"""Back up, remove and restore the one bound assistant folder for this account."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile
import time
import zipfile
import uuid

import zy_upload
from . import notebook_archive as native
from .account_archive import save_sessions
from .channel import Channel, is_question
from .settings import atomic_json, configuration_lock, credentials_lock, load_config, load_credentials, update_config
from .state import Store


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_backup(data, stage, channel, root, owner, report):
    cloud = stage / "cloud.zip"
    native.capture(channel, root, owner, cloud, report)
    report("正在打包用户端会话和云笔记原件。")
    with contextlib.closing(Store(data / "worker.sqlite3")) as store:
        save_sessions(store, stage)
    pack = stage / "complete.tmp"
    inventory = {}
    with zipfile.ZipFile(pack, "w", allowZip64=True) as archive:
        for source in stage.glob("*.zip"):
            member = owner + "/" + source.name
            inventory[member] = source.stat().st_size
            archive.write(source, member)
        archive.writestr("accounts.json", json.dumps(dict(format="zhongyu-hub-v1", accounts=[owner], files=inventory)))
    report("正在回读校验完整备份包。")
    with zipfile.ZipFile(pack) as archive:
        if archive.testzip() is not None:
            raise ValueError("备份包回读校验失败")
    with zipfile.ZipFile(cloud) as archive:
        manifest = native.validate(archive, owner)
    with pack.open("rb+") as handle:
        os.fsync(handle.fileno())
    name = "notebooks-" + secrets.token_hex(12) + ".zip"
    target = data / "archives" / name
    pack.replace(target)
    return dict(owner=owner, name=name, sha256=digest(target), folder=root["fileId"],
                parent=root["parentId"], phase="removing"), manifest


def expected(node, name):
    return dict(fileId=node["fileId"], fileName=name, fileUrl=node["fileUrl"] or "",
                parentId=node["parentId"], type=str(node["type"]))


def check_resources(channel, node):
    rows = native.index(channel.cli.get_resources(node["fileId"]))
    actual = {(page.split("/note/"+node["fileId"]+"/",1)[1], key[len(page)+1:], num, str(typ), md5)
              for key,(md5,page,num,typ,url) in rows.items()}
    saved = {(r["page"], r["local"], r["index"], str(r["type"]), r["md5"]) for r in node["resources"]}
    if actual != saved:
        raise ValueError("笔记编辑内容已变化，请先恢复并重新备份")


def remove(channel, manifest, report):
    nodes = manifest["nodes"]
    root = nodes[0]
    # Recheck the captured tree and resources before making the first change.
    if native.tree(channel, root) != [{k:v for k,v in n.items() if k!="resources"} for n in nodes]:
        raise ValueError("备份后云目录已变化")
    for i,node in enumerate(nodes,1):
        report(f"备份包已保存，正在复核第 {i}/{len(nodes)} 项。")
        if str(node["type"])!="0":
            check_resources(channel, node)
    parent = root["parentId"]
    root_row = expected(root, root["fileName"])
    zy_upload._check_index(channel.children(parent), root_row)
    zy_upload._write_index(channel.cli, dict(root_row,fileName="新建文件夹"))
    zy_upload._check_index(channel.children(parent),dict(root_row,fileName="新建文件夹"))
    for i,node in enumerate(reversed(nodes),1):
        report(f"正在移除已备份的云端笔记和目录，第 {i}/{len(nodes)} 项。")
        row = expected(node, "新建文件夹" if node is root else node["fileName"])
        current = zy_upload._check_index(channel.children(row["parentId"]), row)
        if row["type"]=="0":
            if any(native.live(n) for n in channel.children(row["fileId"])):
                raise ValueError("目录中还有未备份的内容，已停止删除")
        else:
            if current.get("version")!=node.get("version"):
                raise ValueError("备份后笔记已被修改")
            check_resources(channel,node)
        body = channel.cli.enc(json.dumps([row["fileId"]]))
        code, response = zy_upload._post_raw(channel.cli,"/CloudNotes/api/Notes/Delete",body)
        if code!=200 or json.loads(response).get("code")!=0:
            raise ValueError("中育未确认删除，备份已保留")
        if any(n["fileId"]==row["fileId"] and native.live(n) for n in channel.children(row["parentId"])):
            raise ValueError("目录回读仍可见，备份已保留")
    ids = {n["fileId"] for n in nodes}
    if any(n["fileId"] in ids and native.live(n) for n in channel.cli.get_all_notes()):
        raise ValueError("云端仍有未移除的备份条目")


def transition(data, mode, report=None):
    report=report or (lambda message:None)
    from .account_archive import Archives
    journal = data / "folder-away.json"
    archives = data / "archives"
    archives.mkdir(exist_ok=True)
    report("正在等候账号当前的同步任务结束。")
    with credentials_lock(data,exclusive=True), tempfile.TemporaryDirectory(dir=archives) as tmp:
        stage = Path(tmp)
        cfg = load_config(data)
        creds = load_credentials(data)
        owner = native.account_id(creds)
        folder = cfg["control_dir"]
        if not folder or str(folder)=="0" or folder==cfg["work_dir"]:
            raise ValueError("请先绑定一个有效的助手母目录")
        report("正在连接中育，核对绑定的助手目录。")
        channel = Channel(creds)
        if mode=="depart":
            if journal.exists():
                raise ValueError("已有待恢复的备份，请点击一键跑回")
            roots = [n for n in channel.children(cfg["work_dir"]) if n["fileId"]==folder and native.live(n)]
            if len(roots)!=1 or str(roots[0]["type"])!="0" or roots[0].get("shared") or str(roots[0].get("parentId"))!=cfg["work_dir"]:
                raise ValueError("无法唯一确认已绑定的自有助手母目录")
            if (data/"folder-name.json").exists():
                raise ValueError("助手目录正在改名，请在改名完成后再试")
            report("正在读取助手目录和子目录清单。")
            record, manifest = write_backup(data,stage,channel,roots[0],owner,report)
            with configuration_lock(data):
                latest=load_config(data)
                if any(latest[k]!=cfg[k] for k in ("control_dir","work_dir","control_subdir")) or (data/"folder-name.json").exists():
                    raise ValueError("备份时目录设置发生变化，已停止")
                atomic_json(journal,record)
            remove(channel,manifest,report)
            record["phase"]="away"
            atomic_json(journal,record)
        elif mode=="return":
            if not journal.is_file():
                raise ValueError("没有待原位恢复的助手目录")
            record = json.loads(journal.read_text("utf8"))
            bound={record["folder"],record.get("ids",{}).get(record["folder"])}
            if record["owner"]!=owner or folder not in bound or record["parent"]!=cfg["work_dir"]:
                raise ValueError("绑定账号或原目录已改变")
            source = archives / Archives.valid(record["name"])
            report("正在校验原位恢复备份包。")
            if digest(source)!=record["sha256"]:
                raise ValueError("备份包完整性校验失败")
            cloud = stage/"cloud.zip"
            with zipfile.ZipFile(source) as archive, archive.open(owner+"/cloud.zip") as src, cloud.open("xb") as out:
                shutil.copyfileobj(src,out,1024*1024)
            with zipfile.ZipFile(cloud) as archive:
                manifest = native.validate(archive,owner)
            if (manifest["nodes"][0]["fileId"],manifest["nodes"][0]["parentId"])!=(record["folder"],cfg["work_dir"]):
                raise ValueError("备份母目录与原绑定不符")
            if "ids" not in record:
                live_ids={r["fileId"] for r in channel.cli.get_all_notes() if native.live(r)}
                namespace=uuid.UUID(manifest["pack"])
                record["ids"]={n["fileId"]:(n["fileId"] if n["fileId"] in live_ids else
                    uuid.uuid5(namespace,"original-location:"+n["fileId"]).hex) for n in manifest["nodes"]}
                atomic_json(journal,record)
            ids=record["ids"]
            native.restore(channel,cloud,owner,original_ids=ids,report=report)
            # Recreated indexes can have new timestamps. Keep old questions from
            # being charged again; existing pending jobs retain their own status.
            rows={n["fileId"]:n for n in channel.cli.get_all_notes() if native.live(n)}
            with contextlib.closing(Store(data/"worker.sqlite3")) as store, store.db:
                for old,new in ids.items():
                    if old==new:continue
                    for prefix in ("session:","old:","rename:","label:","disabled:","initialized:","children:"):
                        store.db.execute("UPDATE meta SET key=? WHERE key=?",(prefix+new,prefix+old))
                    store.db.execute("UPDATE jobs SET folder=? WHERE folder=?",(new,old))
                    store.db.execute("UPDATE jobs SET note_id=? WHERE note_id=?",(new,old))
                    store.db.execute("UPDATE meta SET value=? WHERE key='current_folder' AND value=?",(new,old))
                order=json.loads(store.meta("folder_order","[]"))
                store.db.execute("INSERT OR REPLACE INTO meta VALUES ('folder_order',?)",(json.dumps([ids.get(k,k) for k in order]),))
                for node in manifest["nodes"]:
                    note=rows[ids[node["fileId"]]]
                    if is_question(note):
                        identity=store.identity(note["parentId"],note)
                        store.db.execute("INSERT OR IGNORE INTO jobs(id,folder,note_id,question,status,created) VALUES (?,?,?,?,?,?)",
                                         (identity,note["parentId"],note["fileId"],note["fileName"],"ignored",time.time()))
            update_config(data,{"control_dir":ids[record["folder"]]},restoring_folder=True)
            journal.unlink()
        else:
            raise ValueError("无效操作")
    (data/"wake.request").touch()
