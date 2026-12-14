#!/bin/sh
# 在首个解释器导入标准库前隔离用户环境和字节码目录。
set -eu
umask 077
case "${SYNCore_DATA_DIR:-}" in
  /*) ;;
  *) echo 'SYNCore_DATA_DIR 必须是显式绝对隔离数据目录' >&2; exit 2 ;;
esac
portable=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
exec "$portable/runtime/bin/python3" -I -X "pycache_prefix=$SYNCore_DATA_DIR/cache/pyc" \
  "$portable/launch.py" "$@"
