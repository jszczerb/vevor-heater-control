#!/usr/bin/env bash
# Takes the Diesel Heater app off this box. Which heater and adapter it used is kept, unless you add --all.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run it as: sudo bash uninstall.sh"; exit 1; }
if grep -qs '"ends"' /var/lib/diesel-heater/run.json && [[ "${1:-}" != --anyway && "${2:-}" != --anyway && -t 0 ]]; then
  echo "The heater is running on a time limit that this app has to end. Switch the heater off first, or add --anyway."
  exit 1
fi
systemctl disable -q --now diesel-heater 2>/dev/null || true
rm -f /etc/systemd/system/diesel-heater.service /usr/local/bin/diesel-heater /etc/app-hub/apps.d/diesel-heater.json
systemctl daemon-reload || true
cd /
rm -rf /opt/diesel-heater
if [[ "${1:-}" == --all ]]; then
  rm -rf /etc/default/diesel-heater /var/lib/diesel-heater
  echo "Diesel Heater is removed, with its settings."
else
  echo "Diesel Heater is removed. Its settings are still in /etc/default/diesel-heater and /var/lib/diesel-heater."
fi
