#!/usr/bin/env bash
# Install MagLoop Controller as a systemd service on Raspberry Pi OS (Bookworm).
# Usage:  cd magloop-controller && sudo ./install.sh
set -euo pipefail

APP_DIR=/opt/magloop
CONF_DIR=/etc/magloop
STATE_DIR=/var/lib/magloop
UNIT=/etc/systemd/system/magloop.service
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_USER="${SERVICE_USER:-${SUDO_USER:-}}"

if [[ $EUID -ne 0 ]]; then echo "Run with sudo: sudo ./install.sh" >&2; exit 1; fi
if [[ -z "$SERVICE_USER" || "$SERVICE_USER" == "root" ]]; then
  echo "Could not tell which user should run the service. Use: sudo SERVICE_USER=pi ./install.sh" >&2; exit 1
fi
id "$SERVICE_USER" >/dev/null 2>&1 || { echo "User $SERVICE_USER does not exist" >&2; exit 1; }

echo "==> Installing system packages"
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip python3-gpiozero python3-lgpio rsync >/dev/null

echo "==> Copying app to $APP_DIR"
mkdir -p "$APP_DIR"
rsync -a --delete --exclude venv --exclude data --exclude '__pycache__' --exclude '.pytest_cache' \
      --exclude '*.zip' "$SRC_DIR"/ "$APP_DIR"/

echo "==> Creating virtualenv (with system site-packages for gpiozero/lgpio)"
if [[ ! -x "$APP_DIR/venv/bin/python" ]]; then
  python3 -m venv --system-site-packages "$APP_DIR/venv"
fi
"$APP_DIR/venv/bin/pip" install -q --upgrade pip
"$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

echo "==> Config in $CONF_DIR"
mkdir -p "$CONF_DIR"
if [[ ! -f "$CONF_DIR/config.yaml" ]]; then
  cp "$APP_DIR/config.example.yaml" "$CONF_DIR/config.yaml"
  echo "    created $CONF_DIR/config.yaml"
else
  echo "    keeping existing $CONF_DIR/config.yaml"
fi
chmod 640 "$CONF_DIR/config.yaml"
chgrp "$(id -gn "$SERVICE_USER")" "$CONF_DIR/config.yaml"

echo "==> Settings dir $STATE_DIR (motion settings only; position/presets are per boot)"
mkdir -p "$STATE_DIR"
chown "$SERVICE_USER": "$STATE_DIR"

echo "==> Adding $SERVICE_USER to the gpio group"
getent group gpio >/dev/null || groupadd gpio
usermod -aG gpio "$SERVICE_USER"

echo "==> Installing systemd unit"
sed "s/__USER__/$SERVICE_USER/" "$APP_DIR/systemd/magloop.service" > "$UNIT"
systemctl daemon-reload
systemctl enable magloop.service >/dev/null
systemctl restart magloop.service
sleep 2
systemctl --no-pager --lines=5 status magloop.service || true

PORT=$(grep -E '^\s*port:' "$CONF_DIR/config.yaml" | head -1 | awk '{print $2}')
PORT=${PORT:-8080}
echo
echo "Done. Open:  http://$(hostname).local:${PORT}/   or   http://$(hostname -I | awk '{print $1}'):${PORT}/"
echo "Logs:        journalctl -u magloop -f"
echo "Config:      $CONF_DIR/config.yaml   (then: sudo systemctl restart magloop)"
