#!/usr/bin/env bash
# Download the Cityflo take-home data into bundle/data/ (git-ignored).
# The raw tickets contain (synthetic) rider PII, so they are not committed to this
# public repo. Verifies the files match the versions this project was built on.
set -euo pipefail
cd "$(dirname "$0")/.."
BASE="https://careers.cityflo.com/takehomes/senior-product-engineer"
mkdir -p bundle/data
for f in data/tickets.jsonl data/trips.csv; do
  curl -sSfL -o "bundle/$f" "$BASE/$f"
done
shasum -a 256 -c - <<'SUMS'
37a9dc779292f752613569f15492fbecbfb18faadacc98720c0e0a35ecc237d1  bundle/data/tickets.jsonl
2f2b5c4c8925c6f31c63057d1c8de7f9fa14fae5097f386fcbc215f4fb3d748c  bundle/data/trips.csv
SUMS
