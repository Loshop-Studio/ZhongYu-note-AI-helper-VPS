"""Run exactly one selected personal workspace. A switch drains the previous child's current cycle."""
import os
import json
import re
from pathlib import Path
import signal
import subprocess
import sys
import threading

from .state import instance_lock
from .student_device import selection


def parent_stop():
    stop=threading.Event()
    def watch():
        try:
            os.read(0,1)
        finally:
            stop.set()
    threading.Thread(target=watch,daemon=True).start()
    return stop


def run(root):
    stop=threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:stop.set())
    guard=root/"supervisor"
    guard.mkdir(mode=0o700,exist_ok=True)
    children={}
    with instance_lock(guard):
        try:
            while not stop.is_set():
                wanted={selection(root)}
                enrolled=root/"student-vps-users.json"
                if enrolled.is_file():
                    for key in json.loads(enrolled.read_text("utf8")):
                        if key=="original":
                            wanted.add(root)
                        elif re.fullmatch("[0-9a-f]{64}",key):
                            folder=root/"student-users"/key
                            if (folder/"student-link.json").is_file():
                                wanted.add(folder)
                for folder,child in list(children.items()):
                    if folder not in wanted or child.poll() is not None:
                        child.stdin.close()
                        child.wait()
                        del children[folder]
                for folder in wanted.difference(children):
                    cmd=[sys.executable]
                    if not getattr(sys,"frozen",False):
                        cmd.append(str(Path(__file__).resolve().parents[1]/"ai_worker.py"))
                    children[folder]=subprocess.Popen(cmd+["--worker-child"],stdin=subprocess.PIPE,
                            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),env=dict(os.environ,ZY_DATA_DIR=str(folder)))
                stop.wait(2)
        finally:
            for child in children.values():
                child.stdin.close()
            for child in children.values():
                child.wait()
    return 0
