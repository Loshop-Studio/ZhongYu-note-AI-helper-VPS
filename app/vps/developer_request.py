"""Read and import local grants without collecting credentials or contacting the server."""
import json
import os
from pathlib import Path
import re
import secrets
from typing import NamedTuple

from . import edition, registry
from .settings import atomic_json, configuration_lock, has_credentials


class Target(NamedTuple):
    label: str
    folder: Path
    personal: bool = False


class Status(NamedTuple):
    code: str
    signed: bool
    enabled: bool
    hint: str


def personal_dir():
    root = Path(os.environ.get("ZY_DATA_DIR") or Path.home() / ".zhongyu-ai")
    active = root / "student-active.json"
    if not has_credentials(root) and active.is_file():
        key = json.loads(active.read_text("utf-8"))["workspace"]
        if key != "original":
            if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{64}", key):
                raise ValueError("当前个人版账号目录无效。")
            previous = root / "student-users" / key
            if has_credentials(previous):
                return previous
    return root


def hub_targets(root):
    root = Path(root)
    accounts = json.loads((root / "accounts.json").read_text("utf-8-sig"))
    if not isinstance(accounts, dict):
        raise ValueError("一体机账号列表格式无效。")
    users = (root / "users").resolve()
    result = []
    for key, row in accounts.items():
        if (not re.fullmatch("[a-f0-9]{32}", key) or not isinstance(row, dict)
                or row.get("archived") or not isinstance(row.get("name"), str)):
            continue
        folder = (users / key).resolve()
        if folder.parent == users and folder.name == key and folder.is_dir():
            result.append(Target("一体机  ·  {}  ({})".format(row["name"], key[:6]), folder))
    return result


def discover():
    targets, warnings = [], []
    try:
        targets.append(Target("Windows 个人版", personal_dir(), True))
    except (OSError, ValueError, KeyError, TypeError):
        warnings.append("无法读取个人版的当前账号。")
    root = Path(os.environ.get("ZY_HUB_DIR") or
                Path(os.environ.get("ProgramData", "C:/ProgramData")) / "ZhongYuHub" / "data")
    try:
        if not os.environ.get("ZY_HUB_DIR"):
            try:
                root.stat()
            except FileNotFoundError:
                root = Path.home() / ".zhongyu-hub"
        if (root / "accounts.json").is_file():
            targets.extend(hub_targets(root))
    except (OSError, ValueError):
        warnings.append("一体机数据受限或不可读，请联系设备管理员。")
    return targets, " ".join(warnings)


def manual_targets(path):
    folder = Path(path).resolve(strict=True)
    if (folder / "accounts.json").is_file():
        rows = hub_targets(folder)
        if not rows:
            raise ValueError("此一体机没有可选的在用账号。")
        return rows
    if folder.parent.name == "users" and (folder.parent.parent / "accounts.json").is_file():
        for target in hub_targets(folder.parent.parent):
            if target.folder == folder:
                return [target]
        raise ValueError("此账号未登记或已归档。")
    if not any((folder / name).is_file() for name in (
            "edition.json", "worker.sqlite3", "ai_config.json", "zy_credentials.json", "student-link.json")):
        raise ValueError("请选择助手数据目录，其中应有 edition.json、ai_config.json 或 worker.sqlite3。")
    return [Target("指定目录  ·  " + folder.name, folder)]


def read_grant(folder):
    path = folder / "edition.json"
    try:
        with path.open("rb") as stream:
            raw = stream.read(16385)
    except FileNotFoundError:
        return {}
    try:
        if len(raw) > 16384:
            raise ValueError()
        obj = json.loads(raw.decode("utf-8-sig"))
        edition.message(obj["code"])
        if "signature" in obj and not edition.valid(obj["code"], obj["signature"]):
            raise ValueError()
        return obj
    except (ValueError, KeyError, TypeError):
        raise ValueError("原授权文件损坏或签名不匹配，已保留原文件。请检查数据目录。") from None


def status(target):
    folder = target.folder
    if not target.personal and not folder.is_dir():
        raise ValueError("账号目录已移动，请重新选择。")
    grant = read_grant(folder)
    signed = bool(grant.get("signature"))
    enabled = edition.developer(folder)
    policy = registry.verified(folder)
    if policy.get("banned"):
        hint = "此账号已被停用，解锁码不能解除封禁。"
    elif enabled:
        hint = "开发版已生效。刷新助手设置即可查看。"
    elif signed:
        hint = "解锁码已保存，当前仍是分发版。请联系管理员核对账号版本。"
    elif not grant:
        hint = "本机还没有申请码。请确认目标后生成。"
    else:
        hint = "请将申请码发给分发者，收到解锁码后在下方导入。"
    return Status(grant.get("code", ""), signed, enabled, hint)


def apply(target, expected="", signature=None):
    folder = target.folder
    if target.personal:
        if folder != personal_dir():
            raise ValueError("当前账号已变化，请刷新。")
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not folder.is_dir():
        raise ValueError("原目录不存在，请重新选择。")
    if target.label.startswith("一体机") and target not in hub_targets(folder.parent.parent):
        raise ValueError("一体机账号已变化，请刷新后重试。")
    with configuration_lock(folder):
        obj = read_grant(folder)
        if signature is None:
            if not obj:
                obj = {"code": "ZY1-" + secrets.token_hex(16)}
                atomic_json(folder / "edition.json", obj)
        else:
            if not expected or obj.get("code") != expected:
                raise ValueError("本机申请码已变化，请刷新后重新核对。")
            if "signature" in obj:
                raise ValueError("已有有效授权，不会覆盖。请刷新状态。")
            signature = "".join(signature.split()).lower()
            if not re.fullmatch("[0-9a-f]{128}", signature):
                raise ValueError("解锁码应为 128 位十六进制字符，请完整粘贴。")
            if not edition.valid(expected, signature):
                raise ValueError("解锁码与当前申请不匹配，请核对账号和申请码。")
            atomic_json(folder / "edition.json", dict(obj, signature=signature))
            if not edition.offline(folder):
                raise ValueError("保存后验证失败，请检查文件权限并刷新。")
    return status(target)
