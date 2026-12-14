#!/usr/bin/env bash
# Build the Lambda deployment package: build/cafe-lambda.zip
#
# Usage:  scripts/build.sh "<path to the class cafe-app folder>"
#
# The folder must contain cafe/css and cafe/images (the unzipped cafe.zip). The
# css and images belong to the course material, so they are copied into the
# package at build time and are not stored in this repository.
set -euo pipefail

SRC="${1:?Usage: scripts/build.sh <path to the unzipped cafe-app folder>}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$HERE/build"

for d in cafe/css cafe/images; do
  [ -d "$SRC/$d" ] || { echo "Missing folder: $SRC/$d" >&2; exit 1; }
done

rm -rf "$OUT"
mkdir -p "$OUT/package/static"
cp "$HERE/lambda_function.py" "$OUT/package/"
cp -R "$SRC/cafe/css" "$SRC/cafe/images" "$OUT/package/static/"
find "$OUT/package" -name '.DS_Store' -delete

(cd "$OUT/package" && zip -q -r -X "$OUT/cafe-lambda.zip" .)
echo "Built $OUT/cafe-lambda.zip ($(du -h "$OUT/cafe-lambda.zip" | cut -f1))"
unzip -l "$OUT/cafe-lambda.zip" | tail -n 1
