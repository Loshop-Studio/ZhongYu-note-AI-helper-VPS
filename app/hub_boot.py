"""Install and manage a machine-wide boot task. Run setup actions elevated."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path
import xml.etree.ElementTree as ET

NAME="ZhongYuHub"
NS="http://schemas.microsoft.com/windows/2004/02/mit/task"


def machine_dir():
    return Path(os.environ["ProgramData"])/"ZhongYuHub"


def task_xml(executable):
    ET.register_namespace("",NS)
    root=ET.Element("{%s}Task"%NS,version="1.2")
    def add(parent,tag,text=None,**attrs):
        node=ET.SubElement(parent,tag,attrs)
        node.text=text
        return node
    triggers=add(root,"Triggers")
    boot=add(triggers,"BootTrigger")
    add(add(boot,"Repetition"),"Interval","PT5M")
    add(boot,"Enabled","true")
    add(add(triggers,"LogonTrigger"),"Enabled","true")
    principal=add(add(root,"Principals"),"Principal",id="Service")
    add(principal,"UserId","S-1-5-19")
    add(principal,"RunLevel","LeastPrivilege")
    settings=add(root,"Settings")
    for tag,value in [("MultipleInstancesPolicy","IgnoreNew"),("DisallowStartIfOnBatteries","false"),
                      ("StopIfGoingOnBatteries","false"),("StartWhenAvailable","true"),
                      ("ExecutionTimeLimit","PT0S")]:
        add(settings,tag,value)
    restart=add(settings,"RestartOnFailure")
    add(restart,"Interval","PT1M")
    add(restart,"Count","999")
    action=add(add(root,"Actions",Context="Service"),"Exec")
    add(action,"Command",str(executable))
    add(action,"Arguments","--boot-service")
    return ET.tostring(root,encoding="utf-16",xml_declaration=True)


def protected(path):
    path.mkdir(parents=True,exist_ok=True)
    subprocess.run(["icacls",str(path),"/inheritance:r","/grant:r","*S-1-5-18:(OI)(CI)F",
                    "*S-1-5-32-544:(OI)(CI)F","*S-1-5-19:(OI)(CI)M"],check=True)


HEALTH=b"ZhongYuHub:ready"


def ready():
    conn=HTTPConnection("127.0.0.1",18766,timeout=1)
    try:
        conn.request("GET","/healthz")
        reply=conn.getresponse()
        return reply.status==200 and reply.read(64)==HEALTH
    except (OSError, HTTPException):
        return False
    finally:
        conn.close()


def ensure_started(timeout=35):
    if ready():
        return True
    # A standard user may only be able to wait for the automatic trigger.
    try:
        subprocess.run(["schtasks","/Run","/TN",NAME],timeout=8,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    except (OSError,subprocess.TimeoutExpired):
        pass
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if ready():
            return True
        time.sleep(.5)
    return False


def install(legacy):
    from vps.state import instance_lock
    data=machine_dir()
    protected(data)
    # A complete, idle legacy directory is staged and published in one rename.
    target=data/"data"
    if not target.exists() and legacy and legacy.is_dir():
        with instance_lock(legacy), tempfile.TemporaryDirectory(dir=data) as stage:
            shutil.copytree(legacy,Path(stage)/"copy")
            os.replace(Path(stage)/"copy",target)
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=data) as temporary:
        xml=Path(temporary)/"task.xml"
        xml.write_bytes(task_xml(Path(sys.executable).resolve()))
        subprocess.run(["schtasks","/Create","/TN",NAME,"/XML",str(xml),"/F"],check=True)
    if not ensure_started():
        raise RuntimeError("ZhongYuHub did not become ready on 127.0.0.1:18766")
