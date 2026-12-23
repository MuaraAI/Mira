#!/bin/bash
set -e
cd /root/mira-auto-absen
echo "[1/4] cek .env..."
if [ ! -f .env ]; then cp .env.example .env; echo "-> .env dibuat dari example, ISI DULU tokennya!"; fi
echo "[2/4] syntax check..."
for f in src/*.js scripts/*.js; do node --check "$f"; done
echo "[3/4] test..."
node --test tests/*.test.js
echo "[4/4] install systemd..."
cp mira-auto-absen.service /etc/systemd/system/mira-auto-absen.service
systemctl daemon-reload
systemctl enable mira-auto-absen.service
echo "OK. Langkah lanjut:"
echo "  nano /root/mira-auto-absen/.env   # isi MIRA_KEY, DISCORD_BOT_TOKEN, DISCORD_OWNER_ID"
echo "  npm run register                  # opsional: daftarkan slash command manual"
echo "  systemctl restart mira-auto-absen && journalctl -u mira-auto-absen -n 50 --no-pager"
