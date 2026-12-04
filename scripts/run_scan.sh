#!/bin/sh
cd /workspace
./scripts/ensure_deps.sh || exit 1
exec python3 -u -m shopscan.cli scan --limit 6000 --concurrency 10
