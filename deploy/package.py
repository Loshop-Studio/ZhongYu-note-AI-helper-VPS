"""Build a source deployment archive from an explicit allowlist (never local credentials)."""
import hashlib
from pathlib import Path
import tarfile

root = Path(__file__).resolve().parents[1]
files = [root / name for name in (
    "LICENSE", "README.md", "tests/test_features.py", "tests/test_protocols.py", "tests/test_registry.py", "tests/test_transfer.py", "docs/images/auto-image.png", "docs/images/hub-backup.png", "docs/images/functions.png", "docs/images/refraction.png", "docs/images/formulas.png", "docs/images/connect.png", "README_VPS.md", "requirements-vps.txt", "Dockerfile", "compose.yml",
    ".dockerignore", ".gitattributes", "app/ai_worker.py", "app/zy_client.py", "app/zy_upload.py",
    "deploy/install.sh", "deploy/setup.py", "deploy/zhongyu-ai.service", "deploy/package.py", "tests/test_vps.py", "tests/test_history.py",
    "app/admin_server.py", "deploy/zhongyu-admin.service", "tests/test_admin.py", "tests/test_installer.py",
)]
files += sorted((root / "app/vps").glob("*.py"))
files += sorted(p for p in (root / 'app/admin_static').iterdir() if p.is_file())
files += sorted(p for p in (root / "ZhongYuToolBox_Rev/public/example").rglob("*") if p.is_file())
out = root / "artifacts/zhongyu-ai-vps.tar.gz"
out.parent.mkdir(exist_ok=True)
with tarfile.open(out, "w:gz") as archive:
    for path in files:
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError("Only regular project files can be packaged")
        info = archive.gettarinfo(str(path), arcname=path.relative_to(root).as_posix())
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        info.mode = 0o644
        # Git on Windows may leave CRLF in source despite eol attributes until staging.
        if path.suffix in (".py", ".sh", ".service", ".yml", ".txt", ".md", ".html", ".js", ".css") or path.name in ("Dockerfile", ".dockerignore", ".gitattributes"):
            import io
            content = path.read_bytes().replace(b"\r\n", b"\n")
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
        else:
            with path.open("rb") as stream:
                archive.addfile(info, stream)
digest = hashlib.sha256(out.read_bytes()).hexdigest()
out.with_suffix(out.suffix + ".sha256").write_text(digest + "  " + out.name + "\n", encoding="utf-8")
print(f"{out}\nsha256={digest}\nfiles={len(files)} bytes={out.stat().st_size}")
