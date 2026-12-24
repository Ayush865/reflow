#!/usr/bin/env bash
# Run tests against a throwaway copy of the stack: own project name, ports and volumes, so it can
# never touch the data of the stack you use. Usage: scripts/test-stack.sh integration|e2e
set -euo pipefail
cd "$(dirname "$0")/.."

export COMPOSE_PROJECT_NAME=reflow-test COMPOSE_FILE=docker-compose.yml:docker-compose.test.yml
export UI_PORT=3490 API_PORT=8490 NESSIE_PORT=19190 MINIO_PORT=9490 MINIO_CONSOLE_PORT=9491 POSTGRES_PORT=5490
export POSTGRES_USER=reflow POSTGRES_PASSWORD=test-only S3_ACCESS_KEY=reflowtest S3_SECRET_KEY=test-only-secret

cleanup() {
  code=$?
  if [[ $code != 0 ]]; then docker compose logs --tail 80 api worker nessie || true; fi
  [[ "${KEEP_STACK:-}" == 1 ]] || docker compose --profile tests down --volumes --timeout 10
  exit "$code"
}
trap cleanup EXIT

suite=${1:-}; shift || true
case "$suite" in
  integration)
    docker compose build tests migrate
    docker compose run --rm tests pytest -q "${@:-tests/integration}"
    ;;
  e2e)
    docker compose up --build --detach --wait --wait-timeout 600 api worker
    cd backend
    REFLOW_E2E_API=http://127.0.0.1:$API_PORT uv run pytest -q "${@:-tests/e2e}"
    ;;
  *) echo "Usage: $0 integration|e2e [test files and pytest options]"; exit 2 ;;
esac
