#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "\${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew is required to install Lc0 automatically." >&2
  exit 1
fi

if ! command -v lc0 >/dev/null 2>&1; then
  echo "Lc0 not found; installing the Homebrew build (Metal backend enabled on supported macOS versions)..."
  brew install lc0
fi

LC0_BIN="$(command -v lc0)"
STOCKFISH_BIN="\${STOCKFISH_BIN:-src/stockfish}"

if [[ ! -x "$STOCKFISH_BIN" ]]; then
  echo "Stockfish binary not found or not executable: $STOCKFISH_BIN" >&2
  echo "Set STOCKFISH_BIN to your optimized Stockfish binary." >&2
  exit 1
fi

if [[ -n "\${LC0_WEIGHTS:-}" ]]; then
  LC0_WEIGHTS="$(cd "$(dirname "$LC0_WEIGHTS")" && pwd)/$(basename "$LC0_WEIGHTS")"
else
  LC0_PREFIX="$(brew --prefix lc0)"
  LC0_WEIGHTS=""
  for candidate in "$LC0_PREFIX/libexec/42850.pb.gz" "$LC0_PREFIX"/libexec/*.pb.gz; do
    if [[ -f "$candidate" ]]; then
      LC0_WEIGHTS="$candidate"
      break
    fi
  done
fi

if [[ -z "$LC0_WEIGHTS" || ! -f "$LC0_WEIGHTS" ]]; then
  echo "Could not locate Lc0 weights. Set LC0_WEIGHTS to a valid .pb.gz network file." >&2
  exit 1
fi

python3 research/make_opening_book.py
OUT="\${OUT:-research/results/m1-portfolio-$(date -u +%Y%m%dT%H%M%SZ).json}"

python3 research/run_suite.py \
  --epd research/openings.epd \
  --engine "stockfish=$STOCKFISH_BIN" \
  --engine "lc0=$LC0_BIN" \
  --engine-option "lc0:Backend=metal" \
  --engine-option "lc0:WeightsFile=$LC0_WEIGHTS" \
  --multipv 5 \
  --total-budget-ms 6000 \
  --threads 1 \
  --hash-mb 256 \
  --timeout 60 \
  --output "$OUT"

echo "Portfolio analysis saved to: $OUT"
