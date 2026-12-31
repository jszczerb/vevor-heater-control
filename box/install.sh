#!/usr/bin/env bash
# Diesel Heater installer for Ubuntu 22.04 and newer. Run it from the unpacked folder:  sudo bash install.sh
# Run a newer version's install.sh the same way to update: the heater, the adapter and a running time limit stay.
# It asks nothing, and ends with an error when the app isn't running afterwards.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run it as: sudo bash install.sh"; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
[[ -f "$SRC/dieselheater/heater.py" ]] || { echo "Run this from the unpacked diesel-heater folder."; exit 1; }
/usr/bin/python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "This needs Ubuntu 22.04 or newer. Nothing was installed."; exit 1; }

need=()
/usr/bin/python3 -I -c 'import dbus, dbus.mainloop.glib' 2>/dev/null || need+=(python3-dbus)
/usr/bin/python3 -I -c 'from gi.repository import GLib' 2>/dev/null || need+=(python3-gi)
command -v bluetoothctl >/dev/null || need+=(bluez)
if [[ ${#need[@]} -gt 0 ]]; then
  echo "== Adding from Ubuntu: ${need[*]}"
  export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
  add() { apt-get -o DPkg::Lock::Timeout=120 install -y -q "${need[@]}" >/dev/null; }
  add || { apt-get update -q >/dev/null || true; add; } || { echo "Couldn't add ${need[*]}. Run this again with the internet on. Nothing was installed."; exit 1; }
fi
systemctl enable -q --now bluetooth 2>/dev/null || true
timeout 5 rfkill unblock bluetooth 2>/dev/null || true

echo "== Program files in /opt/diesel-heater"
getent passwd dieselheater >/dev/null || useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin dieselheater
rm -rf /opt/diesel-heater.new
mkdir /opt/diesel-heater.new
cp -r "$SRC/dieselheater" "$SRC/run.py" "$SRC/uninstall.sh" "$SRC/README.md" "$SRC/LICENSES.md" /opt/diesel-heater.new/
find /opt/diesel-heater.new -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root /opt/diesel-heater.new
chmod -R u=rwX,go=rX /opt/diesel-heater.new
rm -rf /opt/diesel-heater.old
[[ ! -d /opt/diesel-heater ]] || mv /opt/diesel-heater /opt/diesel-heater.old
mv /opt/diesel-heater.new /opt/diesel-heater
rm -rf /opt/diesel-heater.old
printf '#!/bin/sh\nexec /usr/bin/python3 -I -B /opt/diesel-heater/run.py "$@"\n' > /usr/local/bin/diesel-heater
chmod 755 /usr/local/bin/diesel-heater

CONF=/etc/default/diesel-heater
if [[ ! -f "$CONF" ]]; then
  printf '# Diesel Heater. After a change:  sudo systemctl restart diesel-heater\nHEATER_PORT=8440\n' > "$CONF"
  chmod 644 "$CONF"
fi
PORT=$(sed -n 's/^HEATER_PORT=//p' "$CONF" | tail -1); PORT="${PORT:-8440}"
if ! systemctl is-active -q diesel-heater && ! /usr/bin/python3 -I -c "import socket; s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(('', $PORT))" 2>/dev/null; then
  echo "Port $PORT is already used by another program. Change HEATER_PORT in $CONF, then run this again."
  exit 1
fi
if [[ -d /etc/app-hub ]]; then               # so the hub shows it as an app instead of a link
  mkdir -p /etc/app-hub/apps.d
  install -m 644 "$SRC/app-hub-card.json" /etc/app-hub/apps.d/diesel-heater.json
fi

echo "== Service"
install -m 644 "$SRC/systemd/diesel-heater.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q diesel-heater
systemctl restart diesel-heater || true

WANT=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' /opt/diesel-heater/dieselheater/__init__.py)
up=""
for _ in $(seq 30); do
  got=$(/usr/bin/python3 -I -c "import json, urllib.request; print(json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://127.0.0.1:$PORT/health', timeout=2))['version'])" 2>/dev/null || true)
  if [[ "$got" == "$WANT" ]]; then up=1; break; fi
  sleep 1
done
[[ -n "$up" ]] || { echo "The app didn't start. Please copy what this prints:  sudo journalctl -u diesel-heater -n 40 --no-pager"; exit 1; }

echo
echo "Installed. Open:  http://$(hostname).local:$PORT"
if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q '^Status: active'; then
  echo "The firewall is on. To open the page from other devices:  sudo ufw allow $PORT/tcp"
fi
