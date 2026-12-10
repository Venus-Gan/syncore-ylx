from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


BACKEND = Path(__file__).resolve().parents[1] / "backend"
python_dir = BACKEND / ".venv" / ("Scripts" if os.name == "nt" else "bin")
project_python = python_dir / ("python.exe" if os.name == "nt" else "python")
project_venv = BACKEND / ".venv"
if project_python.exists() and Path(sys.prefix).resolve() != project_venv.resolve():
    os.execv(str(project_python), [str(project_python), str(Path(__file__).resolve())])
sys.path.insert(0, str(BACKEND / "src"))

import uvicorn  # noqa: E402
from config import Settings  # noqa: E402
from contract_gate import initialize_empty_contract  # noqa: E402
from main import create_app  # noqa: E402


run_root = Path(tempfile.mkdtemp(prefix="syncore-e2e-"))
os.environ["SYNCore_RUNTIME"] = "fake"
# 测试只使用临时目录内的文件 SecretStore，不触碰开发者真实系统钥匙串。
os.environ["SYNCore_SECRET_STORE"] = "file"
os.environ["SYNCore_DATA_DIR"] = os.environ.get("SYNCore_E2E_DATA_DIR", str(run_root / "data"))
os.environ["SYNCore_WORKSPACE_DIR"] = os.environ.get("SYNCore_E2E_WORKSPACE_DIR", str(run_root / "workspace"))
os.environ["SYNCore_STREAM_DELAY"] = "0.03"
# E2E 专用：fake runtime 在实例/Expert 的真实 runtime Home 写 checkpoint 行，
# 用于验证多 Workspace 与直属会话的 checkpoint 隔离；生产运行不设置该开关。
os.environ["SYNCORE_FAKE_CHECKPOINTS"] = "1"
# E2E 与开发者本地真实凭据/模型隔离，绝不因 .env 触发外部调用。
os.environ["OPENAI_MODEL_NAME"] = "deepseek-chat"
os.environ["OPENAI_API_KEY"] = ""
os.environ["OPENAI_BASE_URL"] = "http://127.0.0.1:9/v1"
settings = Settings()
# E2E 使用临时数据根，显式准备 post-contract schema；不是生产启动豁免，也不能
# 作为真实 E4 验收证据。
settings.ensure_data_dir()
initialize_empty_contract(settings.resolved_database_url, settings.data_dir)
port = int(os.environ.get("SYNCore_E2E_BACKEND_PORT", "8000"))
uvicorn.run(create_app(settings), host="127.0.0.1", port=port, log_level="warning")