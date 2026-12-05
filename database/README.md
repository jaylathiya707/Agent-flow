# Database

PostgreSQL 18+ relational persistence layer for AgentFlow.

## Current Phase (Phase 2)

- **ORM:** SQLAlchemy 2.0 (`backend/app/models/`)
- **Migrations:** Alembic (`backend/alembic/` and `backend/alembic.ini`)
- **Implemented Tables:** `users`, `projects`, `tasks`
- **Planned Entities (Future Phases):** `Subtask`, `Agent`, `Execution`, `AgentMessage`, `Tool`, `Approval`, `Memory`, `Document`, `ExecutionLog`, `Evaluation`

## Local PostgreSQL Setup (Windows)

1. Ensure PostgreSQL is installed and its Windows service is running.
2. Create the application database (using `psql`):

   ```powershell
   psql -U postgres -c "CREATE DATABASE agentflow;"
   ```

3. Copy `.env.example` to `.env` at the repository root and set `DATABASE_URL` with your PostgreSQL credentials.
4. Apply Alembic migrations from `backend/`:

   ```powershell
   cd backend
   .\.venv\Scripts\Activate.ps1
   alembic upgrade head
   ```
