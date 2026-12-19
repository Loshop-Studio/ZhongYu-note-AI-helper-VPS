"""Publish the personal VPS owner's saved connection without changing its local worker."""
import contextlib
import hashlib
import json
import os
import secrets
import socket
import time
from urllib.parse import urlsplit

from . import registry, student_client as cloud
from .settings import (atomic_json, configuration_lock, credentials_lock, load_config,
                       load_credentials, load_key, student_link)
from .state import Store, account_identity
from .student_device import machine, school_origin


def restore_local_connection(folder):
    """Materialize a legacy root student binding before allowing original-form edits.

    The caller holds credentials.lock. Keep the binding authoritative until all
    local files are ready, so an interrupted conversion can be repeated.
    """
    link = student_link(folder)
    creds = link["credentials"]
    path = folder / "zy_credentials.json"
    if path.exists():
        original = json.loads(path.read_text(encoding="utf-8-sig"))
        if (school_origin(original["apiBase"]), original["userName"]) != (school_origin(creds["apiBase"]), creds["userName"]):
            raise ValueError("现有中育账号与已绑定的账号不同。")
        creds = dict(creds, apiBase=original["apiBase"])
    with configuration_lock(folder):
        write_local_model(folder, link["model"], cloud.model_key(link))
        atomic_json(path, creds)
        (folder / "student-link.json").unlink()


def write_local_model(folder, model, key):
    """Both the credentials and configuration locks are held by the caller."""
    config_path = folder / "ai_config.json"
    conf = json.loads(config_path.read_text(encoding="utf-8-sig")) if config_path.exists() else {}
    conf.update(provider=model["provider"], model=model["model"], deepseek_base_url=model["base"])
    tmp = folder / "deepseek_key.new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf8") as stream:
        stream.write(key + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, folder / "deepseek_key.txt")
    atomic_json(folder / "model_key_binding.json", {"base":model["base"].rstrip("/"), "digest":hashlib.sha256(key.encode()).hexdigest()})
    atomic_json(config_path, conf)


def enqueue(folder,prefer_cloud=False):
    state = dict(request=secrets.token_hex(16), state="pending", attempts=0,prefer_cloud=prefer_cloud)
    with configuration_lock(folder):
        atomic_json(folder / "personal-sync.json", state)
    return state


def authenticate(folder, creds):
    label = ("Windows 个人端" if os.name == "nt" else "VPS") + " · " + socket.gethostname()
    response = cloud.login(creds["apiBase"], creds["userName"], creds["password"],
                           machine(folder), label[:64], True)
    profile = response["profile"]
    if (not profile.get("verified") or profile["username"].casefold() != creds["userName"].casefold()
            or school_origin(profile["school"]) != school_origin(creds["apiBase"])):
        raise ValueError("学生中心确认的学校或账号与本机不一致。")
    return profile,response["token"],label[:64]


def download(folder,creds):
    profile,token,label=authenticate(folder,creds)
    link=cloud.binding(profile,creds["password"],token,label)
    return {k:link[k] for k in ("token","salt","revision","label")},link["model"],cloud.model_key(link)


def publish(folder, creds, fields,prefer_cloud=False):
    profile,token,label=authenticate(folder,creds)
    if prefer_cloud and profile["active"]:
        link=cloud.binding(profile,creds["password"],token,label)
        return dict(token=token,salt=profile["salt"],revision=profile["revision"],label=label,
                    incoming=(link["model"],cloud.model_key(link)))
    saved = cloud.save_model(profile, creds["password"], token, fields)
    item = next((v for v in saved["keys"] if v["provider"] == fields["provider"]), None)
    url = urlsplit(fields["base"])
    expected_base = url._replace(netloc=url.netloc.lower(), path=url.path.rstrip("/")).geturl()
    if (not item or saved["salt"] != profile["salt"] or saved["active"] != fields["provider"]
            or item["model"] != fields["model"] or item["base"] != expected_base
            or cloud.model_key(dict(credentials=creds, model=item, salt=saved["salt"])) != fields["key"]):
        raise ValueError("学生中心回读的模型配置与本机不一致。")
    return dict(token=token, salt=saved["salt"], revision=saved["revision"], label=label[:64])


def publish_pending(folder):
    state = registry.read(folder, "personal-sync.json")
    if state.get("state") != "pending" or state.get("next", 0) > time.time():
        return
    try:
        with credentials_lock(folder):
            if registry.read(folder, "personal-sync.json").get("request") != state["request"]:
                return
            creds = load_credentials(folder)
            with contextlib.closing(Store(folder / "worker.sqlite3", readonly=True)) as store:
                owner = account_identity(creds)
                if store.meta("account") not in (None, "", owner):
                    raise ValueError("会话历史与已保存的中育账号不匹配。")
            conf = load_config(folder)
            fields = dict(provider=conf["provider"], model=conf["model"], base=conf["deepseek_base_url"],
                          key=load_key(folder, allow_environment=False))
        device = publish(folder, creds, fields,state.get("prefer_cloud",False))
        state.update(state="synced", synced=int(time.time()), revision=device["revision"], message="")
    except (ValueError, OSError) as exc:
        attempts = state["attempts"] + 1
        retry = isinstance(exc, cloud.TemporaryError) and attempts < 6
        state.update(state="pending" if retry else "failed", attempts=attempts,
                     next=int(time.time()) + min(3600, 60 * 2**(attempts-1)),
                     message=str(exc) if isinstance(exc, ValueError) else "本机未能读取已保存的连接。")
    with credentials_lock(folder,exclusive=True), configuration_lock(folder):
        if registry.read(folder, "personal-sync.json").get("request") == state["request"]:
            if state["state"] == "synced":
                incoming=device.pop("incoming",None)
                if incoming:
                    write_local_model(folder,*incoming)
                atomic_json(folder / "personal-device.json", device)
                (folder / "wake.request").touch()
            atomic_json(folder / "personal-sync.json", state)


def refresh(folder):
    state = registry.read(folder, "personal-sync.json")
    device = registry.read(folder, "personal-device.json")
    if state.get("state") != "synced" or not device:
        return
    with contextlib.closing(Store(folder / "worker.sqlite3", readonly=True)) as store:
        phase = store.meta("worker_phase")
    if not load_config(folder)["worker_enabled"]:
        phase = "paused"
    if phase not in ("paused", "idle", "processing", "error"):
        phase = "idle"
    try:
        if not device.get("activated"):
            cloud.post(cloud.PORTAL+"activate", {}, device["token"])
        from . import account_prompt
        reply=account_prompt.heartbeat(folder,device,phase,
            lambda body: cloud.post(cloud.PORTAL+"heartbeat",body,device["token"]))
        profile = reply.get("profile")
        if not profile and device.get("activated"):
            return
        with credentials_lock(folder, exclusive=True), configuration_lock(folder):
            if registry.read(folder, "personal-sync.json") != state:
                return
            creds = load_credentials(folder)
            if profile:
                if (not profile.get("verified") or profile["salt"] != device["salt"]
                        or school_origin(profile["school"]) != school_origin(creds["apiBase"])
                        or profile["username"].casefold() != creds["userName"].casefold()):
                    raise ValueError("学生中心返回的中育账号与本机不匹配。")
                binding = cloud.binding(profile, creds["password"], device["token"], device["label"])
                write_local_model(folder, binding["model"], cloud.model_key(binding))
                state.update(revision=profile["revision"], synced=int(time.time()))
                device["revision"] = profile["revision"]
                atomic_json(folder / "personal-sync.json", state)
                (folder / "wake.request").touch()
            atomic_json(folder / "personal-device.json", dict(device, activated=True))
    except cloud.TemporaryError:
        return
    except ValueError as exc:
        with configuration_lock(folder):
            if registry.read(folder, "personal-sync.json") == state:
                atomic_json(folder / "personal-sync.json", dict(state, state="failed", message=str(exc)))
