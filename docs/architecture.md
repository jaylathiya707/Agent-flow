# AgentFlow Architecture Decisions (Phase 1: Initial Foundation)

## 1. Monorepo Directory Separation

AgentFlow uses a modular monorepo layout to keep concerns cleanly separated while enabling coordinated local development and cross-service testing:

- `frontend/`: Standalone React + TypeScript + Vite + Tailwind CSS client.
- `backend/`: Standalone Python + FastAPI HTTP service and API boundary.
- `ai_engine/`: Reserved Python package for future LangGraph multi-agent graphs, adaptive planners, and verification nodes. Keeping it separate from `backend/` prevents orchestration state machines from becoming tightly coupled to HTTP transport code.
- `database/`: Reserved for future PostgreSQL + `pgvector` schema definitions and migrations.
- `tests/`: Monorepo-level test suite starting with backend API tests and expanding to integration and orchestration tests.
- `docs/`: Architecture decision records and system design documentation.
- `docker/`: Reserved for future service Dockerfiles and Docker Compose definitions.

## 2. Backend Architecture (FastAPI)

- **Application Factory (`create_app`)**: Instantiates FastAPI in a factory function (`backend/app/main.py`) so tests and future workers can initialize isolated app instances cleanly.
- **Typed Configuration (`pydantic-settings`)**: Runtime settings are centralized in `backend/app/core/config.py` with the `AGENTFLOW_` prefix and `.env` loading, ensuring zero hardcoded secrets or environment-specific URLs.
- **Versioned/Prefixed Routing (`/api`)**: All backend endpoints are mounted under `/api` (starting with `GET /api/health`), keeping API routes distinct from frontend routes and easy to reverse-proxy.
- **Explicit CORS Middleware**: CORS origins default to `http://localhost:5173` (Vite dev server) and are configurable via `AGENTFLOW_CORS_ORIGINS`.

## 3. Frontend Architecture (React + TypeScript + Tailwind CSS)

- **Vite Build & Dev Tooling**: Provides fast TypeScript compilation, hot module replacement, and a clean local development proxy.
- **Dual-Mode API Communication**:
  - In local development, Vite proxies `/api/*` requests directly to `http://127.0.0.1:8000` (configured in `frontend/vite.config.ts`).
  - A configurable `VITE_API_BASE_URL` environment variable is supported in `frontend/src/lib/api.ts` so the frontend can target any backend origin without code changes.
- **Typed API Client (`frontend/src/lib/api.ts`)**: Isolates HTTP fetch logic, error handling, and response types (`HealthStatus`) from UI components.

## 4. Phase 2 — PostgreSQL Persistence & Migrations

- **Driver & ORM**: Uses SQLAlchemy 2.0 (`Mapped`, `mapped_column`, `DeclarativeBase`) with `psycopg` v3 (`postgresql+psycopg://`) for native synchronous PostgreSQL execution.
- **Separation of Concerns**:
  - `backend/app/db/base.py`: `DeclarativeBase` with deterministic constraint naming conventions (`pk_`, `fk_`, `uq_`, `ix_`) and `TimestampMixin` enforcing timezone-aware UTC `created_at` / `updated_at` timestamps.
  - `backend/app/db/session.py`: Lazy-initialized engine and `sessionmaker` with `pool_pre_ping=True`, `get_db()` dependency yielding request-scoped sessions with rollback-on-error and clean HTTP `503` handling when unconfigured or unreachable.
  - `backend/app/db/health.py`: Isolated `SELECT 1` connectivity probe backing `GET /api/health/db` without leaking connection strings or credentials.
- **Domain Model Roadmap**:
  - Implemented in Phase 2: `User`, `Project`, `Task` (`backend/app/models/` and `backend/app/schemas/`).
  - Planned for Phase 3+: `Subtask`, `Agent`, `Execution`, `AgentMessage`, `Tool`, `Approval`, `Memory`, `Document`, `ExecutionLog`, `Evaluation`.
- **Schema Versioning**: Alembic (`backend/alembic.ini`, `backend/alembic/env.py`) loads `DATABASE_URL` / `AGENTFLOW_DATABASE_URL` dynamically at runtime so credentials are never committed to configuration files.

## 5. Phase 3 — Project & Task Management Layer

- **Service-Layer Separation**: Database queries, SQL aggregations (`task_count`, `dashboard/stats`), and transaction commit/rollback boundaries live in `backend/app/services/` (`project_service.py`, `task_service.py`, `dashboard_service.py`), keeping FastAPI route handlers thin.
- **Pre-Auth Project Ownership**: Until Phase 4 introduces authentication, `POST /api/projects` allows omitting `owner_id` and binds projects to a lazily created default workspace user (`workspace@agentflow.local`) so foreign-key integrity on `projects.owner_id` is preserved.
- **Forward-Compatible Task Migrations**: Migration `0002_phase3_due_date` extends `tasks` with `due_date` (`TIMESTAMPTZ`) and standardizes `status` (`TODO`, `IN_PROGRESS`, `COMPLETED`) and `priority` (`LOW`, `MEDIUM`, `HIGH`, `URGENT`) without altering the existing `0001` migration.

## 6. Phase 4 — Authentication, Refresh Rotation & Ownership Isolation

- **Password & Token Security (`backend/app/core/security.py`)**:
  - Passwords are hashed with **Argon2id** (`argon2-cffi`) and verified in constant time (including dummy verification when an email is absent).
  - Short-lived JWT access tokens (`15` minutes default, `type="access"`) are signed using an environment-configured `AGENTFLOW_JWT_SECRET_KEY`.
  - Stateful refresh tokens (`type="refresh"`, `jti`, `family_id`) are stored only as SHA-256 digests in `refresh_sessions` (`0003_phase4_auth_sessions`), rotated on every `/api/auth/refresh`, and delivered strictly via `HttpOnly`, `SameSite=Lax` cookies scoped to `/api/auth`.
  - Refresh-token replay triggers **family-wide revocation** across `family_id`.
- **Rate Limiting (`backend/app/core/rate_limit.py`)**: Sliding-window failed-login limiter per `(client_ip, email)` returning `429 Too Many Requests` with `Retry-After`.
- **Service-Layer Ownership Enforcement**: Removed the temporary `workspace@agentflow.local` fallback; `project_service`, `task_service`, and `dashboard_service` enforce `owner_id == current_user.id` at the query boundary to prevent IDOR/BOLA.
- **Frontend Token Hygiene (`frontend/src/lib/api.ts`)**: Keeps access tokens strictly in memory (never `localStorage`/`sessionStorage`), sends `credentials: "include"`, and deduplicates concurrent `401` refresh calls via a single-flight promise lock.

## 7. Phase 5 — Intelligent Planner Agent & Persistent Plans

- **Modular Planner Engine (`ai_engine/planner/`)**:
  - `PlannerAgent` coordinates `GoalAnalyzer`, `TaskDecomposer`, `PriorityEngine`, `EffortEstimator`, `DependencyAnalyzer` (Kahn's topological sort + cycle detection), and `PlanValidator`.
- **Provider-Independent LLM Abstraction (`llm_provider.py`)**:
  - Supports external/local OpenAI-compatible JSON endpoints (`AGENTFLOW_LLM_PROVIDER`, `AGENTFLOW_LLM_API_KEY`, `AGENTFLOW_LLM_BASE_URL`, `AGENTFLOW_LLM_MODEL`, `AGENTFLOW_LLM_TIMEOUT_SECONDS`) and `NullLLMProvider` for offline testing.
  - Timeouts, HTTP `429` rate limits, malformed JSON, and invalid schemas safely trigger the deterministic fallback planner while transparently recording `is_fallback=true`, `generation_provider="deterministic_fallback"`, and `fallback_reason`.
- **Normalized Plan Persistence (`0004_phase5_planner_tables`)**:
  - `planning_sessions`, `planning_milestones`, `planning_tasks`, and `planning_task_dependencies` store generated drafts, DAG edges, and links (`approved_project_id`, `approved_task_id`) without duplicating `Project`/`Task` records prior to approval.
- **Transactional HITL Approval**: `POST /api/planner/{plan_id}/approve` validates edits and materializes `Project` and `Task` rows in a single atomic transaction with full rollback on failure.
