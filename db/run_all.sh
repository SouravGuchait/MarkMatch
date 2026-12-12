#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
env_file="${MARKMATCH_ENV_FILE:-$HOME/.config/env_vars/mark_match/.env}"
if [[ ! -f "$env_file" ]]; then
  echo "Missing env file: $env_file" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source /dev/stdin <<EOF
$(grep -E '^[A-Z0-9_]+=' "$env_file" | sed -E 's/[[:space:]]+#.*$//')
EOF
set +a

docker compose --env-file "$env_file" run --rm --no-deps \
  --entrypoint python \
  -v "${root}/db/schema_checks.py:/tmp/schema_checks.py:ro" \
  -e MARKMATCH_DB_HOST=mysql \
  -e MYSQL_ROOT_PASSWORD \
  -e MIGRATOR_PASSWORD \
  -e APP_RW_PASSWORD \
  -e LOADER_RW_PASSWORD \
  -e MCP_RO_PASSWORD \
  migrate \
  /tmp/schema_checks.py
