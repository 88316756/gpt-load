#!/usr/bin/env bash
# 裸机快速运行脚本（无需 Docker）。会自动加载同目录 .env。
set -euo pipefail
cd "$(dirname "$0")"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

if [ -z "${FZ_COOKIE:-}" ]; then
  echo "警告: 未设置 FZ_COOKIE，将使用脚本内置的默认 Cookie（可能已过期）。" >&2
fi

# shellcheck disable=SC2086
exec python3 farm_bot.py ${BOT_ARGS:-} "$@"
