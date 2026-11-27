#!/usr/bin/env bash
# Download aarch64 Alpine packages (with dependencies) on the PC, for offline
# install on the phone (its connections to the PC are blocked by the firewall).
#   scripts/apk-fetch.sh <outdir> pkg...
set -eu
OUT=$1; shift
ALP=${ALP:-v3.24}
REPO=https://dl-cdn.alpinelinux.org/alpine/$ALP
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$OUT"
APK=(apk --arch aarch64 --allow-untrusted --root "$T" -X "$REPO/main" -X "$REPO/community" --no-cache)
nix shell nixpkgs#apk-tools -c "${APK[@]}" --initdb update >/dev/null
nix shell nixpkgs#apk-tools -c "${APK[@]}" fetch -R -o "$OUT" "$@"
