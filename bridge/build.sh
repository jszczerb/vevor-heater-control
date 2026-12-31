#!/usr/bin/env bash
# Builds the board's program and puts it into the box app. Needs ESP-IDF 5.4 (its export.sh already sourced).
#   bash build.sh            for the real board, into ../box/dieselheater/board
#   bash build.sh pretend    with a pretend heater, for Espressif's emulator, into build-pretend
set -euo pipefail
cd "$(dirname "$0")"
kind="${1:-board}"; out="${BUILD:-build-$kind}"
cmake -G Ninja -B "$out" -DIDF_TARGET=esp32s3 -DPYTHON_DEPS_CHECKED=1 -DSDKCONFIG="$(realpath -m "$out")/sdkconfig" -DSDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.$kind" . >/dev/null
ninja -C "$out"
[[ $kind == board ]] || exit 0
to=../box/dieselheater/board; mkdir -p "$to"
cp "$out/bootloader/bootloader.bin" "$out/partition_table/partition-table.bin" "$to/"
cp "$out/ota_data_initial.bin" "$to/otadata.bin"; cp "$out/heater_bridge.bin" "$to/bridge.bin"
python3 - "$to" "$(cat version.txt)" <<'P'
import hashlib, json, sys
from pathlib import Path
to = Path(sys.argv[1])
at = {"bootloader.bin": 0, "partition-table.bin": 0x8000, "otadata.bin": 0xF000, "bridge.bin": 0x20000}
b = (to / "bridge.bin").read_bytes()
(to / "program.json").write_text(json.dumps({"version": sys.argv[2], "chip": "esp32s3", "size": len(b), "sha256": hashlib.sha256(b).hexdigest(),
    "files": {n: {"at": a, "sha256": hashlib.sha256((to / n).read_bytes()).hexdigest()} for n, a in at.items()}}, indent=1) + "\n")
P
