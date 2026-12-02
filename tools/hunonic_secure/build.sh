#!/usr/bin/env bash
# Build cầu nối giải mã MQTT từ thư viện native của repo hunonicmqtt (chỉ macOS).
# Thư viện và binary KHÔNG được commit vào repo này.
#   sh tools/hunonic_secure/build.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
LIB_DIR="${HUNONIC_SECURE_DIR:-$HOME/Developer/hunonicmqtt/HunonicMqtt2026/MQTT}"
OUT="${HUNONIC_SECURE_BIN:-$REPO/apps/test_console/data/bin/hunonic-secure}"
[ -f "$LIB_DIR/libHunonicSecure.a" ] || { echo "Không thấy $LIB_DIR/libHunonicSecure.a (đặt HUNONIC_SECURE_DIR)"; exit 1; }
mkdir -p "$(dirname "$OUT")"
# Thư viện build cho macOS 26.2 và gọi SecRandomCopyBytes.
clang -mmacosx-version-min=26.2 -fobjc-arc -O2 -I"$LIB_DIR" \
  "$HERE/hunonic_secure_cli.m" "$LIB_DIR/libHunonicSecure.a" \
  -framework Foundation -framework Security -lc++ \
  -Wl,-sectcreate,__TEXT,__info_plist,"$HERE/Info.plist" -o "$OUT"
printf '%s\n' '{"op":"ping"}' | "$OUT" 2>/dev/null | grep -q '"ok":true' && echo "OK: $OUT"
