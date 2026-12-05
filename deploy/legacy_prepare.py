"""Run only inside a dedicated Win32 Python 3.8 build environment."""
from pathlib import Path
import sys
import sysconfig
assert sys.version_info[:2]==(3,8) and sys.maxsize<2**32
for name in ("latex2mathml","ziamath","ziafont"):
    for file in (Path(sysconfig.get_path("purelib"))/name).rglob("*.py"):
        source=file.read_text("utf-8")
        if "from __future__ import annotations" not in source:
            file.write_text("from __future__ import annotations\n"+source,"utf-8")
