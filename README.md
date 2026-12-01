# Exyu

Social media analytics dashboard — Flask + SQLite + Chart.js.
Features: dashboard KPIs & charts, post search & sorting, audience insights, competitor benchmarking, CSV import/export,
dark/light theme, responsive layout. Demo data is generated on first run; import your own CSV in **Reports**.

## Run in VS Code
1. Open this folder in VS Code (File → Open Folder).
2. Open a terminal (Ctrl+`) and create a virtual environment:
   - Windows: `python -m venv venv` then `venv\Scripts\activate`
     (PowerShell blocked? run `Set-ExecutionPolicy -Scope Process Bypass` first)
   - Mac/Linux: `python3 -m venv venv` then `source venv/bin/activate`
3. `pip install -r requirements.txt`
4. `python app.py` → open http://127.0.0.1:5000

Needs internet once per page load (Chart.js is loaded from a CDN).

## Tests
```
pip install -r requirements-dev.txt
pytest
```

## Deploy to Render
1. Push this project to a GitHub repository.
2. In Render, choose **New → Blueprint** and connect the repository.
3. Confirm the settings from `render.yaml` and deploy. The configured persistent disk keeps the SQLite database across deploys.

The persistent disk requires a paid Render web service. Keep the service to one instance; SQLite on a disk cannot be shared across multiple instances.

**Before using real or private data:** the CSV import and reset API endpoints currently have no authentication, so anyone who can reach the site can change its data.

## Deploy to Vercel (demo)
1. Push this project to a GitHub repository.
2. In Vercel, choose **Add New → Project**, import the repository, and deploy with the detected Python configuration.
3. Vercel uses `api/index.py` as the Flask function and `vercel.json` to route requests to it.

This demo stores SQLite data under `/tmp`. Vercel's serverless filesystem is temporary and may be different between function instances, so CSV imports and resets are not durable. Use a hosted database such as PostgreSQL before relying on saved data.

## CSV format
```
date,followers,reach,views,engagement
2026-01-01,12000,3100,9400,6.8
```

## Structure
- `app.py` – Flask app factory, SQLite schema/seed, JSON API
- `templates/index.html`, `static/app.js`, `static/style.css` – frontend
- `tests/test_app.py` – API tests
- `instance/exyu.db` – created automatically (delete it to reset everything)
