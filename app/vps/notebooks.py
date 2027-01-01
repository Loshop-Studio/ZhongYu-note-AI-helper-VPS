"""One native type-12 note per conversation. Resource IDs, never page numbers, identify turns."""
import datetime as dt
import hashlib
import json
import logging
import re
import time

import zy_upload
from .channel import is_question, Channel
from .titles import placeholder

LOG = logging.getLogger("zhongyu.ai")
TITLE_COMMAND = object()


def command_title(name):
    name = name.strip()
    return "/" + name[1:] if name.startswith(("/", "／")) else ""


REPLY = re.compile(r"zy-ai-([0-9a-f]{32})-(\d+)$")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def marker(job_id, index):
    return "zy-ai-%s-%04d" % (job_id[:32], index)


def manifest(rows):
    return sorted(tuple(str(r.get(k, "")) for k in
                        ("id", "pageName", "pageIndex", "resourceType", "md5", "ossImageUrl")) for r in rows)


def pages(rows, fid):
    """Reject ambiguous slots and incomplete resources instead of guessing a destination."""
    if not isinstance(rows, list):
        raise ValueError("invalid_resources")
    grouped, slots, names = {}, {}, {}
    for r in rows:
        if r.get("wasDeleted") or r.get("isDeleted"):
            continue
        name = r.get("pageName")
        idx = str(r.get("pageIndex", ""))
        if (not name or not isinstance(name, str) or not idx.isdecimal()
                or str(r.get("fileId", fid)) != fid or not r.get("id")
                or slots.setdefault(int(idx), name) != name or names.setdefault(name, int(idx)) != int(idx)):
            raise ValueError("invalid_page_slot")
        grouped.setdefault(name, []).append(r)
    return {slots[i]: grouped[slots[i]] for i in sorted(slots)}


def page_stamp(rows):
    # Inserting or moving another page must not invalidate this question.
    return digest(sorted(tuple(str(r.get(k) or "") for k in ("id","md5","resourceType","ossImageUrl"))
                         for r in rows))


def live_note(channel, parent, fid):
    matches = [n for n in channel.children(parent) if str(n.get("fileId")) == fid]
    if len(matches) != 1 or not is_question(matches[0]):
        raise ValueError("note_unavailable")
    row = matches[0]
    payload = dict(fileId=fid, parentId=parent, fileName=row["fileName"],
                   fileUrl=row.get("fileUrl") or "", type="12")
    zy_upload._check_index(matches, payload)
    return payload, int(row["version"])


class QuestionChanged(ValueError):
    """Never post an answer to a page edited during generation."""


def append(channel, parent, fid, paths, job, source, store):
    """Append a batch. Never send an original resource in AddOrUpdate, even on a retry."""
    if not paths or not re.fullmatch(r"[a-zA-Z0-9_-]+", fid) or not re.fullmatch(r"[0-9a-f]{64}",job):
        raise ValueError("invalid_note")
    cli = channel.cli
    uid = str(zy_upload.get_user_id(cli) or "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", uid):
        raise ValueError("invalid_owner")
    expected, version = live_note(channel, parent, fid)
    before = cli.get_resources(fid)
    grouped = pages(before, fid)
    base = f"/storage/emulated/0/Android/data/com.friday.cloudsnote/userNote/{uid}/note/{fid}/"
    markers = [marker(job, i) for i in range(len(paths))]
    targets = {base + key for key in markers}
    # An empty page_name denotes a title command, independent of any page or preview.
    if not source["page_name"]:
        if digest(command_title(expected["fileName"])) != source["stamp"]:
            raise QuestionChanged()
    elif source["page_name"] not in grouped:
        raise ValueError("missing_question_page")
    existing = targets.intersection(grouped)
    if not existing:
        if source["page_name"] and page_stamp(grouped[source["page_name"]]) != source["stamp"]:
            raise QuestionChanged()
        if any(r.get("pageName") in targets for r in before):
            raise ValueError("deleted_reply_page")
        start = 1 + max((int(rows[0]["pageIndex"]) for rows in grouped.values()), default=-1)
        now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
        sts, _ = zy_upload.generate_sts_token(cli, uid, "note_v2", nonce=fid)
        endpoint = sts.get("endpoint") or "https://%s.%s.aliyuncs.com" % (
            sts["bucket"], sts.get("region") or "oss-cn-hangzhou")
        root = endpoint.replace("https://","http://",1).rstrip("/") + "/"
        listing = zy_upload.upload_page_objects(sts, uid, now.strftime("%Y%m%d"),
            now.strftime("%Y-%m-%d %H:%M:%S"), fid, root, paths, markers, start)
        if (live_note(channel, parent, fid) != (expected, version)
                or manifest(cli.get_resources(fid)) != manifest(before)):
            raise ValueError("concurrent_edit")
        zy_upload.save_resource_list(cli, listing)
    elif existing != targets:
        raise ValueError("incomplete_reply")

    after = cli.get_resources(fid)
    verified = pages(after, fid)
    if manifest([r for r in after if r.get("pageName") not in targets]) != manifest(
            [r for r in before if r.get("pageName") not in targets]):
        raise ValueError("concurrent_edit")
    for name in targets:
        rows = verified.get(name, [])
        required = {name + "/" + rel for rel, _, _ in zy_upload.TEMPLATE_RESOURCES}
        required.add(name + "/res/image/" + zy_upload.IMG_FILENAME)
        if ({r["id"] for r in rows if r.get("ossImageUrl")} != required
                or len(rows) != len(required) or sorted(str(r["resourceType"]) for r in rows) !=
                sorted(["0"] + [str(typ) for _, _, typ in zy_upload.TEMPLATE_RESOURCES])):
            raise ValueError("incomplete_reply")
    if not existing and manifest([r for r in after if r.get("pageName") in targets]) != manifest(listing):
        raise ValueError("reply_changed")
    if live_note(channel, parent, fid) != (expected, version):
        raise ValueError("concurrent_edit")
    # Publish through the same five fields that the tablet uses, preserving location and URL.
    if (existing and source["publish_version"] is not None and version > source["publish_version"]
            and expected["fileName"] == source["publish_name"]):
        # The server applied the index write but the response was lost.
        return expected["fileName"]
    if source["title"] and placeholder(expected["fileName"]):
        expected["fileName"] = source["title"]
    with store.db as db:
        db.execute("UPDATE page_jobs SET publish_version=?,publish_name=? WHERE job_id=?",
                   (version, expected["fileName"], job))
    zy_upload._write_index(cli, expected)
    actual, updated = live_note(channel, parent, fid)
    if actual != expected or updated <= version:
        raise ValueError("version_not_advanced")
    return actual["fileName"]


def discover(store, note, grouped, baseline):
    fid = str(note["fileId"])
    key = "note:" + fid
    name = str(note.get("fileName") or "新建笔记")
    title = name[:80]
    command = command_title(name)
    replies = {match[1] for name in grouped
               for match in [REPLY.fullmatch(name.rsplit("/", 1)[-1])] if match}
    sources = {}
    known = {r["id"]: r["status"] for r in store.db.execute(
        "SELECT id,status FROM jobs WHERE folder=?", (key,))}
    with store.db as db:
        sid = store.meta("session:" + key)
        previous = store.session(int(sid))["title"] if sid and command else None
        if not sid:
            sid = db.execute("INSERT INTO sessions(title,created) VALUES (?,?)",
                             (title, time.time())).lastrowid
            db.execute("INSERT INTO meta VALUES (?,?)", ("session:" + key, str(sid)))
        # Cancel superseded work before the outbox is drained. Never send a stale
        # command result into a renamed notebook, or a page answer into a command.
        if any(status in ("pending", "ready") for status in known.values()):
            obsolete = db.execute("""SELECT j.id FROM jobs j JOIN page_jobs p ON p.job_id=j.id
                                  WHERE j.folder=? AND j.status IN ('pending','ready')
                                  AND ((p.page_name='' AND p.stamp<>?) OR (p.page_name<>'' AND ?))""",
                                  (key, digest(command), bool(command))).fetchall()
            for row in obsolete:
                db.execute("DELETE FROM pages WHERE job_id=?", (row["id"],))
                db.execute("UPDATE jobs SET status='ignored',error='title_changed' WHERE id=?", (row["id"],))
                db.execute("UPDATE exchanges SET outcome='failed' WHERE job_id=? AND outcome='pending'", (row["id"],))
        if command:
            jid = digest(["note-command-v1", fid, command])
            if jid not in known:
                # Old clients may already have handled this title as a page question.
                skip = baseline or previous == title or jid[:32] in replies
                db.execute("""INSERT INTO jobs(id,folder,note_id,question,status,created)
                              VALUES(?,?,?,?,?,?)""", (jid,key,fid,command,
                              "ignored" if skip else "pending",time.time()))
                db.execute("INSERT INTO page_jobs(job_id,page_name,stamp) VALUES (?,'',?)", (jid,digest(command)))
            sources[jid] = TITLE_COMMAND
        for name, rows in grouped.items():
            if REPLY.fullmatch(name.rsplit("/",1)[-1]):
                continue
            jid = digest(["note-page-v1", fid, name])
            if known.get(jid) not in (None,"pending"):
                continue
            # A native page can have many resources. Wait for a composite preview.
            urls, _ = Channel._select_images([r for r in rows if str(r.get("resourceType")) == "2"], 1)
            if not urls:
                continue
            stamp = page_stamp(rows)
            answered = jid[:32] in replies
            if jid not in known:
                db.execute("""INSERT INTO jobs(id,folder,note_id,question,status,created)
                              VALUES(?,?,?,?,?,?)""", (jid,key,fid,title,
                              "ignored" if baseline or answered or command else "pending",time.time()))
                db.execute("INSERT INTO page_jobs(job_id,page_name,stamp) VALUES (?,?,?)", (jid,name,stamp))
            elif answered:
                db.execute("UPDATE jobs SET status='ignored',error='already_answered' WHERE id=?", (jid,))
            else:
                db.execute("UPDATE page_jobs SET stamp=? WHERE job_id=? AND stamp<>?", (stamp,jid,stamp))
            sources[jid] = (urls, stamp, rows)
        if (grouped or command) and baseline:
            db.execute("DELETE FROM meta WHERE key IN (?,?)", ("baseline:" + key, "restored-note:" + fid))
    return sources


def cycle(worker, channel, renderer, parent, items):
    store, cfg = worker.store, worker.config
    notes = [n for n in items if is_question(n) and str(n.get("type")) == "12"
             and str(n.get("parentId",parent)) == parent and not store.meta("disabled:note:" + str(n["fileId"]))]
    # Record the first inventory before fetching resources. A timeout must not turn old pages into questions.
    init = "notebooks:" + parent
    if not store.meta(init):
        with store.db as db:
            if cfg["ignore_existing_on_first_run"]:
                db.executemany("INSERT OR IGNORE INTO meta VALUES (?, '1')",
                               [("baseline:note:" + str(n["fileId"]),) for n in notes])
            db.execute("INSERT INTO meta VALUES (?, '1')", (init,))
    ok = True
    sessions, pending = {}, []
    for note in notes:
        if worker.stop.is_set():
            return True
        fid = str(note["fileId"])
        key = "note:" + fid
        try:
            grouped = pages(channel.cli.get_resources(fid), fid)
            sources = discover(store, note, grouped, bool(store.meta("baseline:" + key)
                                or store.meta("restored-note:" + fid)))
            sessions[key] = (str(note.get("createTime") or ""), int(store.meta("session:" + key)))
            # A missing page can be a partial sync. Leave its job on disk until it reappears.
            if not command_title(note.get("fileName") or "") and (not cfg["page_vision"] or not grouped):
                continue
            worker.silence_excess(key)
            if not worker.deliver(channel, key, renderer, available=grouped):
                ok = False
                continue
            jobs = store.db.execute("""SELECT * FROM jobs WHERE folder=? AND status='pending'
                                     ORDER BY created,rowid""",(key,))
            for job in jobs:
                if job["id"] not in sources:
                    continue
                if job["next_try"] > time.time():
                    break
                pending.append((job,sources[job["id"]]))
        except Exception as exc:
            LOG.warning("notebook_scan_failed code=%s",type(exc).__name__)
            ok = False
    order = sorted(sessions, key=sessions.get, reverse=True)
    store.set_meta("folder_order", json.dumps(order))
    store.set_meta("current_folder", order[0] if order else "")
    if order:
        store.set_meta("active_session", sessions[order[0]][1])
    store.set_meta("last_poll", dt.datetime.now(dt.timezone.utc).isoformat())
    blocked = set()
    for job, source in sorted(pending, key=lambda pair:pair[0]["created"])[:cfg["max_jobs_per_poll"]]:
        if worker.stop.is_set():
            break
        key = job["folder"]
        if key in blocked:
            continue
        if source is TITLE_COMMAND:
            try:
                live, _ = live_note(channel, parent, job["note_id"])
            except Exception as exc:
                LOG.warning("command_check_failed code=%s", type(exc).__name__)
                ok = False
                continue
            if command_title(live["fileName"]) != job["question"]:
                continue
        worker.prepare(job, channel, renderer, source)
        if not worker.deliver(channel, key, renderer, only_job=job["id"]):
            ok = False
            blocked.add(key)
        elif store.db.execute("SELECT status FROM jobs WHERE id=?",(job["id"],)).fetchone()[0]=="pending":
            blocked.add(key)
    return ok
