#!/usr/bin/env bash

mm_env_file() {
  printf '%s\n' "${MARKMATCH_ENV_FILE:-$HOME/.config/env_vars/mark_match/.env}"
}

mm_compose() {
  local env_file
  env_file="$(mm_env_file)"
  if [[ ! -f "$env_file" ]]; then
    echo "Missing env file: $env_file" >&2
    return 1
  fi
  docker compose --env-file "$env_file" "$@"
}

mm_require_keys() {
  local env_file key missing
  env_file="$(mm_env_file)"
  missing=0
  local -a required=(
    MYSQL_ROOT_PASSWORD
    MIGRATOR_PASSWORD
    APP_RW_PASSWORD
    MCP_RO_PASSWORD
    LOADER_RW_PASSWORD
    DATABASE_URL
    ASYNC_DATABASE_URL
    MIGRATOR_DATABASE_URL
    LOADER_DATABASE_URL
    MCP_DATABASE_URL
    REDIS_PASSWORD
    REDIS_URL
    RABBITMQ_DEFAULT_USER
    RABBITMQ_DEFAULT_PASS
    AMQP_URL
    JWT_SECRET
    SESSION_SECRET
    MCP_SERVICE_TOKEN
    CORS_ORIGINS
    RATE_LIMIT_LOGIN_PER_MINUTE
    RATE_LIMIT_INVESTIGATIONS_PER_MINUTE
    API_BASE_URL
    PINECONE_INDEX
    PINECONE_NAMESPACE
    EMBED_MODEL
    EMBED_DIM
  )
  local -a present=(
    LLM_API_KEY
    EMBEDDING_API_KEY
    PINECONE_API_KEY
  )
  for key in "${required[@]}"; do
    if ! grep -Eq "^${key}=[^[:space:]#].*" "$env_file"; then
      echo "Missing ${key} in ${env_file}" >&2
      missing=1
    fi
  done
  for key in "${present[@]}"; do
    if ! grep -Eq "^${key}=" "$env_file"; then
      echo "Missing ${key} in ${env_file}" >&2
      missing=1
    fi
  done
  return "$missing"
}

mm_up() {
  mm_require_keys || return 1
  mm_compose up -d --wait "$@"
}

mm_down() {
  mm_compose down "$@"
}

mm_restart() {
  mm_compose restart "$@"
}

mm_build() {
  mm_compose build "$@"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  set -euo pipefail
  cmd="${1:-}"
  shift || true
  case "$cmd" in
    up) mm_up "$@" ;;
    down) mm_down "$@" ;;
    restart) mm_restart "$@" ;;
    build) mm_build "$@" ;;
    *)
      echo "usage: scripts/compose.sh up|down|restart|build" >&2
      exit 2
      ;;
  esac
fi
