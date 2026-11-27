#!/usr/bin/env bash
# Remove per-device identifiers from text files in docs/ before committing.
# Usage: scripts/redact.sh [files...]   (default: all text files in docs/)
set -eu
cd "$(dirname "$0")/.."
[ $# -gt 0 ] || set -- $(grep -rIl . docs)
sed -i -E \
  -e 's/(androidboot\.serialno=)[A-Za-z0-9]+/\1REDACTED/g' \
  -e 's/(ap_serial=0x)[0-9A-Fa-f]+/\1REDACTED/g' \
  -e 's/(androidboot\.kg\.ap=)[0-9A-Fa-f]+/\1REDACTED/g' \
  -e 's/(androidboot\.em\.did=)[0-9A-Fa-f]+/\1REDACTED/g' \
  -e 's/(PARTUUID=)[0-9a-fA-F-]{36}/\1REDACTED/g' \
  "$@"
# The serial may also be printed on its own (getprop / adb output).
serial=$(adb get-serialno 2>/dev/null || true)
[ -n "$serial" ] && [ "$serial" != unknown ] && sed -i "s/$serial/REDACTED/g" "$@"
if grep -rIlE 'R5C[A-Z0-9]{8}|(ap_serial=0x|serialno=|kg\.ap=|em\.did=)[0-9A-Fa-f]{6,}' "$@"; then echo "identifiers still present in the files above"; exit 1; fi
echo "redacted: $#"
