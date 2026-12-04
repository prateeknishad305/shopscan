#!/bin/sh
# Reinstall dependencies if the sandbox environment has been reset.
cd "$(dirname "$0")/.."
if ! python3 -c "import aiosqlite, fastapi, curl_cffi, stripe, pydantic, uvicorn, pytest_asyncio" 2>/dev/null; then
  echo "[setup] installing dependencies..."
  pip install --quiet --timeout 60 --retries 3 \
    --index-url https://pypi.org/simple \
    --trusted-host pypi.org --trusted-host files.pythonhosted.org \
    -r requirements.txt || exit 1
fi
python3 -c "import aiosqlite, fastapi, curl_cffi, stripe, pydantic, uvicorn" 2>/dev/null || {
  echo "[setup] dependency install failed"; exit 1; }
echo "[setup] dependencies OK"
