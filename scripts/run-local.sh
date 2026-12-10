#!/usr/bin/env bash
# Linux / macOS 本地免 Docker 一键启动「时光相册」（后端 :8000 + 前端 :5173）
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

mkdir -p data/db data/uploads data/tmp

if [ ! -x ".venv/bin/python" ]; then
  echo "[1/4] 创建 Python 虚拟环境并安装后端依赖..."
  python3 -m venv .venv
  .venv/bin/pip install -r backend/requirements.txt --prefer-binary
fi

if [ ! -f ".env" ]; then
  echo "[2/4] 自动生成 .env 与随机 JWT_SECRET..."
  SECRET="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(36))')"
  sed "s|^JWT_SECRET=.*|JWT_SECRET=${SECRET}|" .env.example > .env
fi

set -a
# shellcheck disable=SC1091
source .env
set +a

export DATABASE_URL="sqlite:///${REPO_ROOT}/data/db/footprint.db"
export UPLOAD_DIR="${REPO_ROOT}/data/uploads"
export EXPORT_TMP_DIR="${REPO_ROOT}/data/tmp"
export TMPDIR="${REPO_ROOT}/data/tmp"

if [ ! -d "frontend/node_modules" ]; then
  echo "[3/4] 安装前端依赖..."
  (cd frontend && npm install)
fi

echo "[4/4] 启动后端 http://127.0.0.1:8000 与前端 http://127.0.0.1:5173 ..."
(cd backend && "$REPO_ROOT/.venv/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port 8000) &
BACKEND_PID=$!
trap 'kill "$BACKEND_PID" 2>/dev/null || true' EXIT INT TERM

cd frontend
npm run dev -- --host 127.0.0.1 --port 5173
