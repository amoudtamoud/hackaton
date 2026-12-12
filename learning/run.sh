#!/usr/bin/env bash
# Learnova hackathon runner — see README.md for details.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cmd="${1:-help}"

case "$cmd" in
  up)        docker compose -f "$ROOT/docker-compose.yml" up -d --build ;;
  down)      docker compose -f "$ROOT/docker-compose.yml" down ;;
  init)
    docker compose -f "$ROOT/docker-compose.yml" up -d db
    docker compose -f "$ROOT/docker-compose.yml" up -d --build backend
    echo "Waiting for backend to boot..."
    for i in $(seq 1 60); do
      if curl -s http://localhost:8080/api/health >/dev/null; then break; fi
      sleep 2
    done
    # log in as Training, call /api/admin/initialize
    TOKEN=$(curl -s -X POST http://localhost:8080/api/session \
      -H 'Content-Type: application/json' \
      -d '{"email":"pedro.almeida.luar.00030@example.invalid","role":"Training"}' | jq -r .token)
    curl -s -X POST http://localhost:8080/api/admin/initialize \
      -H "Authorization: Bearer $TOKEN" | jq
    ;;
  test)
    cd "$ROOT/backend"
    ./mvnw -q -Dspring.profiles.active=h2 test
    ;;
  restore)
    TOKEN=$(curl -s -X POST http://localhost:8080/api/session \
      -H 'Content-Type: application/json' \
      -d '{"email":"pedro.almeida.luar.00030@example.invalid","role":"Training"}' | jq -r .token)
    curl -s -X POST http://localhost:8080/api/admin/restore \
      -H "Authorization: Bearer $TOKEN" | jq
    ;;
  profile)
    python3 -I "$ROOT/scripts/profile_data.py"
    ;;
  help|*)
    cat <<'MSG'
Learnova hackathon runner
  ./run.sh up        start db + backend + frontend
  ./run.sh init      bring up, then POST /api/admin/initialize as Training
  ./run.sh test      run backend tests (H2 profile)
  ./run.sh restore   POST /api/admin/restore
  ./run.sh profile   re-run the data profiler
  ./run.sh down      stop stack
MSG
    ;;
esac
