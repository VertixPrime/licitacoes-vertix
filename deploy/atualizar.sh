#!/usr/bin/env bash
# Atualiza a partir do GitHub e reconstrói os containers.
set -euo pipefail
cd "$(dirname "$0")/.."
git pull --ff-only
docker compose up -d --build
docker compose ps
