#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! service postgresql status >/dev/null 2>&1; then
  echo "Starting PostgreSQL service..."
  sudo service postgresql start || service postgresql start
fi

echo "Applying migrations..."
.venv-wsl/bin/python manage.py migrate

echo "Starting LedgerFlow Expense Tracker at http://127.0.0.1:8000 ..."
exec .venv-wsl/bin/python manage.py runserver 0.0.0.0:8000
