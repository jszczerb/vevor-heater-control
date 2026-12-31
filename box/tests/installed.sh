#!/usr/bin/env bash
# Tries the installed service with a bridge on a real network, which the other tests don't: there the program runs without the
# service's limits. Only on a throwaway Ubuntu with systemd, as root, with a bridge that uses the key below somewhere on its
# network (the emulated one from ../../bridge will do). It replaces a Diesel Heater that's already there.
#   sudo bash installed.sh KEY
set -euo pipefail
[[ $EUID -eq 0 && ${1:-} =~ ^[0-9a-f]{64}$ ]] || { echo "Run it as root, with the bridge's key (64 hex digits)."; exit 1; }
cd "$(dirname "$0")/.."
systemctl stop diesel-heater 2>/dev/null || true
bash install.sh </dev/null >/dev/null
systemctl stop diesel-heater
printf '{"id": "LAB1", "key": "%s", "new": true}' "$1" > /var/lib/diesel-heater/bridge.json
chown dieselheater: /var/lib/diesel-heater/bridge.json
since="$(date "+%F %T")"; sleep 1
systemctl start diesel-heater
for _ in $(seq 40); do
  out="$(diesel-heater check)"
  if grep -q "bridge: *answers" <<<"$out"; then break; fi
  sleep 2
done
echo "$out" | grep -E "Home networks|Wi-Fi bridge"
grep -qE "Home networks: +[1-9]" <<<"$out" || { echo "FAIL: the service can't tell which networks this box is on"; exit 1; }
grep -q "bridge: *answers" <<<"$out" || { echo "FAIL: the service doesn't find the bridge"; exit 1; }
if journalctl -u diesel-heater --since "$since" --no-pager | grep -E "Traceback|not supported"; then echo "FAIL: errors in the log"; exit 1; fi
echo "ok: the installed service finds the bridge"
