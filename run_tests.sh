#!/usr/bin/env bash
# Run every test. Standard library only.
set -euo pipefail
cd "$(dirname "$0")"
python3 -m unittest discover -s . -p 'test_*.py' -t . "$@"
