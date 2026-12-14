#!/usr/bin/env bash
# 启动 D0 Linux 开发态桌面壳；默认使用隔离 fake runtime，不连接真实 Provider。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
DATA_DIR="${1:?用法：run_linux_poc.sh <绝对隔离数据目录>}"
[[ "$DATA_DIR" = /* ]] || { echo "数据目录必须是绝对路径" >&2; exit 2; }
[[ -d "$ROOT/app/backend/.venv" ]] || { echo "请先安装 app/backend 开发依赖" >&2; exit 2; }

# 当前机器没有可用硬件 GL 时使用的开发态回退；不修改系统图形或代理设置。
export LIBGL_ALWAYS_SOFTWARE="${LIBGL_ALWAYS_SOFTWARE:-1}"
export WEBKIT_DISABLE_COMPOSITING_MODE="${WEBKIT_DISABLE_COMPOSITING_MODE:-1}"
export WEBKIT_DISABLE_DMABUF_RENDERER="${WEBKIT_DISABLE_DMABUF_RENDERER:-1}"

mise exec -- pnpm --dir "$ROOT" --filter @syncore-ylx/web build
cd "$ROOT/apps/desktop/src-tauri"
mise exec -- cargo build

INITIALIZE=()
if [[ ! -e "$DATA_DIR" ]] || [[ -z "$(find "$DATA_DIR" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  INITIALIZE=(--initialize-empty)
fi
exec target/debug/yunlingxi-desktop   --repo "$ROOT"   --data-dir "$DATA_DIR"   "${INITIALIZE[@]}"
