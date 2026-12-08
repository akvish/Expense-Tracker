$ErrorActionPreference = "Stop"

Write-Host "Applying PostgreSQL database migrations..."
.\.venv\Scripts\python.exe manage.py migrate

Write-Host "Starting LedgerFlow Expense Tracker at http://127.0.0.1:8000 ..."
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
