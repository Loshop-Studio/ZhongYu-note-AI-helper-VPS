"""Only managed user installs can run the bundled transactional upgrader."""
import json
import sys
import hashlib
import tempfile
import os
from pathlib import Path
import re
import subprocess
from urllib.request import urlopen

from .settings import ConfigError

REPO = "nickfox395/ZhongYu-note-AI-helper-VPS"
ROOT = Path(__file__).resolve().parents[2]
UNIT = "zhongyu-online-upgrade"


VERSION = "v2.7.3"
SETUP = "ZhongYuAI-Setup-Win7-x86.exe" if sys.maxsize<2**32 else "ZhongYuAI-Setup-x64.exe"


def setup_message(tag, blob):
    return ("zhongyu-windows:" + tag + ":" + hashlib.sha256(blob).hexdigest()).encode()


def windows(target):
    from Crypto.Signature import eddsa
    from .edition import PUBLIC
    try:
        with urlopen(f"https://api.github.com/repos/{REPO}/releases/latest", timeout=10) as res:
            tag = json.load(res)["tag_name"]
        if not re.fullmatch(r"v[0-9]+[.][0-9]+[.][0-9]+", tag):
            raise ValueError()
        if tuple(map(int,tag[1:].split("."))) <= tuple(map(int,VERSION[1:].split("."))):
            tag = VERSION
        if target is not None:
            if target != tag or tag == VERSION:
                raise ValueError()
            url = f"https://github.com/{REPO}/releases/download/{tag}/{SETUP}"
            with urlopen(url + ".sig", timeout=15) as res:
                sig = bytes.fromhex(res.read(256).decode("ascii").strip())
            with urlopen(url, timeout=60) as res:
                blob = res.read(100*1024*1024)
            verifier = eddsa.new(eddsa.import_public_key(bytes.fromhex(PUBLIC)), "rfc8032")
            verifier.verify(setup_message(tag, blob), sig)
            path = Path(tempfile.mkdtemp(prefix="zy-update-")) / SETUP
            path.write_bytes(blob)
            subprocess.Popen([str(path), "/DIR=" + str(Path(sys.executable).parent)])
        return dict(current=VERSION, latest=tag, status="windows")
    except (OSError, ValueError, KeyError):
        raise ConfigError("安装包下载或签名验证失败，请重新检查版本。") from None


def run(data, target=None):
    if os.name == "nt" and getattr(sys, "frozen", False):
        return windows(target)
    current = Path.home() / ".local/opt/zhongyu-ai/current"
    if (os.name != "posix" or not current.is_symlink() or current.resolve() != ROOT
            or Path(data) != Path.home() / ".local/share/zhongyu-ai"
            or not (ROOT / "install.sh").is_file()):
        raise ConfigError("在线升级仅适用于安装脚本管理的 Linux 用户服务。其他部署请更新程序并保留数据目录。")
    try:
        revision = (ROOT / "revision").read_text().strip()
        with urlopen("https://api.github.com/repos/" + REPO + "/commits/main", timeout=10) as res:
            sha = json.load(res)["sha"]
        if not re.fullmatch("[0-9a-f]{40}", sha):
            raise ValueError()
        with urlopen(f"https://raw.githubusercontent.com/{REPO}/{sha}/app/vps/upgrade.py", timeout=10):
            pass
        status = subprocess.run(["systemctl","--user","is-active", UNIT], capture_output=True,
                                text=True, timeout=5).stdout.strip()
        if target is not None:
            if target != sha or sha == revision or status in ("active","activating"):
                raise ConfigError("版本已变化、已安装或升级正在进行，请重新检查。")
            subprocess.run(["systemd-run","--user","--unit=" + UNIT, "--property=UMask=0077",
                            "/bin/bash", str(ROOT / "install.sh"), "--mode", "user",
                            "--repo", REPO, "--ref", sha, "--non-interactive"],
                           check=True, timeout=10, capture_output=True)
            status = "active"
        return dict(current=revision, latest=sha, status=status)
    except (OSError, subprocess.SubprocessError, KeyError):
        raise ConfigError("检查 GitHub 主分支或启动升级失败，请查看用户服务日志。") from None
