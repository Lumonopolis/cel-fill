#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/web/vendor/cel-fill-core"
TSC="${TSC:-$(command -v tsc || true)}"
if [ -z "$TSC" ]; then
  TSC="npx tsc"
fi
rm -rf "$OUT"
mkdir -p "$OUT"
(cd "$ROOT/packages/cel-fill-core" && $TSC --outDir "$OUT" --declaration false --declarationMap false --sourceMap false)
cp "$ROOT/packages/cel-fill-core/src/cel_fill_accel.wasm" "$OUT/cel_fill_accel.wasm"
ls -lh "$OUT"
