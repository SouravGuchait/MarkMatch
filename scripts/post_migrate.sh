#!/bin/bash
set -euo pipefail

cd /app
mysql --protocol=TCP -h "${MYSQL_HOST:-127.0.0.1}" -uroot < db/post_migrate/001_post_migrate.sql
