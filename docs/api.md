# AgentFlow REST API Reference (Phase 3)

Base URL (local development): `http://127.0.0.1:8000/api`  
Interactive Swagger UI: `http://127.0.0.1:8000/docs`

---

## Health Endpoints

### `GET /api/health`
Returns service metadata and status (`200 OK`).

### `GET /api/health/db`
Executes a `SELECT 1` probe against PostgreSQL and returns connection status and latency (`200 OK` when connected, `503 Service Unavailable` when unconfigured or unreachable).

---

## Project Endpoints

### `POST /api/projects`
Create a new project (`201 Created`).
- **Body:**
  ```json
  {
    "name": "Adaptive Planner",
    "description": "Core planner tasks",
    "is_archived": false
  }
  ```
- **Notes:** `owner_id` is optional prior to Phase 4 authentication; when omitted, projects are assigned to the default workspace user (`workspace@agentflow.local`).

### `GET /api/projects`
List projects with aggregated `task_count` (`200 OK`).
- **Query Params:** `search` (optional title/name substring), `limit` (`1..100`, default `50`), `offset` (`>= 0`, default `0`).

### `GET /api/projects/{project_id}`
Fetch a single project with `task_count` (`200 OK`, `404` if missing, `422` on invalid UUID).

### `PATCH /api/projects/{project_id}`
Partially update `name`, `description`, or `is_archived` (`200 OK`).

### `DELETE /api/projects/{project_id}`
Delete a project and cascade-delete its tasks (`204 No Content`).

---

## Task Endpoints

### `POST /api/projects/{project_id}/tasks`
Create a task within a project (`201 Created`, `404` if project missing).
- **Body:**
  ```json
  {
    "title": "Validate tool schema adapter",
    "description": "Optional notes",
    "status": "TODO",
    "priority": "HIGH",
    "due_date": "2026-12-10T18:00:00Z",
    "requires_human_approval": true
  }
  ```
- **Allowed `status` values:** `TODO`, `IN_PROGRESS`, `COMPLETED` (also accepts case-insensitive input and legacy Phase 2 aliases).
- **Allowed `priority` values:** `LOW`, `MEDIUM`, `HIGH`, `URGENT`.

### `GET /api/projects/{project_id}/tasks`
List tasks belonging to `project_id` (`200 OK`, `404` if project missing).
- **Query Params:**
  - `status`: filter by task status
  - `priority`: filter by task priority
  - `search`: case-insensitive substring match on `title`
  - `sort_by`: `created_at` (default) or `due_date`
  - `sort_order`: `desc` (default) or `asc`
  - `limit`: `1..100` (default `20`)
  - `offset`: `>= 0` (default `0`)

### `GET /api/tasks`
List tasks across all projects with optional `project_id` and the same filter, search, sort, and pagination parameters.

### `GET /api/tasks/{task_id}`
Fetch task details (`200 OK`, `404` if missing).

### `PATCH /api/tasks/{task_id}`
Partially update `title`, `description`, `status`, `priority`, `due_date`, or `requires_human_approval` (`200 OK`).

### `DELETE /api/tasks/{task_id}`
Delete a task (`204 No Content`).

---

## Dashboard Statistics

### `GET /api/dashboard/stats`
Returns live PostgreSQL-aggregated metrics (`200 OK`):
```json
{
  "total_projects": 2,
  "total_tasks": 5,
  "pending_tasks": 2,
  "in_progress_tasks": 1,
  "completed_tasks": 2,
  "high_priority_tasks": 3,
  "overdue_tasks": 1
}
```
- `overdue_tasks` counts tasks with `due_date < now(UTC)` and `status != COMPLETED`.
