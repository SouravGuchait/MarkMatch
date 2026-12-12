#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
env_file="${MARKMATCH_ENV_FILE:-$HOME/.config/env_vars/mark_match/.env}"

compose() {
  docker compose --env-file "$env_file" "$@"
}

service_row() {
  local service="$1"
  compose ps -a --format '{{.Service}} {{.State}} {{.Health}}' | awk -v service="$service" '$1 == service { print }'
}

require_state() {
  local service="$1"
  local expected="$2"
  local row
  row="$(service_row "$service")"
  if [[ "$row" != "$service $expected"* ]]; then
    echo "Expected ${service} to be ${expected}, saw: ${row:-missing}" >&2
    compose ps >&2
    exit 1
  fi
}

wait_for_ready() {
  local attempt body
  for attempt in $(seq 1 60); do
    if body="$(curl -fsS http://127.0.0.1:8000/ready)"; then
      if grep -q '"status":"ok"' <<<"$body"; then
        return 0
      fi
    fi
    sleep 2
  done
  echo "ready did not return ok" >&2
  compose logs api >&2 || true
  exit 1
}

mysql_root() {
  compose exec -T mysql bash -c "mysql --protocol=TCP -h127.0.0.1 -uroot -p\"\$MYSQL_ROOT_PASSWORD\" markmatch -e \"$1\""
}

echo "Checking service states"
for _ in $(seq 1 30); do
  if [[ "$(service_row worker-ingest)" == worker-ingest\ running* && "$(service_row streamlit)" == streamlit\ running* ]]; then
    break
  fi
  sleep 2
done
require_state mysql "running healthy"
require_state redis "running healthy"
require_state rabbitmq "running healthy"
require_state api "running healthy"
require_state migrate "exited"
require_state worker-ingest "running"
require_state worker-investigate "running"
require_state mcp "running"
require_state streamlit "running"

migrate_id="$(compose ps -aq migrate)"
migrate_code="$(docker inspect -f '{{.State.ExitCode}}' "$migrate_id")"
if [[ "$migrate_code" != "0" ]]; then
  echo "migrate exit ${migrate_code}" >&2
  compose logs migrate >&2 || true
  exit 1
fi

wait_for_ready

echo "Checking mcp_ro grants"
compose exec -T mysql bash -c 'mysql --protocol=TCP -h127.0.0.1 -umcp_ro -p"$MCP_RO_PASSWORD" markmatch -e "SELECT source, ccy, rate_date, rate FROM v_fx_rates LIMIT 1"'
base_output="$(compose exec -T mysql bash -c 'mysql --protocol=TCP -h127.0.0.1 -umcp_ro -p"$MCP_RO_PASSWORD" markmatch -e "SELECT source FROM fx_rates LIMIT 1"' 2>&1)" || true
if ! grep -Eq "1142|command denied" <<<"$base_output"; then
  echo "mcp_ro base-table read was not denied: ${base_output}" >&2
  exit 1
fi

echo "Checking audit trigger and active investigation uniqueness"
hash_pad="$(printf 'c%.0s' {1..64})"
zero_pad="$(printf '0%.0s' {1..64})"
mysql_root "DELETE FROM investigations WHERE break_id='BRK-STACK'; DELETE FROM breaks WHERE break_id='BRK-STACK'; DELETE FROM users WHERE user_id='22222222-2222-2222-2222-222222222222'; DELETE FROM dataset_meta WHERE dataset_id='DS-STACK'; DELETE FROM counterparties WHERE cpty_id='CP-STACK'; DELETE FROM market_data_snapshots WHERE snapshot_id='${hash_pad}';"
mysql_root "INSERT INTO market_data_snapshots (snapshot_id, provider, asset_class, start_date, end_date, content_sha256, permission_status) VALUES ('${hash_pad}', 'synthetic_fixture', 'forex', '2026-02-27', '2026-03-06', '${hash_pad}', 'not_applicable');"
mysql_root "INSERT INTO dataset_meta (dataset_id, generator_seed, market_data_mode, market_snapshot_id, manifest_sha256, loaded_at) VALUES ('DS-STACK', 20260101, 'synthetic_fixture', '${hash_pad}', '${zero_pad}', UTC_TIMESTAMP(6));"
mysql_root "INSERT INTO counterparties (cpty_id, name, statement_fx_source, valuation_method) VALUES ('CP-STACK', 'Stack', 'WMR_1600', 'OIS_DISC');"
mysql_root "INSERT INTO users (user_id, username, email, password_hash, role, password_changed_at, created_at) VALUES ('22222222-2222-2222-2222-222222222222', 'stackcheck', 'stackcheck@example.com', 'hash', 'analyst', UTC_TIMESTAMP(6), UTC_TIMESTAMP(6));"
mysql_root "INSERT INTO breaks (break_id, cpty_id, trade_id, cpty_ref, line_key, val_date, side, internal_mtm_usd, cpty_mtm_usd, abs_diff_usd, pct_diff, candidate_flags, gate_required, dataset_id, detected_at) VALUES ('BRK-STACK', 'CP-STACK', NULL, 'REF-STACK', 'REF-STACK', '2026-03-02', 'MISSING_INTERNAL', NULL, 1.0000, 1.0000, NULL, JSON_ARRAY(), 1, 'DS-STACK', UTC_TIMESTAMP(6));"
mysql_root "INSERT INTO investigations (investigation_id, break_id, status, created_by, created_at, updated_at) VALUES ('33333333-3333-3333-3333-333333333333', 'BRK-STACK', 'QUEUED', '22222222-2222-2222-2222-222222222222', UTC_TIMESTAMP(6), UTC_TIMESTAMP(6));"
mysql_root "INSERT INTO audit_chain_heads (chain_id, last_seq, last_hash, updated_at) VALUES ('stack', 1, '${hash_pad}', UTC_TIMESTAMP(6));"
mysql_root "INSERT INTO audit_log (chain_id, seq, ts, investigation_id, actor, event_type, payload_canonical, prev_hash, hash) VALUES ('stack', 1, UTC_TIMESTAMP(6), NULL, 'root', 'test', '{}', '${zero_pad}', '${hash_pad}');"

set +e
update_output="$(mysql_root "UPDATE audit_log SET event_type='tamper' WHERE chain_id='stack' AND seq=1;" 2>&1)"
update_code=$?
duplicate_output="$(mysql_root "INSERT INTO investigations (investigation_id, break_id, status, created_by, created_at, updated_at) VALUES ('44444444-4444-4444-4444-444444444444', 'BRK-STACK', 'QUEUED', '22222222-2222-2222-2222-222222222222', UTC_TIMESTAMP(6), UTC_TIMESTAMP(6));" 2>&1)"
duplicate_code=$?
set -e

if [[ "$update_code" -eq 0 ]] || ! grep -q "audit_log is append-only" <<<"$update_output"; then
  echo "audit update did not raise the trigger: ${update_output}" >&2
  exit 1
fi
if [[ "$duplicate_code" -eq 0 ]] || ! grep -q "uq_active_break" <<<"$duplicate_output"; then
  echo "second active investigation was not rejected: ${duplicate_output}" >&2
  exit 1
fi

echo "Stack checks passed"
