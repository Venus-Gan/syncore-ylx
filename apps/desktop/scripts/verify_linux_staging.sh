#!/usr/bin/env bash
# Linux x86_64 staging 技术 spike：重定位、隔离环境、HTTP/SSE、退出与写入边界。
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
SOURCE="$ROOT/apps/desktop/dist/staging/linux-x86_64"
PYTHON="$SOURCE/portable/runtime/bin/python3"
SUMMARY="${SOURCE}-verification.json"
mkdir -p "$ROOT/apps/desktop/dist/verification" "$(dirname "$SUMMARY")"

RUN_ROOT="$(mktemp -d "$ROOT/apps/desktop/dist/verification/run.XXXXXX")"
RELOCATED="$RUN_ROOT/relocated app"
DATA_DIR="$RUN_ROOT/data"
WORKSPACE_DIR="$DATA_DIR/user workspace"
CALLER="$RUN_ROOT/developer cwd"
EVIDENCE_DIR="$RUN_ROOT/evidence"
HOST_PID=""
PHASE=preflight
cleanup() {
  local status=$?
  if [[ -n "$HOST_PID" ]] && kill -0 "$HOST_PID" 2>/dev/null; then
    kill -TERM "$HOST_PID" 2>/dev/null || true
    for _ in $(seq 1 50); do
      kill -0 "$HOST_PID" 2>/dev/null || break
      sleep 0.1
    done
    kill -KILL "$HOST_PID" 2>/dev/null || true
    wait "$HOST_PID" 2>/dev/null || true
  fi
  cd "$ROOT"
  if [[ $status -ne 0 ]]; then
    # 不保留原始 stdout、stderr、令牌或业务库。诊断值来自固定阶段名和退出码。
    printf '{"status":"failed","phase":"%s","exit_code":%d}\n' "$PHASE" "$status" >"$RUN_ROOT.json"
    cp "$RUN_ROOT.json" "$SUMMARY" || echo "无法更新 staging 验收摘要" >&2
    echo "staging 验收失败：$PHASE；脱敏诊断保留在 $RUN_ROOT.json" >&2
  fi
  rm -rf "$RUN_ROOT"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
[[ -x "$PYTHON" ]] || { echo "请先运行 build_linux_staging.py" >&2; exit 2; }
[[ "$(uname -s)-$(uname -m)" == Linux-x86_64 ]] || { echo "本 spike 只支持 Linux x86_64" >&2; exit 2; }
for command in node curl python3 cmp readlink mise; do
  command -v "$command" >/dev/null || { echo "缺少验收命令：$command" >&2; exit 2; }
done
PHASE=copy
mkdir -p "$RELOCATED" "$DATA_DIR" "$WORKSPACE_DIR" "$EVIDENCE_DIR" "$CALLER"
# 模拟开发者从含配置的目录启动；诱饵始终留在本轮临时目录内。
printf 'SYNCore_DATABASE_URL=sqlite:///%s/decoy.db\n' "$CALLER" >"$CALLER/.env"
cd "$CALLER"
cp -a "$SOURCE"/. "$RELOCATED"/
PHASE=manifest
python3 -I -B "$ROOT/apps/desktop/packaging/verify_manifest.py" "$RELOCATED"
PHASE=snapshot
# 同一重定位副本逐路径比较：不跟随链接，包含空目录、新增项和所有字节码。
snapshot() {
  python3 -I -B - "$RELOCATED" <<'PY'
import hashlib
import json
import os
import sys
from pathlib import Path

root = Path(sys.argv[1])
for path in [root, *sorted(root.rglob("*"))]:
    info = path.lstat()
    value = None
    if path.is_symlink():
        value = os.readlink(path)
    elif path.is_file():
        with path.open("rb") as stream:
            value = hashlib.file_digest(stream, "sha256").hexdigest()
    print(json.dumps([str(path.relative_to(root)), info.st_mode, info.st_mtime_ns, value]))
PY
}
check_tree() {
  snapshot >"$EVIDENCE_DIR/$1.jsonl"
  if ! cmp -s "$EVIDENCE_DIR/before.jsonl" "$EVIDENCE_DIR/$1.jsonl"; then
    echo "安装树发生变化：$1" >&2
    exit 1
  fi
}
snapshot >"$EVIDENCE_DIR/before.jsonl"
PHASE=initialize

# 以清空的 ambient 环境显式初始化空库；不提供 HOME、PYTHONHOME、PYTHONPATH 或代理。
env -i PATH=/usr/bin:/bin SYNCore_DATA_DIR="$DATA_DIR" \
  "$RELOCATED/portable/launch.sh" --initialize-empty \
  >"$EVIDENCE_DIR/initialize.log" 2>&1
PHASE=initialized-tree
check_tree initialized
[[ -s "$DATA_DIR/workbench.db" && ! -e "$CALLER/decoy.db" ]]
[[ -n "$(find "$DATA_DIR/cache/pyc" -type f -name '*.pyc' -print -quit)" ]]

PHASE=empty-database
python3 -I -B - "$DATA_DIR/workbench.db" <<'PY'
import sqlite3
import sys
from pathlib import Path

with sqlite3.connect(Path(sys.argv[1]).as_uri() + "?mode=ro", uri=True) as db:
    if db.execute("SELECT count(*) FROM runs").fetchone() != (0,):
        sys.exit("初始化后数据库并非空库")
PY
PHASE=start
PORT="$(python3 -I -B -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
env -i PATH=/usr/bin:/bin \
  SYNCore_DATA_DIR="$DATA_DIR" SYNCore_WORKSPACE_DIR="$WORKSPACE_DIR" \
  SYNCore_DESKTOP_PORT="$PORT" SYNCore_WEB_ORIGIN="http://127.0.0.1:$PORT" \
  SYNCore_RUNTIME=fake SYNCore_SECRET_STORE=file SYNCore_STREAM_DELAY=0.05 \
  SYNCORE_DATA_DIR="$CALLER/wrong root" "$RELOCATED/portable/launch.sh" \
  >"$EVIDENCE_DIR/host.stdout.log" 2>"$EVIDENCE_DIR/host.stderr.log" &
HOST_PID=$!

READY=0
for _ in $(seq 1 120); do
  if curl -q --noproxy '*' --silent --fail --max-time 1 "http://127.0.0.1:$PORT/api/health" >"$EVIDENCE_DIR/health.json" 2>/dev/null; then
    READY=1
    break
  fi
  kill -0 "$HOST_PID" 2>/dev/null || break
  sleep 0.25
done
if [[ $READY -ne 1 ]]; then
  [[ ! -e "$CALLER/decoy.db" ]] || echo "错误使用了调用目录的 .env 数据库" >&2
  echo "重定位 Host 未通过健康检查" >&2
  exit 1
fi
PHASE=relocated-interpreter
[[ "$(readlink -f "/proc/$HOST_PID/exe")" == "$(readlink -f "$RELOCATED/portable/runtime/bin/python3")" ]]
[[ "$(readlink -f "/proc/$HOST_PID/cwd")" == "$DATA_DIR/"* ]]
PHASE=http-sse-logs
LOG_EVIDENCE="$(
  YUNLINGXI_DATA_DIR="$DATA_DIR" \
    YUNLINGXI_DESKTOP_URL="http://127.0.0.1:$PORT" \
    YUNLINGXI_SMOKE_REPORT="$EVIDENCE_DIR/http-sse.json" \
    node "$ROOT/apps/desktop/scripts/check_host.mjs" --log-evidence-fd3 3>&1 >"$EVIDENCE_DIR/check-host.log"
)"

PHASE=sigterm
kill -TERM "$HOST_PID"
for _ in $(seq 1 100); do
  kill -0 "$HOST_PID" 2>/dev/null || break
  sleep 0.1
done
if kill -0 "$HOST_PID" 2>/dev/null; then
  echo "SIGTERM 后 Host 未退出" >&2
  exit 1
fi
wait "$HOST_PID" || STATUS=$?
if [[ "${STATUS:-0}" -ne 0 && "${STATUS:-0}" -ne 143 ]]; then
  echo "Host 异常退出：${STATUS}" >&2
  exit 1
fi
HOST_PID=""

PHASE=stopped-logs
(cd "$ROOT" && mise exec uv@0.13.9 python@3.13 -- uv run --no-sync --frozen \
  --project packages/contracts python apps/desktop/scripts/check_logs.py "$DATA_DIR" staging "$EVIDENCE_DIR") <<<"$LOG_EVIDENCE"

PHASE=isolated-runtime
[[ ! -e "$CALLER/decoy.db" && ! -e "$CALLER/wrong root" && -s "$DATA_DIR/workbench.db" ]]
[[ -f "$DATA_DIR/logs/workbench.jsonl" ]]
[[ ! -e "$RELOCATED/.venv" ]]
[[ -n "$(find "$DATA_DIR/cache/pyc$RELOCATED/host/src" -name 'main.*.pyc' -type f -print -quit)" ]]
PHASE=stopped-tree
check_tree stopped
PHASE=runtime-and-log-evidence
python3 -I -B - "$EVIDENCE_DIR" "$DATA_DIR" <<'PY'
import json
import sqlite3
import sys
from pathlib import Path

evidence, data = map(Path, sys.argv[1:])
smoke = json.loads((evidence / "http-sse.json").read_text())
for field in ("host_logs", "failed_run", "cancelled_run"):
    if smoke.get(field) != "passed":
        sys.exit("缺少共享 Host 验收结果：" + field)
log = data / "logs/workbench.jsonl"
if set(data.rglob("*.jsonl")) != {log} or any(data.rglob("*.log")):
    sys.exit("发现旁路日志")
rows = [json.loads(line) for line in log.read_text().splitlines()]
# 从同一轮日志取出实际运行身份，核对指定数据库及运行目录，而非只断言文件存在。
with sqlite3.connect((data / "workbench.db").as_uri() + "?mode=ro", uri=True) as db:
    for event, status in (("run.completed", "succeeded"), ("run.failed", "failed"), ("run.cancelled", "cancelled")):
        matches = [row for row in rows if row["event"] == event]
        if len(matches) != 1:
            sys.exit("终态事件缺失或重复：" + event)
        row = matches[0]
        result = db.execute(
            "SELECT s.runtime_home FROM runs r JOIN execution_snapshots s ON s.run_id = r.id "
            "WHERE r.id=? AND r.operation_id=? AND r.conversation_id=? AND r.status=?",
            (row["run_id"], row["operation_id"], row["conversation_id"], status),
        ).fetchone()
        if not result or not Path(result[0]).resolve(strict=True).is_relative_to(data / "workspaces"):
            sys.exit("隔离根没有本次 Run 或运行目录越界：" + status)
summary = {
    "status": "passed",
    "scope": "linux-x86_64-relocatable-staging-spike",
    "portable_runtime": "passed",
    "interpreter_from_relocated_staging": "passed",
    "relocated_path_with_spaces": "passed",
    "ambient_python_environment": "cleared",
    "empty_data_initialization": "passed",
    "static_web": "passed",
    "http_bootstrap": "passed",
    "fake_run_sse": "passed",
    "sigterm_cleanup": "passed",
    "install_tree_unchanged": "passed",
    "database_and_runtime_isolated": "passed",
    "bytecode_isolated": "passed",
    "host_logs": smoke["host_logs"],
    "failed_run": smoke["failed_run"],
    "cancelled_run": smoke["cancelled_run"],
    "data_root": data.name,
    "not_verified": ["tauri_bundle", "real_provider", "windows", "macos", "production_installer"],
}
(evidence / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
cat "$EVIDENCE_DIR/summary.json"
cp "$EVIDENCE_DIR/summary.json" "$SUMMARY"
