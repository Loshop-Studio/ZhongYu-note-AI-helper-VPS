"""One-time, conservative grouping of proven folder-mode conversations."""
import json
import logging
from .channel import active_folders
from .notices import FOLDER

ARCHIVE = "旧版对话"


def archived(store, folder):
    return bool(store.meta("legacy-silent:"+folder) or store.meta("legacy-archive:"+folder))


def reserved(store, row):
    fid = str(row.get("fileId") or "")
    return (row.get("fileName") in (ARCHIVE,FOLDER) or store.meta("notice-folder:"+fid)
            or archived(store,fid))


def evidence(store, folder):
    session = store.meta("session:"+folder)
    if not session or store.meta("disabled:"+folder) or store.meta("rebuild-unbound:"+folder):
        return set()
    if store.db.execute("SELECT 1 FROM jobs WHERE folder=? AND status IN ('pending','ready')",
                        (folder,)).fetchone():
        return set()
    return {r[0] for r in store.db.execute("""SELECT j.note_id FROM jobs j
            JOIN exchanges e ON e.job_id=j.id WHERE j.folder=? AND e.session_id=?
            AND j.status='done' AND e.completed IS NOT NULL""",(folder,session))}


def safe_contents(store, folder, rows):
    questions = evidence(store,folder)
    if not questions or not rows:
        return False
    known = {r[0] for r in store.db.execute("SELECT note_id FROM jobs WHERE folder=?",(folder,))}
    ids = set()
    reply = False
    for row in rows:
        key = row.get("fileId")
        answer = str(row.get("fileName") or "").startswith("AI回复")
        if (not key or key in ids or str(row.get("parentId"))!=folder
                or str(row.get("type")) not in ("1","12") or row.get("shared") not in (False,0)
                or any(row.get(k) for k in ("isRecycleBin","isDeleted","wasDeleted"))
                or (not answer and key not in known)):
            return False
        ids.add(key)
        reply |= answer
    return bool(ids & questions) and reply


def inventory(rows):
    return sorted((r["fileId"],r["fileName"],r.get("fileUrl"),str(r["type"]),str(r.get("version")))
                  for r in rows)


def advance(store, channel, parent, items, stop, batch=2):
    # Freeze the initial candidate list. A folder moved back by the owner stays there.
    key = "legacy-group:"+parent
    saved = store.meta(key)
    if saved in ("done","review"):
        return
    folders = active_folders(items,parent)
    if saved is None:
        pending = [[r["fileId"],r["fileName"]] for r in folders
                   if not reserved(store,r) and evidence(store,r["fileId"])]
        state = dict(pending=pending,destination=None)
        store.set_meta(key,json.dumps(state) if pending else "done")
        if not pending:
            return
    else:
        state = json.loads(saved)
    pending = state["pending"]
    for _ in range(batch):
        if not pending or stop.is_set():
            break
        folder,name = pending[0]
        if any(r["fileId"]==folder and r["fileName"]==name for r in folders):
            rows = channel.children(folder)
            if safe_contents(store,folder,rows):
                destination = state["destination"]
                if not destination:
                    found = [r for r in items if r.get("fileName")==ARCHIVE]
                    if found:
                        if len(found)!=1 or not active_folders(found,parent):
                            raise ValueError("ambiguous_archive")
                        destination = found[0]["fileId"]
                        if store.meta("session:"+destination) or channel.children(destination):
                            raise ValueError("existing_conversation")
                    else:
                        destination = channel.new_subfolder(parent,ARCHIVE)
                    state["destination"] = destination
                    store.set_meta("legacy-archive:"+destination,"1")
                    store.set_meta(key,json.dumps(state))
                channel.move_child_folder(parent,folder,destination,name)
                # Folder identity survives renames and moves back into the live inbox.
                store.set_meta("legacy-silent:"+folder,"1")
                if inventory(channel.children(folder)) != inventory(rows):
                    raise ValueError("contents_changed")
                logging.info("legacy_folder_grouped remaining=%s",len(pending)-1)
        pending.pop(0)
        store.set_meta(key,json.dumps(state) if pending else "done")
