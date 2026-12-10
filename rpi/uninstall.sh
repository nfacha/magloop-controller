#!/usr/bin/env bash
# Remove the MagLoop Controller service.
#   sudo ./uninstall.sh          # keeps /etc/magloop (config) and /var/lib/magloop (saved motion settings)
#   sudo ./uninstall.sh --purge  # removes those too
set -euo pipefail
if [[ $EUID -ne 0 ]]; then echo "Run with sudo" >&2; exit 1; fi
systemctl disable --now magloop.service 2>/dev/null || true
rm -f /etc/systemd/system/magloop.service
systemctl daemon-reload
rm -rf /opt/magloop
if [[ "${1:-}" == "--purge" ]]; then
  rm -rf /etc/magloop /var/lib/magloop
  echo "Removed service, app, config and saved settings."
else
  echo "Removed service and app. Kept /etc/magloop and /var/lib/magloop (use --purge to delete)."
fi
