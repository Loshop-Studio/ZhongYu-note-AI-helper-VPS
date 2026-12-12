"""Local-only Windows edition. No remote desktop functions."""
import os
import sys
import threading
from pathlib import Path
import webbrowser
from waitress import create_server
import ai_worker
from vps.admin import AdminApp
from vps.state import Store
from vps.settings import has_credentials
from vps.student_device import selection


def main():
    if "--worker-child" in sys.argv:
        return ai_worker.main(["--worker-child"])
    if "--cloud-archive" in sys.argv:
        from vps.account_archive import dispatch
        return dispatch(sys.argv)
    data = Path(os.environ.get("ZY_DATA_DIR") or Path.home() / ".zhongyu-ai")
    os.environ["ZY_DATA_DIR"] = str(data)
    if "--check" in sys.argv:
        from Crypto.Signature import eddsa
        from vps.edition import PUBLIC
        eddsa.import_public_key(bytes.fromhex(PUBLIC))
        from vps.rich import formula
        formula(r"\frac{n_{\text{水}}}{n_{\text{空}}}", True)
        return ai_worker.main(["--check"])
    origin = "http://127.0.0.1:18765"
    root = data
    if not has_credentials(root):
        previous = selection(root)
        if has_credentials(previous):
            data = previous
    os.environ["ZY_DATA_DIR"] = str(data)
    app = AdminApp(data, origin)
    if data != root and (root / "admin.sqlite3").is_file():
        app.auth_path = root / "admin.sqlite3"
    if "--reset-access" in sys.argv:
        print(app.setup_link(reset=True))
        return 0
    server = create_server(app, host="127.0.0.1", port=18765, max_request_body_size=65536)
    Store(data / "worker.sqlite3").close()
    threading.Thread(target=server.run, daemon=True).start()
    print("中育学习助手", origin, flush=True)
    if "--background" not in sys.argv:
        with app.auth() as db:
            configured = bool(app.setting(db, "password"))
        webbrowser.open(origin if configured else app.setup_link())
    import ctypes
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    try:
        return ai_worker.main([])
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        server.close()


if __name__ == "__main__":
    raise SystemExit(main())
