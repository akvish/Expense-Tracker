# LedgerFlow — Local Expense Tracker (Django + PostgreSQL)

A locally hosted expense tracking web application built with **Python + Django** on the backend and **PostgreSQL** for persistent expense, category, and budget memory.

## Features
- **Persistent PostgreSQL Memory**: Stores all expenses, custom categories, per-category monthly budgets, overall monthly budget, and currency preference.
- **Interactive Dashboard**:
  - Monthly & All-Time views with month-over-month spend comparison
  - Overall and per-category budget progress bars
  - Interactive SVG **Daily / 6-Month Spending Trend** chart with hover tooltips
  - Interactive SVG **Category Breakdown** donut chart (click any category to filter)
- **Fast Entry & Full Management**:
  - Inline **Quick Add** bar plus a full **Add/Edit Modal** (with notes & recurring flag)
  - Search by title/notes, filter by category, payment method, and recurring status
  - Custom category manager (name, color, monthly budget)
  - **CSV Export** matching your active filters
  - Light / Dark theme toggle

## Prerequisites
- **Python 3.11+**
- **PostgreSQL 14+** (either via **Docker Desktop** using the included `docker-compose.yml`, or a local PostgreSQL installation)

## Quick Start (Recommended: Docker PostgreSQL + Local Django)

1. **Start PostgreSQL with persistent volume**:
   ```powershell
   docker compose up -d
   ```
   Wait a few seconds until the `expense_tracker_postgres` container is healthy.

2. **Activate the virtual environment** (already created in `.venv`, or create/install if needed):
   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```
   If setting up fresh:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

3. **Run migrations & start the local server**:
   ```powershell
   python manage.py migrate
   python manage.py runserver
   ```
   Or simply run:
   ```powershell
   .\run_local.ps1
   ```

4. **Open the app** in your browser at:
   `http://127.0.0.1:8000/`

## Running on WSL (Ubuntu)
PostgreSQL 14 and `.venv-wsl` are configured inside the `Ubuntu` WSL2 distro. To start PostgreSQL and the Django server from PowerShell:
```powershell
wsl -d Ubuntu -u root --cd "c:\Users\.......\Expense Tracker" -- bash run_wsl.sh
```
Or from inside WSL Ubuntu:
```bash
sudo ./run_wsl.sh
```

## Using an Existing Local PostgreSQL Installation (Without Docker)
1. Create a database and user in PostgreSQL:
   ```sql
   CREATE USER expense_user WITH PASSWORD 'expense_pass';
   CREATE DATABASE expense_tracker OWNER expense_user;
   ```
2. Update `.env` (copied from `.env.example`) if your host, port, username, password, or database name differ.
3. Run `python manage.py migrate` and `python manage.py runserver`.

## Running Tests & Django Admin
- Run the test suite (uses PostgreSQL):
  ```powershell
  .\.venv\Scripts\python.exe manage.py test
  ```
- Create a Django Admin superuser (optional):
  ```powershell
  .\.venv\Scripts\python.exe manage.py createsuperuser
  ```
  Then visit `http://127.0.0.1:8000/admin/`.
