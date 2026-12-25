"""Validated settings and private, atomic configuration writes."""
import json
import os
import contextlib
import hashlib
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from .clock import ZoneInfo, ZoneInfoNotFoundError


from . import edition
from .catalog import PROVIDERS

DEFAULTS = {
    "provider": "deepseek",
    "page_vision": True,
    "reply_images": False,
    "auto_images": False,
    "image_hosts": "upload.wikimedia.org",
    "worker_enabled": True,
    "timezone": "Asia/Shanghai",
    "control_dir": "",
    "control_subdir": "AI助手",
    "work_dir": "0",
    "create_folder": True,
    "ignore_existing_on_first_run": True,
    "poll_interval_seconds": 15,
    "max_jobs_per_poll": 5,
    "max_attempts": 3,
    "max_ai_requests_per_day": 200,
    "daily_use_limit": 10,
    "max_tokens": 4000,
    "thinking": "off",
    "web_search": True,
    "notebook_mode": True,
    "model": "deepseek-flash",
    "deepseek_base_url": "https://api.deepseek.com",
    "request_timeout_seconds": 120,
    "history_turns": 8,
    "history_chars": 12000,
    "max_images": 3,
    "font_regular": "",
    "font_bold": "",
    "font_symbols": "",
    "system_prompt": edition.PROMPT,
    "share_custom_prompt": True,

}


class ConfigError(ValueError):
    pass


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def config_revision(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@contextlib.contextmanager
def configuration_lock(data_dir):
    from . import locks as fcntl
    with (Path(data_dir) / 'configuration.lock').open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextlib.contextmanager
def credentials_lock(data_dir, exclusive=False, blocking=True):
    from . import locks as fcntl
    with (Path(data_dir) / 'credentials.lock').open('a+') as lock:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(lock, mode | (0 if blocking else fcntl.LOCK_NB))
        yield


def update_config(data_dir, changes, revision=None):
    with configuration_lock(data_dir):
        config = load_config(data_dir)
        if revision is not None and revision != config_revision(config):
            raise ConfigError('配置已被其他操作修改，请刷新后再保存')
        if set(changes) - set(DEFAULTS):
            raise ConfigError('包含未知配置字段')
        from .registry import policy
        remote=policy(data_dir)
        for key,field in (("daily_use_limit","quota"),("system_prompt","prompt")):
            if remote.get(field) is not None and key in changes and changes[key]!=remote[field]:
                raise ConfigError("该设置由管理员指定")
        if not edition.developer(data_dir) and any(k in changes and changes[k] != config[k] for k in edition.FIXED):
            raise ConfigError("分发版固定每日 10 次、北京时间及高中答疑规则")
        config.update(changes)
        validate(config)
        save_config(data_dir, config)
        return config


def save_config(data_dir, config):
    path = Path(data_dir) / 'ai_config.json'
    stored = dict(config)
    if student_link(data_dir) and (Path(data_dir)/"zy_credentials.json").exists():
        previous=json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
        for key in ("provider","deepseek_base_url","model"):
            stored[key]=previous.get(key,DEFAULTS[key])
    if path.exists() and not edition.developer(data_dir):
        previous = json.loads(path.read_text(encoding="utf-8-sig"))
        stored.update({k: previous[k] for k in edition.FIXED if k in previous})
    from .registry import policy
    remote=policy(data_dir)
    for key,field in (("system_prompt","prompt"),("daily_use_limit","quota")):
        if remote.get(field) is not None:
            previous=json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
            stored[key]=previous.get(key,DEFAULTS[key])
    if remote.get("banned"):
        previous=json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
        stored["worker_enabled"]=previous.get("worker_enabled",True)
    atomic_json(path, stored)


def validate_url(value, field):
    parts = urlsplit(str(value))
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password:
        raise ConfigError(field + " 必须是 http(s) 服务地址，不能包含账号密码")
    if parts.query or parts.fragment:
        raise ConfigError(field + " 不能包含查询参数或片段")


def validate(config):
    if not isinstance(config["provider"], str) or config["provider"] not in PROVIDERS:
        raise ConfigError("未知模型厂商")
    if any(type(config[k]) is not bool for k in ("page_vision","reply_images","auto_images")):
        raise ConfigError("图片选项无效")
    limits = {
        "poll_interval_seconds": (15, 3600), "max_jobs_per_poll": (1, 20),
        "max_attempts": (1, 10), "max_ai_requests_per_day": (1, 10000),
        "daily_use_limit": (1, 10000),
        "max_tokens": (200, 8192), "request_timeout_seconds": (10, 300),
        "history_turns": (0, 20), "history_chars": (1000, 30000),
        "max_images": (1, 3),
    }
    for key, (low, high) in limits.items():
        value = config[key]
        if type(value) is not int or not low <= value <= high:
            raise ConfigError(f"{key} 必须为 {low}～{high} 的整数")
    for key in ("create_folder", "ignore_existing_on_first_run", "web_search", "notebook_mode", "worker_enabled", "share_custom_prompt"):
        if type(config[key]) is not bool:
            raise ConfigError(key + " 必须为 true 或 false")
    if config["thinking"] not in ("off", "low", "high", "max"):
        raise ConfigError("thinking 必须为 off、low、high 或 max")
    for key in ("control_dir", "work_dir", "control_subdir", "model", "system_prompt",
                "timezone", "font_regular", "font_bold", "font_symbols", "image_hosts"):
        if not isinstance(config[key], str):
            raise ConfigError(key + " 必须为字符串")
        if len(config[key]) > (12000 if key == 'system_prompt' else 2048):
            raise ConfigError(key + ' 过长')
    if config["control_dir"].strip() == "0":
        raise ConfigError("control_dir 不能是根目录 0，请使用专用子文件夹")
    if not config["control_subdir"].strip() or not config["model"].strip():
        raise ConfigError("文件夹名和模型名不能为空")
    validate_url(config["deepseek_base_url"], "deepseek_base_url")
    try:
        ZoneInfo(config["timezone"])
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError("timezone 无效或未安装 tzdata") from None
    return config


def student_link(data_dir):
    path=Path(data_dir)/"student-link.json"
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except FileNotFoundError:
        return {}


def has_credentials(data_dir):
    return any((Path(data_dir)/name).is_file() for name in ("student-link.json","zy_credentials.json"))


def load_config(data_dir):
    path = Path(data_dir) / "ai_config.json"
    config = dict(DEFAULTS)
    if path.exists():
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(value, dict):
                raise ValueError()
            unknown = set(value) - set(DEFAULTS)
            if unknown:
                raise ConfigError("未知配置字段：" + ", ".join(sorted(unknown)))
            if "daily_use_limit" not in value:
                config["daily_use_limit"] = 6  # Historical pre-limit developer settings
            # A legacy private prompt has no recorded choice. Preserve its visibility.
            if "share_custom_prompt" not in value and value.get("system_prompt",edition.PROMPT)!=edition.PROMPT:
                config["share_custom_prompt"] = False
            config.update(value)
        except (json.JSONDecodeError, UnicodeError, ValueError) as exc:
            if isinstance(exc, ConfigError):
                raise
            raise ConfigError("ai_config.json 不是有效的 JSON 对象") from None
    link=student_link(data_dir)
    if link:
        model=link["model"]
        config.update(provider=model["provider"],model=model["model"],deepseek_base_url=model["base"])
        if link.get("needs_login"):
            config["worker_enabled"]=False
    if not edition.developer(data_dir):
        config.update(edition.FIXED)
    from .registry import policy
    remote=policy(data_dir)
    if remote.get("quota") is not None:config["daily_use_limit"]=remote["quota"]
    if remote.get("prompt") is not None:config["system_prompt"]=remote["prompt"]
    if remote.get("banned"):config["worker_enabled"]=False
    return validate(config)


def load_credentials(data_dir):
    link=student_link(data_dir)
    if link:
        return dict(link["credentials"])
    path = Path(data_dir) / "zy_credentials.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError()
    except (OSError, ValueError):
        raise ConfigError("缺少有效的 zy_credentials.json；请运行 --configure") from None
    for key in ("userName", "password", "apiBase"):
        if not isinstance(value.get(key), str) or not value[key].strip() or "你的" in value[key] or "你们" in value[key]:
            raise ConfigError("云笔记配置未完成：" + key)
    validate_url(value["apiBase"], "apiBase")
    return value


def load_key(data_dir, allow_environment=True):
    link=student_link(data_dir)
    if link:
        from .student_client import model_key
        return model_key(link)
    value = os.environ.get("DEEPSEEK_API_KEY", "").strip() if allow_environment else ""
    if not value:
        try:
            value = (Path(data_dir) / "deepseek_key.txt").read_text(encoding="utf-8-sig").strip()
        except OSError:
            pass
    binding = Path(data_dir) / "model_key_binding.json"
    if binding.exists():
        pair = json.loads(binding.read_text(encoding="utf-8"))
        if (load_config(data_dir)["deepseek_base_url"].rstrip("/") != pair["base"] or
                hashlib.sha256(value.encode()).hexdigest() != pair["digest"]):
            raise ConfigError("模型地址与密钥不匹配，请在后台重新保存")
    if len(value) < 20 or any(c.isspace() for c in value) or value.upper() in ("REPLACE_ME", "PASTE_HERE"):
        raise ConfigError("请在管理台填写有效的模型 API 密钥")
    return value
