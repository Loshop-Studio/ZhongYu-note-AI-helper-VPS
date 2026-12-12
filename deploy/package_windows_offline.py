"""Package the signed personal and classroom installers for offline distribution."""
import argparse
import hashlib
from pathlib import Path
import sys
import tempfile
import zipfile

from Crypto.Signature import eddsa

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from vps.edition import PUBLIC
from vps.upgrade import VERSION, setup_message


def package(directory, target):
    verifier = eddsa.new(eddsa.import_public_key(bytes.fromhex(PUBLIC)), "rfc8032")
    files = {}
    for edition in ("AI", "Hub"):
        name = f"ZhongYu{edition}-Setup-{target}.exe"
        binary = (directory / name).read_bytes()
        signature = (directory / (name + ".sig")).read_bytes()
        digest = hashlib.sha256(binary).hexdigest()
        message = (setup_message(VERSION, binary) if edition == "AI" else
                   f"zhongyu-hub:{name}:{VERSION}:{digest}".encode())
        verifier.verify(message, bytes.fromhex(signature.decode("ascii")))
        files[name] = binary
        files[name + ".sig"] = signature

    instructions = (f"中育云笔记 AI 助手 {VERSION} · {target}\n\n"
                    f"个人电脑请双击 ZhongYuAI-Setup-{target}.exe。\n"
                    f"教室一体机请双击 ZhongYuHub-Setup-{target}.exe。\n"
                    "只需安装一种。安装已内置运行时；登录、模型调用和平板同步需要联网。\n\n")
    windows_guide = (ROOT / "README_WINDOWS.md").read_text(encoding="utf-8")
    files["START-HERE.txt"] = (instructions + windows_guide).replace("\n", "\r\n").encode("utf-8-sig")
    files["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    files["SHA256SUMS.txt"] = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in files.items()
    ).encode("ascii")

    output = directory / f"ZhongYu-Offline-{target}.zip"
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        staged = Path(temp) / output.name
        with zipfile.ZipFile(staged, "w") as archive:
            for name, data in files.items():
                archive.writestr(zipfile.ZipInfo(name), data)
        staged.replace(output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="release directory with four signed installers")
    args = parser.parse_args()
    for variant in ("x64", "Win7-x86"):
        print(package(args.directory, variant))
