# AgentFlow REST API Reference (Phase 4)

Base URL (local development): `http://127.0.0.1:8000/api`  
Interactive Swagger UI: `http://127.0.0.1:8000/docs`

> **Authentication Requirement:** All `/api/projects*`, `/api/tasks*`, `/api/dashboard/stats`, and `/api/auth/me` endpoints require `Authorization: Bearer <access_token>`. Refresh and logout use the HttpOnly `agentflow_refresh_token` cookie scoped to `/api/auth`.

---

## Health Endpoints

### `GET /api/health`
Returns service metadata and status (`200 OK`).

### `GET /api/health/db`
Executes a `SELECT 1` probe against PostgreSQL and returns connection status and latency (`200 OK` when connected, `503 Service Unavailable` when unconfigured or unreachable).

---

## Authentication Endpoints

### `POST /api/auth/register`
Create a new user account (`201 Created`, `409 Conflict` if email already registered, `422` on weak password or invalid email).
- **Body:** `full_name`, `email`, `password` (minimum 8 chars with uppercase, lowercase, and digit).
- **Response:** Safe `UserRead` object (`password_hash` is never returned).

### `POST /api/auth/login`
Authenticate credentials with Argon2id verification (`200 OK`, `401` generic invalid-credentials error, `429` after exceeding failed login attempts).
- **Response:** `TokenResponse` (`access_token`, `token_type: "bearer"`, `expires_in`, `user`) and sets the HttpOnly `agentflow_refresh_token` cookie (`SameSite=Lax`, `Path=/api/auth`).

### `POST /api/auth/refresh`
Validate the HttpOnly refresh cookie, enforce token-family reuse detection, rotate the refresh session in PostgreSQL, set a fresh HttpOnly cookie, and return a new `TokenResponse` (`200 OK`, `401` on invalid/expired/reused token).

### `POST /api/auth/logout`
Revoke the active refresh session family in PostgreSQL and clear the HttpOnly refresh cookie (`200 OK`).

### `GET /api/auth/me`
Return the authenticated user's safe `UserRead` profile (`200 OK`, `401` if unauthenticated).

---

## Project Endpoints (Authenticated & Owner-Scoped)

### `POST /api/projects`
Create a new project owned by the authenticated user (`201 Created`).
- **Body:**
  ```json
  {
    "name": "Adaptive Planner",
    "description": "Core planner tasks",
    "is_archived": false
  }
  ```
- **Notes:** Ownership is always derived from the authenticated Bearer token (`current_user.id`); accessing or mutating another user's project returns `403 Forbidden`.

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

---

## Intelligent Planner Endpoints (Authenticated & Owner-Scoped)

All planner endpoints require `Authorization: Bearer <access_token>` and enforce `owner_id == current_user.id`.

### `POST /api/planner/generate`
Analyze a natural-language goal and persist a structured `DRAFT` planning session (`201 Created`).
- **Body:**
  ```json
  {
    "goal": "Build an e-commerce website with user authentication, product management, payment integration, shopping cart and admin dashboard.",
    "constraints": "MVP within 4 weeks",
    "preferred_tech_stack": "React, FastAPI, PostgreSQL",
    "max_tasks": 10
  }
  ```
- **Notes:** Never creates `Project` or `Task` rows until explicitly approved. Records `generation_provider`, `model_name`, `is_fallback`, and `fallback_reason` transparently.

### `POST /api/planner/validate`
Validate a proposed or edited plan (`200 OK`, returning `PlanValidationReport` with `is_valid`, `status`, `errors`, `warnings`, `repaired_issues`). Checks empty plans, missing titles, invalid priorities, non-positive effort, invalid dependencies, circular dependencies (DAG), topological order, and max task limits.

### `GET /api/planner/history`
Return paginated `PlanningSessionSummary` records owned by the authenticated user (`status`, `limit` `1..50`, `offset` `>= 0`).

### `DELETE /api/planner/history`
Delete all `PlanningSession` records (plus planner milestones, tasks, and dependencies) owned by the authenticated user (`200 OK`, returns `{"deleted_count": <int>, "detail": "<str>"}`). Previously created `Project` and `Task` records from approved plans remain untouched.

### `GET /api/planner/{plan_id}`
Return full `PlanningSessionRead` details (`200 OK`, `403` if owned by another user, `404` if missing).

### `DELETE /api/planner/{plan_id}`
Delete one owned `PlanningSession` and its planner child records (`204 No Content`, `403` if owned by another user, `404` if missing). Previously created `Project` and `Task` records from an approved plan remain untouched.

### `POST /api/planner/{plan_id}/approve`
Atomically approve a `DRAFT` plan and materialize 1 `Project` + its `Task` records inside a single database transaction (`200 OK`, `409 Conflict` if already approved or rejected, `403` if not owner). Accepts optional edited `project_name`, `project_description`, and `tasks` overrides (re-validated before persistence).

### `POST /api/planner/{plan_id}/reject`
Mark a `DRAFT` plan as `REJECTED` (`200 OK`, `409 Conflict` if already approved).

---

## Research Agent Endpoints (Authenticated & Owner-Scoped)

All research endpoints require `Authorization: Bearer <access_token>` and enforce `owner_id == current_user.id`.

### `POST /api/research/generate`
Analyze a project goal via `ResearchAgent` (OpenAI-compatible LLM or offline deterministic fallback) and persist a structured `ResearchReport` (`201 Created`).
- **Body:** `goal`, optional `constraints`, optional `preferred_tech_stack`.
- **Notes:** Never invents citations or claims external web search when running offline/from model weights.

### `GET /api/research/history`
Return paginated `ResearchReportSummary` items owned by the authenticated user (`limit` `1..50`, `offset` `>= 0`).

### `GET /api/research/{research_id}`
Return full `ResearchReportRead` details (`200 OK`, `403` if owned by another user, `404` if missing).

### `DELETE /api/research/{research_id}`
Delete one owned `ResearchReport` (`204 No Content`, `403` if owned by another user, `404` if missing). Linked `PlanningSession.research_report_id` values are set to `NULL` without deleting plans, projects, or tasks.

### Research → Planner Integration
`POST /api/planner/generate` accepts optional `research_report_id` (loaded with owner verification) and/or structured `research_context`. The Planner remains `DRAFT` until explicitly approved by the user.

---

## Execution Agent Endpoints (Authenticated & Owner-Scoped)

All execution endpoints require `Authorization: Bearer <access_token>` and enforce `owner_id == current_user.id`. Only `APPROVED` plans or explicitly authorized owned projects/tasks can execute (`DRAFT` or `REJECTED` plans return `409 Conflict`).

### `POST /api/executions/start`
Validate target ownership/approval, safe tool arguments, path rules, and permissions, then start (or queue) an `ExecutionSession` (`201 Created`, `403` for unauthorized target/permission/traversal, `409` for unapproved plan or active duplicate execution).

### `GET /api/executions`
Return paginated `ExecutionSessionSummary` items owned by the authenticated user (`status`, `project_id`, `limit` `1..50`, `offset` `>= 0`).

### `GET /api/executions/{execution_id}`
Return full `ExecutionSessionRead` with task attempts, chronological events, safe tool records, structured outputs, retry counts, and errors (`200 OK`, `403`/`404`).

### `GET /api/executions/{execution_id}/events`
Return chronological `ExecutionEventsResponse` logs for an owned execution session.

### `POST /api/executions/{execution_id}/cancel`
Safely cancel a `QUEUED`, `RUNNING`, or `AWAITING_APPROVAL` execution (`200 OK`, `409 Conflict` if already terminal).

### `POST /api/executions/{execution_id}/retry`
Retry a `FAILED` execution within `retry_count < max_retries` (`409 Conflict` when limit reached), or resume an `AWAITING_APPROVAL`/`QUEUED` session (with optional `human_approved: true` confirmation).

### `DELETE /api/executions/{execution_id}`
Delete one owned terminal execution (`SUCCEEDED`, `FAILED`, `CANCELLED`) along with its attempts, events, and tool execution records (`204 No Content`, `403`/`404`, `409 Conflict` if `RUNNING` or not terminal). Never deletes `Project`, `Task`, `PlanningSession`, or `ResearchReport` records.

### `DELETE /api/executions`
Clear all eligible terminal executions owned by the authenticated user (`200 OK`, returns `deleted_count`, `skipped_active_count`, `detail`), leaving active executions and other users' records untouched.

---

## LangGraph Multi-Agent Orchestration Endpoints (Authenticated & Owner-Scoped)

All orchestration endpoints require `Authorization: Bearer <access_token>` and enforce `owner_id == current_user.id`.

### `POST /api/orchestration/start`
Start a checkpointed LangGraph workflow (`Input Validation -> Research -> Planner -> Plan Validation -> Human Approval`). Pauses at `AWAITING_APPROVAL` with `PlanningSession` in `DRAFT` until approved (`201 Created`, `409 Conflict` if duplicate active workflow for the same goal).

### `GET /api/orchestration`
Return paginated `WorkflowRunSummary` items owned by the authenticated user (`status`, `limit` `1..50`, `offset` `>= 0`).

### `GET /api/orchestration/{workflow_id}`
Retrieve full `WorkflowRunRead` state, research/plan/execution summaries, stage timeline, log messages, and final result (`200 OK`, `403`/`404`).

### `POST /api/orchestration/{workflow_id}/approve`
Revalidate & approve the workflow's `DRAFT` plan (`200 OK`), creating `Project` and `Task` records and setting `workflow_status` to `APPROVED` (or resumes immediately when `resume_immediately=true`).

### `POST /api/orchestration/{workflow_id}/reject`
Reject an awaiting workflow & its draft plan cleanly without executing (`workflow_status` -> `REJECTED`).

### `POST /api/orchestration/{workflow_id}/resume`
Resume an `APPROVED` checkpointed workflow through Execution & Verification (`COMPLETED`), or retry a `FAILED` execution within `retry_count < max_retries` (`409 Conflict` when still `AWAITING_APPROVAL`, `REJECTED`, `CANCELLED`, or retry limit exhausted).

### `POST /api/orchestration/{workflow_id}/cancel`
Safely cancel a non-terminal workflow (`workflow_status` -> `CANCELLED`).

### `DELETE /api/orchestration/{workflow_id}`
Delete one owned terminal workflow (`COMPLETED`, `FAILED`, `REJECTED`, `CANCELLED`) along with its LangGraph checkpoints and pending writes (`204 No Content`, `401` unauthenticated, `403` wrong owner, `404` missing, `409 Conflict` if active or awaiting approval). Never deletes `Project`, `Task`, `ResearchReport`, `PlanningSession`, or `ExecutionSession` records.

### `DELETE /api/orchestration`
Clear all eligible terminal workflows and their LangGraph checkpoints belonging to the current user (`200 OK`, returning `{"deleted_count": <int>, "skipped_active_count": <int>, "detail": "<str>"}`), preserving active/awaiting-approval workflows and other users' history.

## RAG Knowledge Base & Long-Term Memory Endpoints (Phase 8, Authenticated)

### `GET /api/memory/capabilities`
Report live PostgreSQL `pgvector` availability and embedding engine status (`semantic_available`, `is_test_embedding`, honest lexical-fallback notice).

### `POST /api/memory/documents`
Multipart upload (`file`, optional `title`, `project_id`, `chunk_size`, `chunk_overlap`) for `.txt`, `.md`/`.markdown`, and `.pdf` documents (`201 Created`, `422` for unsupported formats/empty files/secret leaks, `413` oversized). Extracts text, chunks with page/section metadata, generates embeddings only when configured, and persists document + chunk rows transactionally.

### `GET /api/memory/documents` & `GET /api/memory/documents/{document_id}`
List owned documents (optionally scoped by `project_id` / `status`) or inspect full chunk details (`403` wrong owner, `404` missing).

### `DELETE /api/memory/documents/{document_id}`
Delete an owned document, cascade-delete its `document_chunks`, and remove its stored file from workspace storage (`200 OK`).

### `POST /api/memory/retrieve`
Retrieve grounded knowledge chunks, verified source citations, and long-term memories scoped strictly to the authenticated user (and requested `project_id` when `strict_project_scope=true`).

### `POST /api/memory/memories`, `GET /api/memory/memories`, `PATCH /api/memory/memories/{memory_id}`, `DELETE /api/memory/memories/{memory_id}`, `POST /api/memory/memories/search`
Full secret-guarded CRUD and search for `USER`, `PROJECT`, and `WORKFLOW` long-term memories with strict owner and project isolation.

## External Tool Integration Framework Endpoints (Phase 9, Authenticated)

### `GET /api/tools` & `GET /api/tools/{tool_id}`
Discover available external and built-in tools (`web_search`, `http_api_get`, `http_api_post`, `csv_analyze`, `data_filter`, `python_calculate`, `json_process`, `workspace_read_file`, `workspace_write_file`) with JSON input/output schemas, permission level (`READ`/`WRITE`/`DESTRUCTIVE`), timeout/retry policies, and non-secret configuration readiness (`404` if missing).

### `PATCH /api/tools/{tool_id}/status`
Enable or disable a registered tool strictly for the authenticated user (`{enabled: bool}`).

### `POST /api/tools/execute`
Validate permissions, idempotency keys, and Pydantic arguments; immediately run `READ` tools with bounded retries/backoff, or queue `WRITE`/`DESTRUCTIVE` tools in `AWAITING_APPROVAL` until explicit human owner approval (`422` schema/SSRF validation errors, `403` missing permission, `409` disabled/unconfigured).

### `GET /api/tools/executions/history` & `GET /api/tools/executions/{execution_id}`
Paginated audit history and single-record inspection with sensitive keys/tokens recursively redacted (`403` wrong owner, `404` missing).

### `POST /api/tools/executions/{execution_id}/approve`, `/reject`, `/cancel`
Approve and execute or reject restricted `AWAITING_APPROVAL` tool invocations as the owning user, or cancel eligible non-terminal executions (`403`/`404`/`409`).
