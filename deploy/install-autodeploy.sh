#!/usr/bin/env bash
# Один раз ставит автообновление: таймер systemd запускает auto-deploy.sh каждые 3 минуты.
set -eu
DIR="$(cd "$(dirname "$0")/.." && pwd)"
chmod +x "$DIR/deploy/auto-deploy.sh"
cat > /etc/systemd/system/gapp-deploy.service <<UNIT
[Unit]
Description=Gapp.az: обновление сайта из GitHub
[Service]
Type=oneshot
Environment=GAPP_DIR=$DIR
ExecStart=$DIR/deploy/auto-deploy.sh
UNIT
cat > /etc/systemd/system/gapp-deploy.timer <<UNIT
[Unit]
Description=Gapp.az: проверка обновлений каждые 3 минуты
[Timer]
OnBootSec=2min
OnUnitActiveSec=3min
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now gapp-deploy.timer
echo "Автообновление включено. Журнал: /var/log/gapp-deploy.log"
