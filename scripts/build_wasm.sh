#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CLANG="${CLANG:-$(command -v clang-23 || command -v /opt/homebrew/opt/llvm/bin/clang || command -v clang || true)}"
if [ -z "$CLANG" ]; then
  echo "Error: clang not found. Install LLVM clang (e.g. brew install llvm or apt install clang)." >&2
  exit 1
fi
WASM_LD="${WASM_LD:-$(command -v wasm-ld || command -v /opt/homebrew/opt/lld/bin/wasm-ld || true)}"
if [ -z "$WASM_LD" ]; then
  echo "Error: wasm-ld not found. Install LLVM lld (e.g. brew install lld or apt install lld)." >&2
  exit 1
fi
SRC="$ROOT/python/cel_fill/_accel.c"
OUT="$ROOT/packages/cel-fill-core/src/cel_fill_accel.wasm"
OBJ="$(mktemp /tmp/cel_fill_accel.XXXXXX.o)"
trap 'rm -f "$OBJ"' EXIT

"$CLANG" --target=wasm32 -Os -msimd128 -mbulk-memory -ffp-contract=off -std=c99 -fno-builtin -fno-exceptions -nostdlib -Wall -Wextra -c "$SRC" -o "$OBJ"
"$WASM_LD" \
  --no-entry \
  --strip-all \
  --gc-sections \
  --initial-memory=1048576 \
  --export=cf_wasm_mark \
  --export=cf_wasm_reset \
  --export=cf_wasm_alloc \
  --export=cf_edt_sq \
  --export=cf_extract_ink \
  --export=cf_extract_kage_sen \
  --export=cf_segment_frame \
  --export=cf_segment_frame_barrier \
  --export=cf_compute_coarse_flow \
  --export=cf_flow_pyr_bytes \
  --export=cf_build_flow_pyr \
  --export=cf_compute_coarse_flow_pyr \
  --export=cf_region_stats_and_rag \
  --export=cf_open_areas \
  --export=cf_warped_overlap \
  --export=cf_compute_cel_shadow \
  "$OBJ" -o "$OUT"

chmod 644 "$OUT"
ls -lh "$OUT"
