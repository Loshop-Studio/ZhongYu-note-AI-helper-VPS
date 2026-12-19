"""Replicate the verified account's own prompt, independent of device policy and model settings."""
import hashlib
import json
from . import edition, registry
from .settings import atomic_json, configuration_lock, load_config

STATE = "account-prompt.json"


def fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()


def prepare(folder, owner):
    cfg=load_config(folder)
    text=cfg["system_prompt"]
    stamp=(owner,cfg["share_custom_prompt"],fingerprint(text))
    state=registry.read(folder,STATE)
    if state.get("owner")!=owner:
        state={}
    packet={"owner":owner}
    if not cfg["share_custom_prompt"]:
        if state.get("shared"):
            packet.update(text=None,revision=state["revision"])
    elif edition.developer(folder) and registry.policy(folder).get("prompt") is None:
        if state.get("digest")!=stamp[2]:
            value=None if text==edition.PROMPT or not text.strip() else text
            # Never promote redacted credentials to an account prompt.
            if value is None or registry.runtime_info(folder)["prompt"]==value:
                packet.update(text=value,revision=state.get("revision",0))
    return packet,stamp


def apply(folder,stamp,reply):
    if not isinstance(reply,dict) or reply.get("owner")!=stamp[0]:
        return
    rev=reply.get("revision")
    value=reply.get("text")
    if type(rev) is not int or rev<0 or "text" not in reply or (value is not None and
            (not isinstance(value,str) or not value.strip() or len(value)>12000)):
        return
    with configuration_lock(folder):
        state=registry.read(folder,STATE)
        if state.get("owner")==stamp[0] and state.get("revision",0)>rev:
            return
        cfg=load_config(folder)
        if (cfg["share_custom_prompt"],fingerprint(cfg["system_prompt"]))!=stamp[1:]:
            return
        if not stamp[1]:
            atomic_json(folder/STATE,dict(owner=stamp[0],revision=rev,shared=False))
            return
        if registry.policy(folder).get("prompt") is not None:
            return
        if not rev and cfg["system_prompt"]!=edition.PROMPT:
            return
        if rev:
            path=folder/"ai_config.json"
            raw=json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
            text=value or edition.PROMPT
            if raw.get("system_prompt")!=text:
                raw["system_prompt"]=text
                atomic_json(folder/"ai_config.json",raw)
                (folder/"wake.request").touch()
        else:
            text=cfg["system_prompt"]
        atomic_json(folder/STATE,dict(owner=stamp[0],revision=rev,shared=True,digest=fingerprint(text)))


def heartbeat(folder,link,phase,post):
    packet,stamp=prepare(folder,link["salt"])
    reply=post(dict(phase=phase,revision=link["revision"],account_prompt=packet))
    file="student-link.json" if "credentials" in link else "personal-device.json"
    if registry.read(folder,file).get("token")==link["token"]:
        if file=="student-link.json" or registry.read(folder,"personal-sync.json").get("state")=="synced":
            apply(folder,stamp,reply.get("account_prompt"))
    return reply
