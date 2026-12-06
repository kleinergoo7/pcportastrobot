#!/usr/bin/env bash
# Build the Linux ZArchive helper (validate/materialize/create).
# Usage: Tools/linux/build-zar-tool.sh [out-bin]
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
SRC="$ROOT/Tools/linux/zar-tool.cpp"
ZAR="$ROOT/Tools/AnyPS5/3rdparty/ZArchive"
ZSTD="$ROOT/Tools/AnyPS5/3rdparty/zstd"
OUT=${1:-"$ROOT/Build/zar-tool/zar-tool"}
CXX=${CXX:-g++}

if [ ! -f "$SRC" ]; then
  echo "zar-tool source is missing: $SRC" >&2
  exit 1
fi
if [ ! -f "$ZAR/src/zarchivereader.cpp" ] || [ ! -f "$ZAR/src/zarchivewriter.cpp" ]; then
  echo "ZArchive sources are missing; run Tools/linux/prepare-anyps5.sh first" >&2
  exit 1
fi

mkdir -p "$(dirname "$OUT")"
TMP_OBJ="$(mktemp -d)/sha_256.o"
trap 'rm -rf "$(dirname "$TMP_OBJ")"' EXIT
echo "== compiling zar-tool ($CXX)"
CC=${CC:-gcc}
"$CC" -std=c11 -O2 -c "$ZAR/src/sha_256.c" -o "$TMP_OBJ"
"$CXX" -std=c++20 -O2 -I "$ZAR/include" -I "$ZSTD/lib" \
  "$SRC" "$ZAR/src/zarchivereader.cpp" "$ZAR/src/zarchivewriter.cpp" "$TMP_OBJ" \
  -l:libzstd.so.1 -o "$OUT"
echo "== done: $OUT"
