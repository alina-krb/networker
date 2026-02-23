#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

python3 src/post_pipeline.py \
  --mode new \
  --activity-url "https://www.linkedin.com/in/alina-krasnobrizha-ph-d-854a08b9/recent-activity/all/" \
  --max-posts "${1:-30}"
