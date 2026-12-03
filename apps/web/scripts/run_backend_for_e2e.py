from __future__ import annotations

import os
import sys
from pathlib import Path


BACKEND = Path(__file__).resolve().parents[1] / "backend"
python_dir = BACKEND / ".venv" / ("Scripts" if os.name == "nt" else "bin")
project_python = python_dir / ("python.exe" if os.name == "nt" else "python")
if project_python.exists() and Path(sys.executable).resolve() != project_python.resolve():
    os.execv(str(project_python), [str(project_python), str(Path(__file__).resolve())])
sys.path.insert(0, str(BACKEND / "src"))

import uvicorn  # noqa: E402
from config import Settings  # noqa: E402
from main import create_app  # noqa: E402


os.environ["SYNCore_RUNTIME"] = "fake"
os.environ["SYNCore_DATA_DIR"] = os.environ.get("SYNCore_E2E_DATA_DIR", str(BACKEND / ".e2e-data"))
os.environ["SYNCore_STREAM_DELAY"] = "0.03"
settings = Settings()
uvicorn.run(create_app(settings), host="127.0.0.1", port=8000, log_level="warning")
