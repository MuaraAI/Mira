#!/usr/bin/env bash
set -e

VPS_HOST="curzy-vps-tencent"
REMOTE_DIR="/opt/ubsi-api"
REMOTE_VENV="/home/ubuntu/.venvs/ubsi-api"

echo "=== 1. Checking SSH connection to ${VPS_HOST} ==="
ssh -q -o BatchMode=yes -o ConnectTimeout=5 "${VPS_HOST}" "echo 'SSH connection OK'" || {
    echo "ERROR: Cannot connect to ${VPS_HOST} via SSH."
    exit 1
}

echo "=== 2. Preparing remote directory ==="
ssh "${VPS_HOST}" "sudo install -d -m 755 -o ubuntu -g netdev '${REMOTE_DIR}'"

echo "=== 3. Syncing project files (preserve remote-only files) ==="
rsync -avz \
    --exclude='.git/' \
    --exclude='.venv/' \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='.pytest_cache/' \
    --exclude='tests/' \
    --exclude='landing-page/' \
    --exclude='anti-slop/' \
    --exclude='graphify-out/' \
    --exclude='.env' \
    --exclude='data/' \
    ./ "${VPS_HOST}:${REMOTE_DIR}/"

# Sync .env if present locally and absent remotely
if [ -f .env ] && ! ssh "${VPS_HOST}" "test -f '${REMOTE_DIR}/.env'"; then
    echo "Syncing .env to VPS (initial setup)..."
    rsync -avz .env "${VPS_HOST}:${REMOTE_DIR}/.env"
    ssh "${VPS_HOST}" "chmod 600 '${REMOTE_DIR}/.env'"
fi

echo "=== 4. Setting up Python venv & installing dependencies on VPS ==="
RELEASE_STAMP="$(git rev-parse --short HEAD 2>/dev/null || echo unknown) $(date -u +%Y-%m-%dT%H:%M:%SZ)"
ssh "${VPS_HOST}" "
    if [ ! -d '${REMOTE_VENV}' ]; then
        echo 'Creating virtualenv with Python 3.12 via uv...'
        uv venv '${REMOTE_VENV}' --python 3.12
    fi
    echo 'Installing / updating requirements...'
    uv pip install --python '${REMOTE_VENV}/bin/python' -r '${REMOTE_DIR}/requirements.txt'
    printf '%s\n' '${RELEASE_STAMP}' > '${REMOTE_DIR}/RELEASE'
"

echo "=== 5. Installing log rotation and restarting service with PM2 ==="
ssh "${VPS_HOST}" "
    sudo install -m 644 '${REMOTE_DIR}/templates/ubsi-api-logrotate' /etc/logrotate.d/ubsi-api
    sudo logrotate -d /etc/logrotate.d/ubsi-api >/dev/null
    cd '${REMOTE_DIR}'
    pm2 startOrReload ecosystem.config.cjs 2>/dev/null || pm2 start ecosystem.config.cjs
    pm2 save
"

echo "=== 5b. Flushing stale API cache keys (schema safety) ==="
ssh "${VPS_HOST}" "cd '${REMOTE_DIR}' && '${REMOTE_VENV}/bin/python' scripts/flush_api_cache.py" \
    || echo "WARNING: cache flush gagal (lanjut; cek Redis bila /ready juga gagal)."

echo "=== 6. Verifying health check on VPS ==="
sleep 4
ssh "${VPS_HOST}" "
    curl -s http://127.0.0.1:8300/health | grep -q '\"status\":\"ok\"' && echo 'API Health Check: OK!' || (echo 'API Health Check FAILED!'; pm2 logs ubsi-api --lines 20 --nostream; exit 1)
    curl -sf http://127.0.0.1:8300/ready >/dev/null && echo 'API Readiness Check: OK!' || (echo 'API Readiness Check FAILED (Redis down?)'; pm2 logs ubsi-api --lines 20 --nostream; exit 1)
    curl -sI http://127.0.0.1:8350/mcp | grep -q 'HTTP/1.1 405' && echo 'MCP Server Check: OK!' || (echo 'MCP Server Check FAILED!'; pm2 logs ubsi-mcp --lines 20 --nostream; exit 1)
"

echo "=== Deployment Completed Successfully! ==="
