#!/usr/bin/env bash
# Автообновление: если на GitHub появился новый код в main, подтягивает его и пересобирает сайт.
# Запускается таймером systemd (см. install-autodeploy.sh). Журнал: /var/log/gapp-deploy.log
set -u
DIR="${GAPP_DIR:-/root/gapp-az}"
LOG=/var/log/gapp-deploy.log
exec 9>/var/lock/gapp-deploy.lock
flock -n 9 || exit 0                      # предыдущий запуск ещё идёт
cd "$DIR" || exit 1
git fetch -q origin main || { echo "$(date -u +%FT%TZ) fetch не удался" >> "$LOG"; exit 0; }
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] && exit 0
{
  echo "$(date -u +%FT%TZ) обновление: $(git rev-parse --short HEAD) -> $(git rev-parse --short origin/main)"
  if git merge --ff-only origin/main && docker compose up -d --build; then
    docker image prune -f > /dev/null 2>&1
    echo "$(date -u +%FT%TZ) готово"
  else
    echo "$(date -u +%FT%TZ) ОШИБКА обновления, сайт остаётся на прежней версии"
  fi
} >> "$LOG" 2>&1; exit 0   # exit в той же строке: файл мог обновиться во время работы
