# CLAUDE.md

Guidance for coding agents working in this repository.

## Project Overview

DataChat v3 is a local-first full-stack data analysis web app built on FastAPI, DuckDB, an isolated Python analytics sandbox (`pandas`/`numpy`/`scipy`), multi-provider LLM support (Google Gemini Interactions API, local Ollama, OpenAI-compatible APIs), React 18, TypeScript, Tailwind CSS, and tree-shaken Apache ECharts.

## Commands

```bash
# Backend deps
uv venv .venv
uv pip install --python .venv/Scripts/python.exe -r backend/requirements.txt

# Backend server (port 8090)
cd backend
../.venv/Scripts/uvicorn.exe main:app --reload --port 8090

# Backend tests
PYTHONPATH=backend .venv/Scripts/pytest.exe -v backend/tests/test_datachat.py

# Frontend dev & build
cd frontend
npm install
npm run dev    # port 5173 (proxies /api -> 127.0.0.1:8090)
npm run build  # tsc && vite build (code-split chunks)
```

## Key Modules

- `backend/config.py`: Dynamic settings (`backend/data/settings.json` + env fallback) for Gemini, Ollama, and OpenAI-compatible providers with secret masking.
- `backend/services/storage.py`: Persistent per-session directories (`backend/data/sessions/<uuid>/data.duckdb` + `meta.json`), UUID validation, locking, message pin/delete.
- `backend/services/ingest.py`: Lossless import (CSV/TSV/Excel/Parquet/JSON/SQLite/SQL dump, clipboard paste, SSRF-protected URL/Google Sheets, read-only Postgres/MySQL/SQLite snapshot), German/English number & date normalization, DuckDB `SUMMARIZE`, JOIN inference, Data Health scoring, and demo dataset.
- `backend/services/sql_guard.py`: Two-layer SQL sandbox (`sqlglot` AST validation + `read_only=True` + `SET enable_external_access = false` + `threading.Timer` interrupt).
- `backend/services/python_sandbox.py` & `python_worker.py`: AST-validated, secret-free subprocess sandbox (`pd`, `np`, `scipy.stats`, read-only `query(sql)`).
- `backend/services/stat_tools.py`: `compare_groups`/`compare_shares` (Welch, Rangtest, Effektstärke, korrigierte Paarvergleiche) for the agent tool `compare_groups` and the frontend `StatCard`.
- `backend/services/sql_hints.py`: Hints returned to the agent with each SQL result (similar values for filters without match, JOIN fan-out, AVG over `*_pct`, incomplete last month).
- `backend/services/sandbox_policy.py`: Import/attribute allowlist and runtime audit hook (no file, network or process access) shared by `python_sandbox.py` and `python_worker.py`.
- `backend/services/chart.py`: Auto-detection of KPI, Bar, Horizontal Bar, Auto-Pivot Stacked Bar, Line, Area, Dual-Axis Combo, Pie, Scatter, and Heatmap with unit inference (`currency`, `percent`, `number`).
- `backend/services/agent.py`: Multi-provider streaming tool loop (`inspect_column`, `run_sql`, `run_python`) with multi-artifact responses and self-correction.
- `frontend/src/components/`: `ChartView.tsx` (Apache ECharts + PNG export), `ExamplesShowcase.tsx` (Landing Examples tab & scroll preview with 1-click live demo execution), `UploadZone.tsx` (4-tab multi-source import), `Sidebar.tsx` (sessions, schema, Data Health, semantic rules), `AnswerCard.tsx` (multi-artifact, pin/delete/rerun), `SettingsModal.tsx`, `ReportModal.tsx` (pinned HTML/PDF export).
