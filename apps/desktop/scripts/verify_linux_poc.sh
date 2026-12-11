#!/usr/bin/env bash
# D0 Linux X11 验收。CLOSE_MODE=window（默认）或 signal；数据根默认新建。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
DATA_DIR="${1:-$(mktemp -d "${TMPDIR:-/tmp}/yunlingxi-desktop-d0.XXXXXX")}"
CLOSE_MODE="${CLOSE_MODE:-window}"
[[ "$DATA_DIR" = /* ]] || { echo "数据目录必须是绝对路径" >&2; exit 2; }
[[ "$CLOSE_MODE" == window || "$CLOSE_MODE" == signal ]] || { echo "CLOSE_MODE 只支持 window/signal" >&2; exit 2; }
[[ -z "$(find "$DATA_DIR" -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null)" ]] || {
  echo "验收必须使用空数据目录，避免覆盖已有数据：$DATA_DIR" >&2
  exit 2
}
for command in mise node xdotool import identify pgrep; do
  command -v "$command" >/dev/null || { echo "缺少验收命令：$command" >&2; exit 2; }
done
[[ -n "${DISPLAY:-}" ]] || { echo "需要图形 DISPLAY；当前仅验证 X11" >&2; exit 2; }

EVIDENCE_DIR="$DATA_DIR/d0-evidence"
mkdir -p "$EVIDENCE_DIR"
SHELL_PID=""
HOST_PID=""
cleanup() {
  if [[ -n "$HOST_PID" ]] && kill -0 "$HOST_PID" 2>/dev/null; then
    kill -TERM "$HOST_PID" 2>/dev/null || true
  fi
  if [[ -n "$SHELL_PID" ]] && kill -0 "$SHELL_PID" 2>/dev/null; then
    kill -TERM "$SHELL_PID" 2>/dev/null || true
    wait "$SHELL_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

export LIBGL_ALWAYS_SOFTWARE="${LIBGL_ALWAYS_SOFTWARE:-1}"
export WEBKIT_DISABLE_COMPOSITING_MODE="${WEBKIT_DISABLE_COMPOSITING_MODE:-1}"
export WEBKIT_DISABLE_DMABUF_RENDERER="${WEBKIT_DISABLE_DMABUF_RENDERER:-1}"
export GDK_BACKEND="${GDK_BACKEND:-x11}"

mise exec -- pnpm --dir "$ROOT" --filter @syncore-ylx/web build
(cd "$ROOT/apps/desktop/src-tauri" && mise exec -- cargo build)

"$ROOT/apps/desktop/src-tauri/target/debug/yunlingxi-desktop"   --repo "$ROOT" --data-dir "$DATA_DIR" --initialize-empty   >"$EVIDENCE_DIR/shell.log" 2>&1 &
SHELL_PID=$!

PORT=""
for _ in $(seq 1 60); do
  if [[ -f "$DATA_DIR/logs/desktop-host-stderr.log" ]]; then
    PORT="$(sed -nE 's#.*127\.0\.0\.1:([0-9]+).*#\1#p' "$DATA_DIR/logs/desktop-host-stderr.log" | head -1)"
  fi
  [[ -n "$PORT" ]] && break
  kill -0 "$SHELL_PID" 2>/dev/null || { cat "$EVIDENCE_DIR/shell.log" >&2; exit 1; }
  sleep 1
done
[[ -n "$PORT" ]] || { echo "60 秒内未取得 Host 回环端口" >&2; exit 1; }
HOST_PID="$(pgrep -P "$SHELL_PID" -f 'run_desktop_host[.]py' | head -1)"
[[ -n "$HOST_PID" ]] || { echo "未找到当前 Shell 持有的 Host 子进程" >&2; exit 1; }

YUNLINGXI_DESKTOP_URL="http://127.0.0.1:$PORT" YUNLINGXI_SMOKE_REPORT="$EVIDENCE_DIR/http-sse.json"   node "$ROOT/apps/desktop/scripts/check_host.mjs"

WINDOW=""
for _ in $(seq 1 30); do
  WINDOW="$(xdotool search --onlyvisible --pid "$SHELL_PID" --class '^yunlingxi-desktop$' 2>/dev/null | tail -1 || true)"
  [[ -n "$WINDOW" ]] && break
  sleep 1
done
[[ -n "$WINDOW" ]] || { echo "未找到云灵汐可见窗口" >&2; exit 1; }
xdotool windowactivate "$WINDOW"
sleep 2
SCREENSHOT="$EVIDENCE_DIR/window.png"
import -window "$WINDOW" "$SCREENSHOT"
COLORS="$(identify -format '%k' "$SCREENSHOT")"
(( COLORS > 16 )) || { echo "窗口像素检查失败：只有 $COLORS 种颜色，疑似白屏" >&2; exit 1; }

if [[ "$CLOSE_MODE" == window ]]; then
  xdotool windowclose "$WINDOW"
else
  kill -TERM "$SHELL_PID"
fi
for _ in $(seq 1 50); do
  kill -0 "$HOST_PID" 2>/dev/null || break
  sleep 0.1
done
if kill -0 "$HOST_PID" 2>/dev/null; then
  echo "退出后 Host 未回收：$HOST_PID" >&2
  exit 1
fi
wait "$SHELL_PID" || true
SHELL_PID=""
HOST_PID=""

printf '{"window":"passed","window_colors":%s,"http_sse":"passed","close_mode":"%s","host_cleanup":"passed"}
'   "$COLORS" "$CLOSE_MODE" > "$EVIDENCE_DIR/summary.json"
cat "$EVIDENCE_DIR/summary.json"
echo "D0 证据目录：$EVIDENCE_DIR"
trap - EXIT INT TERM
