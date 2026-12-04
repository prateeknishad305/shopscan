#!/bin/sh
cd /workspace
./scripts/ensure_deps.sh || exit 1
exec python3 -u -m shopscan.cli discover --target 20000 --concurrency 60 --rate 60
