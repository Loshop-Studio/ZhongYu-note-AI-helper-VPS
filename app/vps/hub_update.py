"""Verified Hub updates. The boot task cannot display a UAC prompt in the desktop session."""
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
from pathlib import Path
from urllib.request import urlopen
from http.client import HTTPException
from Crypto.Signature import eddsa

from .edition import PUBLIC
from .settings import ConfigError
from .upgrade import VERSION, REPO

CHANNELS=(REPO,"Loshop-Studio/ZhongYu-note-AI-helper-VPS")
TARGET="Win7-x86" if sys.maxsize<2**32 else "x64"
INSTALLER="ZhongYuHub-Setup-"+TARGET+".exe"
MAX_BYTES=100*1024*1024
_lock=threading.Lock()


def version(tag):
    if not isinstance(tag,str) or not re.fullmatch(r"v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}",tag):
        raise ValueError("无效的发布版本")
    return tuple(map(int,tag[1:].split(".")))


def fetch(url,limit,timeout):
    with urlopen(url,timeout=timeout) as response:
        data=response.read(limit+1)
    if not data or len(data)>limit:
        raise ValueError("文件大小异常")
    return data


def latest():
    for repo in CHANNELS:
        try:
            raw=fetch("https://api.github.com/repos/"+repo+"/releases/latest",1024*1024,12)
            release=json.loads(raw)
            tag=release["tag_name"]
            if release.get("draft") or release.get("prerelease"):
                continue
            if version(tag)<=version(VERSION):
                return VERSION
            names={asset["name"] for asset in release["assets"] if asset.get("state")=="uploaded"}
            if {INSTALLER,INSTALLER+".sig"}<=names:
                return tag
        except (OSError,HTTPException,ValueError,KeyError,AttributeError,TypeError):
            continue
    raise ConfigError("无法读取一体机正式版，请检查 GitHub 连接，或稍后重试。")


def verified_setup(tag):
    if version(tag)<=version(VERSION):
        raise ConfigError("只能安装更新的一体机版本。")
    verifier=eddsa.new(eddsa.import_public_key(bytes.fromhex(PUBLIC)),"rfc8032")
    for repo in CHANNELS:
        url=f"https://github.com/{repo}/releases/download/{tag}/{INSTALLER}"
        try:
            sig=bytes.fromhex(fetch(url+".sig",256,15).decode("ascii").strip())
            if len(sig)!=64:continue
            blob=fetch(url,MAX_BYTES,90)
            digest=hashlib.sha256(blob).hexdigest()
            verifier.verify(f"zhongyu-hub:{INSTALLER}:{tag}:{digest}".encode(),sig)
            return blob,digest
        except (OSError,HTTPException,ValueError):
            continue
    raise ConfigError("一体机安装包下载或签名验证失败，已停止更新。")


def prepare(folder,body):
    if set(body)-{"target"}:raise ConfigError("更新参数无效。")
    if not _lock.acquire(False):raise ConfigError("已有更新任务在进行，请稍后重试。")
    try:
        tag=latest()
        result=dict(current=VERSION,latest=tag,platform=TARGET)
        if "target" not in body:return result
        if body["target"]!=tag or tag==VERSION:
            raise ConfigError("发布版本已变化或已是最新版，请重新检查。")
        blob,digest=verified_setup(tag)
        root=Path(folder)/"updates"
        root.mkdir(mode=0o700,exist_ok=True)
        name=tag+"-"+digest+".exe"
        with tempfile.TemporaryDirectory(dir=root) as stage:
            temp=Path(stage)/INSTALLER
            temp.write_bytes(blob)
            os.replace(temp,root/name)
        for old in root.glob("v*-*.exe"):
            if old.name!=name and re.fullmatch(r"v[0-9.]+-[0-9a-f]{64}\.exe",old.name):
                try:old.unlink()
                except OSError:pass
        return dict(result,download="/api/files/updates/"+name,sha256=digest)
    finally:
        _lock.release()


def download(folder,name):
    match=re.fullmatch(r"(v[0-9.]+)-([0-9a-f]{64})\.exe",name)
    file=Path(folder)/"updates"/name
    if not match or not file.is_file() or file.is_symlink() or file.stat().st_size>MAX_BYTES:
        raise ConfigError("更新文件不存在，请重新检查更新。")
    if version(match[1])<=version(VERSION) or hashlib.sha256(file.read_bytes()).hexdigest()!=match[2]:
        raise ConfigError("文件已变化，请重新下载。")
    return file,[("Content-Disposition",'attachment; filename="ZhongYuHub-Setup-'+TARGET+'-'+match[1]+'.exe"')]
