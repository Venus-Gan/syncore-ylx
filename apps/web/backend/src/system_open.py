from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def reveal_directory(path: Path) -> None:
    """Open a directory in the host file manager without a shell."""
    target = str(path)
    if sys.platform == "darwin":
        subprocess.Popen(["open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif sys.platform == "win32":
        os.startfile(target)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
