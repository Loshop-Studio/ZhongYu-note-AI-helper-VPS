#!/usr/bin/env python3
"""Linux VPS entry point. Only explicitly chosen --once/daemon modes access the account."""
import argparse
import getpass
import json
import logging
import os
from pathlib import Path
import shutil
import signal
import sys
import threading
import time
import datetime as datetime_module

from vps.settings import DEFAULTS, ConfigError, atomic_json, load_config, load_credentials, load_key, validate_url, has_credentials
from vps.state import AlreadyRunning, Store, instance_lock


def configure(data_dir):
    """User enters secrets locally; no credentials are sent through chat or written to logs."""
    address = input("中育服务器地址（https://...）：").strip().rstrip("/")
    validate_url(address, "apiBase")
    username = input("中育账号：").strip()
    password = getpass.getpass("中育密码（不回显）：")
    key = getpass.getpass("DeepSeek API 密钥（不回显）：").strip()
    if not username or not password or len(key) < 20 or any(c.isspace() for c in key):
        raise ConfigError("配置未完成，没有写入凭据")
    atomic_json(data_dir / "zy_credentials.json", {"apiBase": address, "userName": username, "password": password})
    key_path = data_dir / "deepseek_key.txt"
    with key_path.open("w", encoding="utf-8") as stream:
        os.chmod(key_path, 0o600)
        stream.write(key + "\n")
    if not (data_dir / "ai_config.json").exists():
        atomic_json(data_dir / "ai_config.json", DEFAULTS)
    print("已保存本地配置。下一步运行 --check；尚未连接账号或调用模型。")


def check(data_dir, config):
    from vps.render import Renderer
    from vps.worker import apply_timezone
    import zy_upload
    ready = has_credentials(data_dir)
    if ready:
        load_credentials(data_dir)
        load_key(data_dir)
    apply_timezone(config)
    renderer = Renderer(config)
    templates = zy_upload.load_templates()
    print(json.dumps({"config": "ok", "credentials": "present (not authenticated)" if ready else "pending",
                      "api_key": "present (not authenticated)" if ready else "pending", "templates": len(templates),
                      "font": renderer.font_path, "timezone": config["timezone"],
                      "network_calls": 0}, ensure_ascii=False, indent=2))


def clean_scratch(data_dir):
    scratch = data_dir / "tmp"
    if not scratch.exists() or scratch.is_symlink():
        return
    for path in scratch.glob("render-*"):
        if path.is_dir() and not path.is_symlink() and path.resolve().parent == scratch.resolve():
            shutil.rmtree(path)


def main(argv=None, parent_stop=None, *, classroom=False):
    import sys
    if "--cloud-archive" in (argv if argv is not None else sys.argv):
        from vps.account_archive import dispatch
        return dispatch(argv if argv is not None else sys.argv)
    parser = argparse.ArgumentParser(description="中育云笔记 AI 助手（Linux VPS，无桌面控制）")
    parser.add_argument("--data-dir", default=os.environ.get("ZY_DATA_DIR", "~/.local/share/zhongyu-ai"))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--worker-child",action="store_true",help=argparse.SUPPRESS)
    modes.add_argument("--configure", action="store_true", help="本地交互填写账号和密钥，不联网")
    modes.add_argument("--check", action="store_true", help="离线检查配置、字体和模板，不联网")
    modes.add_argument("--once", action="store_true", help="真实读取并处理一轮（会调用模型和上传回复）")
    modes.add_argument("--status", action="store_true", help="只读查看本地任务统计")
    modes.add_argument("--list-sessions", action="store_true", help="离线列出前 10 个会话")
    modes.add_argument("--search-history", metavar="KEYWORD", help="离线检索历史，不调用模型")
    modes.add_argument("--show-history", type=int, metavar="ID", help="离线查看一轮历史")
    modes.add_argument("--export-session", type=int, metavar="ID", help="离线导出会话为 Markdown 和 JSON")
    modes.add_argument("--backup", action="store_true", help="使用 SQLite 在线备份接口生成手动备份")
    modes.add_argument("--render-demo", metavar="DIRECTORY", help="只生成中文长文分页样例，不联网")
    args = parser.parse_args(argv)
    os.umask(0o077)
    data_dir = Path(args.data_dir).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.environ["ZY_DATA_DIR"] = str(data_dir)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    try:
        if args.worker_child:
            from vps.student_supervisor import parent_stop as watch_parent
            parent_stop=watch_parent()
        elif parent_stop is None and not any(value for key,value in vars(args).items() if key!="data_dir"):
            from vps.student_supervisor import run
            return run(data_dir)
        config = load_config(data_dir)
        if args.render_demo:
            from vps.render import Renderer
            renderer = Renderer(config)
            target = Path(args.render_demo).resolve()
            target.mkdir(parents=True, exist_ok=True)
            text = "中文与数学符号验证：α β ∑ √ ∫ ∞ ⇒ ≤ ≥ x² H₂O\n\n" + "\n".join(
                f"第 {i} 步：这是用于验证自动分页的长回答。每一行都应完整保留，不能缩成难以阅读的小字。"
                for i in range(1, 66))
            pages = renderer.paginate(text)
            for number, lines in enumerate(pages, 1):
                renderer.render(lines, target / f"page-{number:02d}.png", number, len(pages))
            print(f"已生成 {len(pages)} 页；未联网：{target}")
            return 0
        if args.status:
            import sqlite3
            path = data_dir / "worker.sqlite3"
            if not path.exists():
                print("尚无运行记录。")
                return 0
            with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
                print(json.dumps({"jobs": dict(db.execute("SELECT status,count(*) FROM jobs GROUP BY status")),
                                  "last_poll": db.execute("SELECT value FROM meta WHERE key='last_poll'").fetchone(),
                                  "daily_requests": list(db.execute("SELECT * FROM budget ORDER BY day DESC LIMIT 7"))},
                                 ensure_ascii=False, indent=2))
            return 0
        if args.list_sessions or args.search_history is not None or args.show_history is not None or args.export_session is not None or args.backup:
            from vps.archive import backup_database
            import datetime as dt
            store = Store(data_dir / 'worker.sqlite3', readonly=True)
            try:
                if args.list_sessions:
                    result = [dict(r) for r in store.sessions()]
                elif args.search_history is not None:
                    result = [dict(r) for r in store.search_history(args.search_history)]
                elif args.show_history is not None:
                    result = dict(store.get_exchange(args.show_history))
                elif args.export_session is not None:
                    result = {'directory': str(store.export_session(args.export_session, data_dir))}
                else:
                    name = dt.datetime.now(dt.timezone.utc).strftime('manual-%Y%m%dT%H%M%S%fZ.sqlite3')
                    result = {'backup': str(backup_database(store.db, data_dir / 'backups' / name))}
                print(json.dumps(result, ensure_ascii=False, indent=2))
            finally:
                store.close()
            return 0
        with instance_lock(data_dir):
            if args.configure:
                configure(data_dir)
                return 0
            if args.check:
                check(data_dir, config)
                return 0
            from vps.worker import Worker, error_code
            stop = parent_stop or threading.Event()
            for sig in (signal.SIGTERM, signal.SIGINT):
                signal.signal(sig, lambda *_: stop.set())
            clean_scratch(data_dir)
            store = Store(data_dir / "worker.sqlite3")
            try:
                worker = Worker(data_dir, store, stop)
                from vps import registry, edition
                threading.Thread(target=registry.pulse,args=(data_dir,stop,classroom),daemon=True).start()
                from vps.student_device import presence
                reporter=threading.Thread(target=presence,args=(data_dir,stop),daemon=True)
                if not args.once:
                    reporter.start()
                while not stop.is_set():
                    if not edition.offline(data_dir) and not registry.verified(data_dir):
                        store.set_meta('worker_phase','paused')
                        store.set_meta('last_error','')
                        store.set_meta('cycle_finished',datetime_module.datetime.now(datetime_module.timezone.utc).isoformat())
                        if args.once:
                            return 1
                        stop.wait(5)
                        continue
                    started = time.monotonic()
                    failed = False
                    cycle_error = ''
                    store.set_meta('cycle_started', datetime_module.datetime.now(datetime_module.timezone.utc).isoformat())
                    store.set_meta('worker_phase', 'processing')
                    try:
                        failed = worker.cycle() is False
                    except ConfigError as exc:
                        logging.error("configuration_error: %s", exc)
                        cycle_error = 'configuration_error'
                        failed = True
                    except Exception as exc:
                        logging.error("poll_failed code=%s", error_code(exc))
                        cycle_error = error_code(exc)
                        failed = True
                    try:
                        store.daily_backup(data_dir, worker.day())
                    except Exception as exc:
                        logging.error("backup_failed code=%s", error_code(exc))
                        cycle_error = 'backup_failed'
                        failed = True
                    store.set_meta('cycle_finished', datetime_module.datetime.now(datetime_module.timezone.utc).isoformat())
                    store.set_meta('worker_phase', 'error' if failed else ('idle' if worker.config['worker_enabled'] else 'paused'))
                    store.set_meta('last_error', cycle_error or ('delivery_deferred' if failed else ''))
                    if args.once:
                        return 1 if failed else 0
                    watches = [data_dir / 'ai_config.json', data_dir / 'wake.request']
                    def revision():
                        return tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in watches)
                    observed = revision()
                    interval = worker.config['poll_interval_seconds']
                    deadline = time.monotonic() + interval if failed else max(started + interval, time.monotonic() + 2)
                    while not stop.is_set() and time.monotonic() < deadline:
                        stop.wait(min(2, max(0, deadline - time.monotonic())))
                        if revision() != observed:
                            break
            finally:
                stop.set()
                if 'reporter' in locals() and reporter.is_alive():
                    reporter.join(timeout=5)
                store.close()
            return 0
    except (ConfigError, AlreadyRunning) as exc:
        logging.error("%s", exc)
        return 2
    except Exception as exc:
        # Avoid printing URLs/response bodies that may contain tokens or user content.
        logging.error("startup_failed code=%s", type(exc).__name__)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
