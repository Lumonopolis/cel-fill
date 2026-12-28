#!/usr/bin/env bash
# Export a clean standalone public tree for github.com/Lumonopolis/cel-fill from tracked files.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PROJ="$(cd "$HERE/.." && pwd)"
OUT="${1:?usage: export_public.sh OUT_DIR}"

rm -rf "$OUT"
mkdir -p "$OUT"

cd "$PROJ"
# Copy tracked files under this project, excluding internal benchmark artifacts & compiled binaries.
git ls-files -- . \
  | grep -vE '^(bench/results/|scripts/export_public\.sh$)' \
  | grep -vE '(\.so$|\.dylib$|\.dll$|__pycache__/|\.pytest_cache/|node_modules/|dist/)' \
  | sort -u > "$OUT/.files"

while IFS= read -r f; do
  mkdir -p "$OUT/$(dirname "$f")"
  cp "$PROJ/$f" "$OUT/$f"
done < "$OUT/.files"
rm "$OUT/.files"

echo "Exported clean public tree to $OUT ($(find "$OUT" -type f | wc -l | tr -d ' ') files)"
