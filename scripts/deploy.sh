#!/usr/bin/env bash
# Deploys the latest main on this server. Run by the CI runner, or by hand.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

git fetch origin main
git checkout main
git reset --hard origin/main

cd learning
docker compose up -d --build

echo "Waiting for backend..."
for _ in $(seq 1 60); do
  curl -fs http://localhost:8080/api/health >/dev/null && { echo "Deploy OK"; exit 0; }
  sleep 2
done
echo "Backend did not become healthy" >&2
docker compose logs --tail=50 backend >&2
exit 1
