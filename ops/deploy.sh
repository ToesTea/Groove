#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ -s .env ]] || { echo 'Configure .env first'; exit 1; }
grep -qE '^GROOVE_ORIGIN=https://' .env || { echo 'Use an HTTPS origin'; exit 1; }
docker compose config --quiet
docker compose build --pull app
if [[ -n $(docker compose ps -q app) ]]; then docker compose exec -T app python -m backend.db; fi
docker compose up -d --wait
docker compose ps
