"""Name a typed or illustrated question once without creating a new job."""
import logging
import re
import unicodedata

from .channel import is_question

LOG = logging.getLogger(__name__)


def placeholder(value):
    name = unicodedata.normalize("NFKC", value).strip()
    return not name or bool(re.fullmatch(
        r"(?:(?:新建|新|未命名|无标题)(?:云?笔记)?|云?笔记)[\d\s_():.\-]*", name))


def folder_placeholder(value):
    name = unicodedata.normalize("NFKC", value).strip()
    return bool(re.fullmatch(
        r"(?:(?:新建|新|未命名|无标题)(?:文件夹|目录|会话|对话)?|文件夹)[\d\s_():.\-]*", name))


def topic(answer, transcript=""):
    first, _, rest = answer.strip().partition("\n")
    match = re.fullmatch(r"(提问标题|主题)\s*[：:]\s*(.+)", first.replace("**", "").strip(" #*"))
    if match and rest.strip():
        answer, raw, typed = rest.strip(), match[2], match[1] == "提问标题"
    elif not match and isinstance(transcript, str) and 0 < len(transcript.strip()) <= 24:
        # A transcript can name a reply, but doesn't prove the page was typed.
        raw, typed = transcript, False
    else:
        return answer, "", False
    title = re.sub(r'[\\/:*?"<>|#\x00-\x1f]', "", raw.replace("/", "∕")).strip(" .‘’“”「」")
    if (placeholder(title) or folder_placeholder(title) or not re.search(r"[^\W\d_]", title) or len(title)>48
            or title.startswith(("AI回复","【电脑】","／"))
            or re.search(r"不清|无法辨认|无法识别|未识别|无内容|未提供|空白|未知|不改名|没有问题|^无$",title)):
        return answer, "", False
    return answer, title, typed


def reconcile(store, channel, folder):
    """Persist intent before writing. Recover a lost acknowledgement before discovery."""
    rows = store.db.execute("""SELECT r.*,j.folder,j.note_id FROM note_renames r
        JOIN jobs j ON j.id=r.job_id WHERE j.folder=? AND j.status='done'""",(folder,)).fetchall()
    unresolved = set()
    for task in rows:
        try:
            note_id = task["note_id"]
            stamp = channel.page_snapshot(note_id,1).stamp
            note = next((n for n in channel.children(folder) if str(n.get("fileId"))==note_id),None)
            renamed = None
            if (note and is_question(note) and str(note.get("type"))=="12"
                    and str(note.get("parentId"))==folder and stamp==task["fingerprint"]):
                if task["attempts"] and note["fileName"]==task["title"]:
                    renamed = note
                elif (task["attempts"]<3 and placeholder(note.get("fileName") or "")
                      and store.identity(folder,note)==task["job_id"]):
                    with store.db:
                        store.db.execute("UPDATE note_renames SET attempts=attempts+1 WHERE job_id=?",
                                         (task["job_id"],))
                    renamed = channel.rename_question(folder,note,task["title"])
                    if channel.page_snapshot(note_id,1).stamp != stamp:
                        renamed = None
            store.finish_rename(task,renamed)
        except Exception as exc:
            LOG.warning("note_rename_deferred code=%s",type(exc).__name__)
            unresolved.add((task["note_id"],task["title"]))
    return unresolved
