#!/usr/bin/env bash
# Start everything needed for the full flow.
#
#   ./scripts/dev.sh up      infra + workers + the three Go services
#   ./scripts/dev.sh down    stop the Go services (containers keep running)
#   ./scripts/dev.sh status  what's actually up
#
# The Go services run on the host, not in compose: `runner` shells out to the
# local docker CLI to launch per-job sandboxes, so containerising it would
# mean mounting the docker socket and translating paths for no benefit.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PATH="/opt/homebrew/bin:$PATH"

RUN_DIR="$ROOT/.dev"
mkdir -p "$RUN_DIR"

# Compose hostnames (postgres, redis, minio) don't resolve from the host, so
# every host-run service needs the published-port form instead. Getting this
# wrong is the single most common way to waste ten minutes here.
host_url() { python3 -c "import sys;print(sys.argv[1].replace('@postgres:','@localhost:').replace('redis:6379','localhost:6379'))" "$1"; }

# Host-form URLs are exported ONLY for the Go services. They must never be
# in the environment during `docker compose up`: compose interpolation
# prefers the ambient environment over .env, so an exported
# REDIS_URL=redis://localhost:6379 would be injected into the containers,
# where "localhost" is the container itself. That silently breaks the
# workers while the host services look fine.
load_env_for_go() {
  set -a; source "$ROOT/.env"; set +a
  export DATABASE_URL="$(host_url "$DATABASE_URL")"
  export REDIS_URL="$(host_url "$REDIS_URL")"
  # The browser gets presigned URLs, so they must point at a host it can reach.
  export MINIO_ENDPOINT=localhost:9000
  export MINIO_PUBLIC_HOST=localhost:9000
}

# Just enough to read config, without rewriting anything.
db_url_for_migrate() {
  ( set -a; source "$ROOT/.env"; set +a; host_url "$DATABASE_URL" )
}
llm_configured() {
  ( set -a; source "$ROOT/.env"; set +a
    [ -n "${ANTHROPIC_API_KEY:-}" ] || [ -n "${LLM_API_KEY:-}" ] || [ "${LLM_PROVIDER:-anthropic}" != "anthropic" ] )
}

start_go() {
  # port "-" means the service doesn't listen (the orchestrator is a ticker).
  local name="$1" port="$2"; shift 2

  if [ "$port" = "-" ]; then
    if pgrep -f "go-build.*/$name\$|cmd/$name" >/dev/null 2>&1; then
      echo "  $name already running"
      return
    fi
  elif lsof -i ":$port" -sTCP:LISTEN -t >/dev/null 2>&1; then
    echo "  $name already listening on :$port"
    return
  fi

  # `env` rather than `KEY=v cmd`: assignments coming from variable expansion
  # are NOT re-parsed as assignments by bash, so the first one would be run
  # as the command name instead.
  # ${arr[@]+...} keeps `set -u` happy when the array is empty (bash 3.2).
  local port_env=()
  [ "$port" != "-" ] && port_env=(PORT="$port")
  ( nohup env ${port_env[@]+"${port_env[@]}"} "$@" go run "./cmd/$name" >"$RUN_DIR/$name.log" 2>&1 & )
  local where=" (log: .dev/$name.log)"
  [ "$port" != "-" ] && where=" -> :$port$where"
  echo "  $name$where"
}

case "${1:-up}" in
up)
  echo "1. infrastructure"
  docker compose up -d postgres redis minio egress-proxy >/dev/null
  until docker compose ps postgres --format '{{.Status}}' | grep -q healthy; do sleep 2; done
  echo "   postgres/redis/minio/egress-proxy healthy"

  echo "2. migrations"
  migrate -path gateway/migrations -database "$(db_url_for_migrate)" up 2>&1 | sed 's/^/   /' || true

  echo "3. workers"
  docker compose up -d worker-scrape worker-ml >/dev/null
  echo "   worker-scrape (scrape.light) + worker-ml (ml)"
  if ! llm_configured; then
    echo "   NOTE: no LLM credentials set — the connector builder will fail."
    echo "         Add to .env:  LLM_PROVIDER=openai"
    echo "                       LLM_BASE_URL=http://ollama:11434/v1"
    echo "                       LLM_MODEL=qwen2.5:3b"
    echo "         then: docker compose --profile local-llm up -d ollama && docker exec ollama ollama pull qwen2.5:3b"
  fi

  echo "4. go services"
  # Only now — after every compose command — switch to host-form URLs.
  load_env_for_go
  cd "$ROOT/gateway"
  # Both the api (probe grants, approvals) and the orchestrator (periodic
  # resync) write the allowlist, and they run with different CWDs — so the
  # path has to be absolute for both, not a relative default.
  egress_env=(
    ALLOWLIST_PATH="$ROOT/sandbox/egress/allowlist.txt"
    EGRESS_PROXY_CONTAINER=agentic-scrapper-egress-proxy-1
  )
  # The api reports this on the usage screen, so it reads the same variable
  # the runner enforces — a dashboard quoting a different number than the
  # sandbox actually gets would be worse than not quoting one.
  sandbox_memory=SANDBOX_MEMORY_LIMIT=2g
  start_go api 8081 "${egress_env[@]}" "$sandbox_memory"
  start_go orchestrator - "${egress_env[@]}"
  # Chromium (tier 2's fallback) crashes under ~512m on a real page —
  # "Page crashed" mid-render, which reads like a site problem rather than a
  # cap. Still bounded: a memory bomb dies, it just needs room for a browser
  # now that a browser actually runs here.
  start_go runner 8090 \
    SCRAPER_IMAGE=agentic-scrapper-worker-scrape \
    SANDBOX_NETWORK=agentic-scrapper_sandbox \
    HOST_SECCOMP_PATH="$ROOT/sandbox/seccomp.json" \
    "$sandbox_memory" \
    SANDBOX_JOB_TIMEOUT_SECONDS=120 \
    SANDBOX_PROXY_URL=http://egress-proxy:3128
  cd "$ROOT"

  sleep 6
  echo
  echo "ready:"
  curl -sS localhost:8081/health >/dev/null 2>&1 && echo "   api      http://localhost:8081  ok" || echo "   api      FAILED (see .dev/api.log)"
  curl -sS localhost:8090/health >/dev/null 2>&1 && echo "   runner   http://localhost:8090  ok" || echo "   runner   FAILED (see .dev/runner.log)"
  echo "   minio    http://localhost:9001 (console)"
  echo
  echo "next:  cd frontend && npm install && npm run dev   ->  http://localhost:5173"
  ;;

down)
  for port in 8081 8090; do
    lsof -i ":$port" -sTCP:LISTEN -t 2>/dev/null | xargs -r kill -9 2>/dev/null || true
  done
  pkill -9 -f "go-build.*/orchestrator$" 2>/dev/null || true
  pkill -9 -f "go run ./cmd/orchestrator" 2>/dev/null || true
  echo "go services stopped (containers still up — 'docker compose down' for those)"
  ;;

status)
  docker compose ps --format 'table {{.Service}}\t{{.Status}}'
  echo
  for p in 8081:api 8090:runner; do
    port="${p%%:*}"; name="${p##*:}"
    lsof -i ":$port" -sTCP:LISTEN -t >/dev/null 2>&1 && echo "$name: up (:$port)" || echo "$name: down"
  done
  pgrep -f "go-build.*/orchestrator$|cmd/orchestrator" >/dev/null && echo "orchestrator: up" || echo "orchestrator: down"
  ;;

*)
  echo "usage: $0 {up|down|status}" >&2; exit 1 ;;
esac
