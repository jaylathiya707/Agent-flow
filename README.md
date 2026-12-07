# AgentFlow

**A Reliability-Aware Multi-Agent AI Orchestration Platform with Adaptive Task Planning, Tool Integration, and Human-in-the-Loop Verification.**

> **Current Status — Phase 5: Intelligent Planner Agent**
> This repository includes the Phase 1–4 foundation, PostgreSQL + Alembic persistence, Project/Task/Dashboard modules, and Argon2id + JWT authentication, plus the Phase 5 modular Intelligent Planner Agent (`ai_engine/planner/`), provider-independent LLM abstraction with deterministic fallback, DAG dependency validation, persistent planning sessions, and human-in-the-loop plan approval UI. Multi-agent LangGraph execution remains deferred to later phases.

---

## Repository Structure

```text
Agent Flow/
├── ai_engine/          # Reserved for future LangGraph orchestration engine
├── backend/            # Python + FastAPI backend service
│   ├── app/
│   │   ├── api/routes/ # HTTP route handlers (/api/health)
│   │   ├── core/       # Typed settings and configuration
│   │   └── main.py     # FastAPI application factory
│   ├── requirements.txt
│   └── requirements-dev.txt
├── database/           # Reserved for PostgreSQL + pgvector schemas & migrations
├── docker/             # Reserved for Dockerfiles & compose files
├── docs/               # Architecture decision docs
├── frontend/           # React + TypeScript + Vite + Tailwind CSS client
├── tests/              # Monorepo test suite
├── .env.example        # Environment variable template
└── .gitignore
```

## Technology Stack

- **Frontend:** React, TypeScript, Vite, Tailwind CSS v4
- **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic Settings, SQLAlchemy 2.0, Alembic, PostgreSQL (`psycopg`)
- **Future Phases:** LangGraph (`ai_engine`), `pgvector` (`database`), Redis, Celery, Docker

---

## Local Setup & Running Locally

### 1. Environment Configuration

Copy `.env.example` to `.env` at the repository root if you want to customize defaults:

```powershell
Copy-Item .env.example .env
```

### 2. Run the Backend (FastAPI)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Verify the health-check endpoint:
- Endpoint: `http://127.0.0.1:8000/api/health`
- Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`

### 3. Run the Frontend (React + Vite)

In a separate terminal from the repository root:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser. Vite proxies `/api/*` requests to `http://127.0.0.1:8000` by default.

---

## Running Tests

From the repository root (with the backend virtual environment active):

```powershell
.\backend\.venv\Scripts\python.exe -m pytest tests
```

Frontend type-checking and production build verification:

```powershell
cd frontend
npm run build
```

---

## Architectural Highlights

See [docs/architecture.md](docs/architecture.md), [docs/api.md](docs/api.md), [docs/phase3-report.md](docs/phase3-report.md), [docs/phase4-report.md](docs/phase4-report.md), and [docs/phase5-report.md](docs/phase5-report.md) for detailed architecture, REST endpoint contracts, and phase implementation reports.
