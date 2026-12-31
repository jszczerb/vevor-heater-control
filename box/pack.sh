#!/usr/bin/env bash
# Makes diesel-heater-VERSION.tar.gz next to this folder's parent, or in the folder given.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
V=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$HERE/dieselheater/__init__.py")
OUT="$(cd "${1:-$HERE/..}" && pwd)/diesel-heater-$V.tar.gz"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkdir "$T/diesel-heater-$V"
cd "$HERE"
cp -r dieselheater systemd tests run.py install.sh uninstall.sh app-hub-card.json README.md LICENSES.md "$T/diesel-heater-$V/"
find "$T" -name __pycache__ -type d -prune -exec rm -rf {} +
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="${STAMP:-@$(date +%s)}" -C "$T" -czf "$OUT" "diesel-heater-$V"
sha256sum "$OUT"
