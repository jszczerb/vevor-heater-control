#!/usr/bin/env bash
# Runs every test, the slow ones side by side. Nothing here touches the computer's own Bluetooth.
cd "$(dirname "$0")" || exit 1
PY="${PY:-/usr/bin/python3}"
out="$(mktemp -d)"
"$PY" -B -W ignore -m unittest test_parts test_panel || exit 1
list=$("$PY" -B - <<'P'
import unittest
def walk(s):
    for t in s:
        yield from walk(t) if isinstance(t, unittest.TestSuite) else [t.id()]
print("\n".join(walk(unittest.defaultTestLoader.loadTestsFromName("test_app"))))
P
)
port=21000 bad=0
for t in $list; do port=$((port + 100)); TEST_PORTS=$port "$PY" -B -W ignore -m unittest "$t" >"$out/$t" 2>&1 & pids+=("$!:$t"); done
for x in "${pids[@]}"; do if wait "${x%%:*}"; then echo "ok    ${x#*:}"; else echo "FAIL  ${x#*:}"; tail -25 "$out/${x#*:}"; bad=1; fi; done
exit $bad
