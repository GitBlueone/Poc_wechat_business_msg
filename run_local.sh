#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$PATH"

USE_VENV=true
if [ ! -d .venv ]; then
  if ! python3 -m venv .venv >/dev/null 2>&1; then
    USE_VENV=false
    echo "⚠️  本机缺少 python3-venv，改用 --user 安装依赖"
  fi
fi

if [ "$USE_VENV" = true ] && [ -d .venv ]; then
  source .venv/bin/activate
  pip install -r requirements.txt
else
  pip3 install --user --break-system-packages -r requirements.txt
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "已生成 .env，请先填入企微配置后再运行。"
fi

exec python3 -m uvicorn app:app --host 0.0.0.0 --port "${PORT:-8000}" --reload
