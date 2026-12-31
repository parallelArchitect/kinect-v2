#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="${1:-$ROOT/release/native}"

: "${VIRTUAL_ENV:?Activate your Python virtual environment first}"

DEST="$VIRTUAL_ENV/native"

echo "KINECTTRACE | Verifying native package"
(cd "$SRC" && sha256sum -c NATIVE_MANIFEST.sha256)

echo "KINECTTRACE | Installing native runtime"
mkdir -p "$DEST"
cp -a "$SRC/." "$DEST/"

echo "KINECTTRACE | Verifying installed runtime"
(cd "$DEST" && sha256sum -c NATIVE_MANIFEST.sha256)

echo "KINECTTRACE | NATIVE INSTALLATION: PASS"
