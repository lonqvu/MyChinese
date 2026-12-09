#!/usr/bin/env bash
# Linux / WSL2: lần đầu tự cài, sau đó mở giao diện
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c "import fastapi, uvicorn" 2>/dev/null; then
  NO_SEEDVC=1 bash setup_linux.sh || { echo "Cài đặt lỗi"; exit 1; }
fi
exec .venv/bin/python server.py
