"""Supervise the one personal worker using the installation's data directory."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading

from .state import instance_lock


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
                wanted={root}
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
