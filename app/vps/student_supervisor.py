"""Run exactly one selected personal workspace. A switch drains the previous child's current cycle."""
import os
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
    child=None
    with instance_lock(guard):
        try:
            while not stop.is_set():
                folder=selection(root)
                if child and (folder!=current or child.poll() is not None):
                    child.stdin.close()
                    child.wait()
                    child=None
                    continue
                if child is None:
                    cmd=[sys.executable]
                    if not getattr(sys,"frozen",False):
                        cmd.append(str(Path(__file__).resolve().parents[1]/"ai_worker.py"))
                    child=subprocess.Popen(cmd+["--worker-child"],stdin=subprocess.PIPE,
                            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),env=dict(os.environ,ZY_DATA_DIR=str(folder)))
                    current=folder
                stop.wait(2)
        finally:
            if child:
                child.stdin.close()
                child.wait()
    return 0
