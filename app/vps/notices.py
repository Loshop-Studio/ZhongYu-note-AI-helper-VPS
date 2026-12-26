"""Authenticated, account-scoped notifications. No provider or quota operations."""
import datetime
import json
import logging
from pathlib import Path
import re
import tempfile
import time
from Crypto.Signature import eddsa
from . import registry
from .channel import active_folders
from .settings import atomic_json


LABELS = {"admin":"管理员通知", "version":"版本更新", "system":"系统通知"}
FOLDER = "系统通知"


def incoming(data, credentials):
    lease = registry.verified(data)
    n = lease.get("notice")
    if not n:
        return
    account = registry.account_fields(credentials)["account"]
    now = time.time()
    if (lease.get("account")!=account or lease["expires"]<=now or not isinstance(n,dict)
            or not re.fullmatch("[a-f0-9]{32}",n["id"]) or n["kind"] not in LABELS
            or not 1<=len(n["title"])<=36 or not 1<=len(n["body"])<=1200
            or not now+15<n["until"]<=now+600):
        return
    device = registry.identity(registry.read(data,"device.json")["secret"])
    msg = json.dumps(["zy-notice-v1",device,account,n["id"],n["kind"],n["title"],n["body"],
                      n["created"],n["until"]],ensure_ascii=False,separators=(",",":")).encode()
    key = eddsa.import_public_key(bytes.fromhex(registry.PUBLIC))
    eddsa.new(key,"rfc8032").verify(msg,bytes.fromhex(n["sig"]))
    receipt = dict(id=n["id"],account=account)
    if registry.read(data,"notice-receipt.json") != receipt:
        return n, receipt


def deliver(data, credentials, store, channel, renderer, parent, items):
    pending = incoming(data, credentials)
    if not pending:
        return
    n, receipt = pending
    matches = [r for r in items if r.get("fileName")==FOLDER]
    if not matches:
        folder = channel.new_subfolder(parent,FOLDER)
    elif len(matches)==1 and active_folders(matches,parent):
        folder = matches[0]["fileId"]
    else:
        raise ValueError("ambiguous_notification_folder")
    store.set_meta("notice-folder:"+folder,"1")
    stamp = datetime.datetime.fromtimestamp(n["created"],datetime.timezone(datetime.timedelta(hours=8)))
    label = LABELS[n["kind"]]
    name = "【%s】%s" % (label,n["title"])
    text = "%s\n%s   ·   %s（北京时间）\n\n%s" % (
        n["title"], label, stamp.strftime("%Y-%m-%d %H:%M"), n["body"])
    pages = renderer.paginate_plain(text)
    scratch = Path(data)/"tmp"
    scratch.mkdir(exist_ok=True,mode=0o700)
    with tempfile.TemporaryDirectory(prefix="notice-",dir=scratch) as tmp:
        paths = []
        for i,lines in enumerate(pages,1):
            path = Path(tmp)/("%d.png"%i)
            renderer.render(lines,path,i,len(pages))
            paths.append(path)
        channel.upload(paths,name,folder,n["created"],delivery_key="notice:"+n["id"])
    atomic_json(Path(data)/"notice-receipt.json",receipt)
    logging.info("notice_delivered kind=%s pages=%s",n["kind"],len(paths))
