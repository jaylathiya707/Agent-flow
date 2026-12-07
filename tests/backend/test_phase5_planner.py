"""Comprehensive tests for Phase 5 Intelligent Planner Engine, DAG, LLM fallback, and APIs."""

from pathlib import Path
from typing import Any
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select

from ai_engine.planner import (
    DependencyAnalyzer,
    DependencyCycleError,
    InvalidDependencyError,
    LLMMalformedOutputError,
    LLMProvider,
    LLMRateLimitError,
    LLMTimeoutError,
    OpenAICompatibleLLMProvider,
    PlanValidator,
    PlannerAgent,
    PlannerTask,
)
from app.core.config import get_settings
from app.db.session import get_session_factory, reset_db_state
from app.main import app
from app.models import PlanningSession, Project, Task
from app.schemas.planner import PlannerGenerateRequest
from app.services import planner_service

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

TEST_JWT_SECRET = "phase5-planner-test-jwt-secret-at-least-32-bytes"

ECOMMERCE_GOAL = (
    "Build an e-commerce website with user authentication, product management, "
    "payment integration, shopping cart and admin dashboard."
)


@pytest.fixture
def isolated_planner_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Provision an isolated SQLite DB migrated to Alembic head (0004)."""
    db_file = tmp_path / "phase5_planner.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("AGENTFLOW_JWT_SECRET_KEY", TEST_JWT_SECRET)
    monkeypatch.setenv("AGENTFLOW_LLM_PROVIDER", "fallback")
    monkeypatch.delenv("AGENTFLOW_LLM_API_KEY", raising=False)
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    return db_url


def _register_and_login(
    client: TestClient,
    *,
    full_name: str,
    email: str,
    password: str = "PlannerPass123",
) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": password},
    )
    assert reg.status_code == 201
    login = client.post("/api/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


# ---------------------------------------------------------------------------
# Unit Tests: Planner Engine, DAG, Validation & LLM Provider Fallbacks
# ---------------------------------------------------------------------------


def test_deterministic_planner_generates_valid_ecommerce_plan() -> None:
    """PlannerAgent generates a full deterministic DAG plan without an LLM API key."""
    agent = PlannerAgent()
    result = agent.generate_plan(
        ECOMMERCE_GOAL,
        constraints="MVP within 4 weeks",
        preferred_tech_stack="React, FastAPI, PostgreSQL",
        max_tasks=10,
    )

    assert result.is_fallback is True
    assert result.provider == "deterministic_fallback"
    assert result.model_name is None
    assert result.validation.is_valid is True
    assert len(result.plan.milestones) >= 2
    assert 1 <= len(result.plan.tasks) <= 10
    assert result.plan.total_estimated_hours > 0
    assert "approximate" in result.plan.effort_note.lower()
    assert len(result.plan.risks) >= 2
    assert len(result.plan.assumptions) >= 2
    assert result.plan.goal_analysis.domain == "E-Commerce"
    assert result.plan.execution_sequence == [t.temp_id for t in result.plan.tasks]

    # Every prerequisite must precede its dependents
    assert DependencyAnalyzer.verify_prerequisite_order(result.plan.tasks) == []


@pytest.mark.parametrize("requested_max", [5, 10, 15, 30])
def test_planner_scales_task_count_for_complex_goal(
    requested_max: int,
    isolated_planner_db: str,
) -> None:
    """Verify max_tasks=5,10,15,30 scales output sensibly, >9 when needed, and preserves DAG."""
    agent = PlannerAgent()
    result = agent.generate_plan(
        ECOMMERCE_GOAL,
        preferred_tech_stack="React, FastAPI, PostgreSQL",
        max_tasks=requested_max,
    )

    tasks = result.plan.tasks
    assert 1 <= len(tasks) <= requested_max
    if requested_max == 5:
        assert len(tasks) == 5
    elif requested_max == 10:
        assert len(tasks) == 10
    elif requested_max == 15:
        assert len(tasks) > 9
        assert len(tasks) == 15
    elif requested_max == 30:
        assert len(tasks) > 15
        assert len(tasks) <= 30

    # No duplicate task titles or temp_ids
    titles = [t.title for t in tasks]
    temp_ids = [t.temp_id for t in tasks]
    assert len(titles) == len(set(titles))
    assert len(temp_ids) == len(set(temp_ids))

    # Valid acyclic DAG and topological ordering
    assert DependencyAnalyzer.verify_prerequisite_order(tasks) == []
    DependencyAnalyzer().analyze_and_order(tasks)

    # Also verify end-to-end through POST /api/planner/generate
    client = TestClient(app)
    headers = _register_and_login(
        client,
        full_name="Scale Tester",
        email=f"scale_{requested_max}@agentflow.dev",
    )
    api_resp = client.post(
        "/api/planner/generate",
        headers=headers,
        json={"goal": ECOMMERCE_GOAL, "max_tasks": requested_max},
    )
    assert api_resp.status_code == 201
    api_plan = api_resp.json()
    assert api_plan["max_tasks"] == requested_max
    assert len(api_plan["tasks"]) == len(tasks)
    assert len(api_plan["tasks"]) <= requested_max
    assert api_plan["is_fallback"] is True


def test_simple_goal_does_not_pad_unnecessarily_to_max_tasks() -> None:
    """A simple goal stays concise even when max_tasks=30 (no artificial filler tasks)."""
    agent = PlannerAgent()
    result = agent.generate_plan(
        "Create a lightweight CLI markdown notes converter.",
        max_tasks=30,
    )
    assert result.is_fallback is True
    assert 4 <= len(result.plan.tasks) <= 7
    assert DependencyAnalyzer.verify_prerequisite_order(result.plan.tasks) == []


def test_llm_plan_with_more_than_9_tasks_is_not_truncated() -> None:
    """Validator and PlannerAgent preserve valid LLM plans exceeding 9 tasks within max_tasks."""

    class _TwelveTaskLLM(LLMProvider):
        provider_name = "mock_llm"
        model_name = "mock-large"

        def generate_structured_plan(
            self,
            prompt: str,
            *,
            max_tasks: int,
            timeout_seconds: float,
        ) -> dict[str, Any]:
            assert f"1 and {max_tasks}" in prompt or f"Max Tasks: {max_tasks}" in prompt
            return {
                "plan_title": "12-Task LLM Plan",
                "plan_summary": "Twelve detailed tasks",
                "objective": ECOMMERCE_GOAL,
                "milestones": [
                    {"milestone_key": "M1", "title": "Build", "description": "Build", "sequence_order": 1}
                ],
                "tasks": [
                    {
                        "temp_id": f"T{i}",
                        "title": f"LLM Task {i}",
                        "description": f"Detailed step {i}",
                        "priority": "HIGH",
                        "estimated_hours": 2.5,
                        "milestone_key": "M1",
                        "dependencies": [f"T{i - 1}"] if i > 1 else [],
                        "execution_order": i,
                        "requires_human_approval": False,
                        "subtasks": [],
                    }
                    for i in range(1, 13)
                ],
                "risks": ["Integration risk"],
                "assumptions": ["PostgreSQL available"],
            }

    agent = PlannerAgent(llm_provider=_TwelveTaskLLM())
    res = agent.generate_plan(ECOMMERCE_GOAL, max_tasks=15)
    assert res.is_fallback is False
    assert len(res.plan.tasks) == 12
    assert DependencyAnalyzer.verify_prerequisite_order(res.plan.tasks) == []


def test_dependency_analyzer_topological_sort_and_cycle_detection() -> None:
    """DependencyAnalyzer sorts DAGs topologically and rejects invalid/circular deps."""
    analyzer = DependencyAnalyzer()

    t2 = PlannerTask(
        temp_id="T2",
        title="Build API",
        description="API layer",
        priority="HIGH",
        estimated_hours=4.0,
        milestone_key="M1",
        dependencies=["T1"],
        execution_order=1,
    )
    t1 = PlannerTask(
        temp_id="T1",
        title="Design DB",
        description="Schema",
        priority="URGENT",
        estimated_hours=3.0,
        milestone_key="M1",
        dependencies=[],
        execution_order=2,
    )
    ordered, seq = analyzer.analyze_and_order([t2, t1])
    assert seq == ["T1", "T2"]
    assert ordered[0].execution_order == 1
    assert ordered[1].execution_order == 2
    assert analyzer.verify_prerequisite_order(ordered) == []

    # Circular dependency detection
    c1 = t1.model_copy(update={"dependencies": ["T2"]})
    c2 = t2.model_copy(update={"dependencies": ["T1"]})
    with pytest.raises(DependencyCycleError):
        analyzer.analyze_and_order([c1, c2])

    # Unknown dependency detection
    bad_ref = t1.model_copy(update={"dependencies": ["T999"]})
    with pytest.raises(InvalidDependencyError):
        analyzer.analyze_and_order([bad_ref])


@pytest.mark.parametrize(
    ("mutator", "expected_substr"),
    [
        (lambda d: d.update({"tasks": []}), "at least one task"),
        (lambda d: d["tasks"][0].update({"title": "   "}), "missing a title"),
        (lambda d: d["tasks"][0].update({"priority": "SUPER_HIGH"}), "invalid priority"),
        (lambda d: d["tasks"][0].update({"estimated_hours": -5}), "positive estimated_hours"),
        (lambda d: d["tasks"][0].update({"dependencies": ["T99"]}), "unknown dependency"),
        (
            lambda d: (
                d["tasks"][0].update({"dependencies": ["T2"]}),
                d["tasks"][1].update({"dependencies": ["T1"]}),
            ),
            "Circular dependency",
        ),
        (
            lambda d: d.update({"tasks": [{**d["tasks"][0], "temp_id": f"T{i}"} for i in range(1, 35)]}),
            "exceeding maximum allowed",
        ),
    ],
)
def test_plan_validator_rejects_invalid_plans(
    mutator: Any,
    expected_substr: str,
) -> None:
    """PlanValidator catches empty plans, bad titles/priorities/effort, cycles, and oversized plans."""
    base_plan: dict[str, Any] = {
        "plan_title": "Test Plan",
        "plan_summary": "Summary",
        "objective": "Objective",
        "milestones": [{"milestone_key": "M1", "title": "Init", "description": "Init", "sequence_order": 1}],
        "tasks": [
            {
                "temp_id": "T1",
                "title": "Task 1",
                "description": "First",
                "priority": "HIGH",
                "estimated_hours": 3.0,
                "milestone_key": "M1",
                "dependencies": [],
                "execution_order": 1,
            },
            {
                "temp_id": "T2",
                "title": "Task 2",
                "description": "Second",
                "priority": "MEDIUM",
                "estimated_hours": 4.0,
                "milestone_key": "M1",
                "dependencies": ["T1"],
                "execution_order": 2,
            },
        ],
    }
    mutator(base_plan)

    validator = PlanValidator()
    validated, report = validator.validate_plan(base_plan, max_tasks_limit=30, repair=False)
    assert validated is None
    assert report.is_valid is False
    assert report.status == "INVALID"
    assert any(expected_substr.lower() in err.lower() for err in report.errors)


def test_llm_timeout_rate_limit_and_malformed_output_trigger_safe_fallback() -> None:
    """LLM failures (timeout, rate limit, malformed output) safely fall back to deterministic planner."""

    class _FailingProvider(LLMProvider):
        provider_name = "mock_llm"
        model_name = "mock-model-v1"

        def __init__(self, exc_or_payload: Exception | dict[str, Any]) -> None:
            self._behavior = exc_or_payload

        def generate_structured_plan(
            self,
            prompt: str,
            *,
            max_tasks: int,
            timeout_seconds: float,
        ) -> dict[str, Any]:
            if isinstance(self._behavior, Exception):
                raise self._behavior
            return self._behavior

    for exc, expected_msg in (
        (LLMTimeoutError("LLM request timed out."), "timed out"),
        (LLMRateLimitError("LLM provider rate limit exceeded."), "rate limit"),
        (LLMMalformedOutputError("LLM returned malformed JSON."), "malformed json"),
        ({"plan_title": "Broken", "tasks": []}, "invalid plan"),
    ):
        agent = PlannerAgent(llm_provider=_FailingProvider(exc))
        res = agent.generate_plan(ECOMMERCE_GOAL, max_tasks=6)
        assert res.is_fallback is True
        assert res.provider == "deterministic_fallback"
        assert res.model_name is None
        assert res.fallback_reason is not None
        assert expected_msg in res.fallback_reason.lower()
        assert res.validation.is_valid is True

    # Valid structured LLM output is honored with is_fallback=False
    valid_llm_payload = {
        "plan_title": "LLM E-Commerce Blueprint",
        "plan_summary": "Generated by mock LLM",
        "objective": ECOMMERCE_GOAL,
        "milestones": [
            {"milestone_key": "M1", "title": "Core", "description": "Core setup", "sequence_order": 1}
        ],
        "tasks": [
            {
                "temp_id": "T1",
                "title": "Bootstrap backend",
                "description": "Initialize FastAPI app",
                "priority": "URGENT",
                "estimated_hours": 3.0,
                "milestone_key": "M1",
                "dependencies": [],
                "execution_order": 1,
                "requires_human_approval": False,
                "subtasks": [],
            }
        ],
        "risks": ["Scope risk"],
        "assumptions": ["PostgreSQL available"],
    }
    ok_agent = PlannerAgent(llm_provider=_FailingProvider(valid_llm_payload))
    ok_res = ok_agent.generate_plan(ECOMMERCE_GOAL, max_tasks=6)
    assert ok_res.is_fallback is False
    assert ok_res.provider == "mock_llm"
    assert ok_res.model_name == "mock-model-v1"
    assert ok_res.plan.plan_title == "LLM E-Commerce Blueprint"


def test_openai_compatible_provider_handles_httpx_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """OpenAICompatibleLLMProvider converts httpx.TimeoutException into LLMTimeoutError."""

    class _TimeoutClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> "_TimeoutClient":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, *args: Any, **kwargs: Any) -> Any:
            raise httpx.ReadTimeout("Timed out waiting for LLM")

    monkeypatch.setattr(httpx, "Client", _TimeoutClient)
    provider = OpenAICompatibleLLMProvider(api_key="test-key-not-real")
    with pytest.raises(LLMTimeoutError):
        provider.generate_structured_plan("Test goal", max_tasks=5, timeout_seconds=1.0)


# ---------------------------------------------------------------------------
# API & Persistence Integration Tests
# ---------------------------------------------------------------------------


def test_planner_endpoints_require_auth_and_validate_inputs(isolated_planner_db: str) -> None:
    """Planner endpoints reject unauthenticated requests and empty/oversized goals."""
    client = TestClient(app)
    plan_id = str(uuid.uuid4())

    assert client.post("/api/planner/generate", json={"goal": ECOMMERCE_GOAL}).status_code == 401
    assert client.post("/api/planner/validate", json={"tasks": []}).status_code == 401
    assert client.get("/api/planner/history").status_code == 401
    assert client.get(f"/api/planner/{plan_id}").status_code == 401
    assert client.post(f"/api/planner/{plan_id}/approve").status_code == 401
    assert client.post(f"/api/planner/{plan_id}/reject").status_code == 401

    headers = _register_and_login(client, full_name="Planner User", email="planner@agentflow.dev")

    # Empty / short goal rejected
    assert (
        client.post("/api/planner/generate", headers=headers, json={"goal": "   short  "}).status_code
        == 422
    )
    # Oversized goal (> 2000 chars) rejected
    assert (
        client.post(
            "/api/planner/generate",
            headers=headers,
            json={"goal": "A" * 2001},
        ).status_code
        == 422
    )
    # Excessively large max_tasks rejected
    assert (
        client.post(
            "/api/planner/generate",
            headers=headers,
            json={"goal": ECOMMERCE_GOAL, "max_tasks": 50},
        ).status_code
        == 422
    )

    # /api/planner/validate detects circular dependencies
    val_resp = client.post(
        "/api/planner/validate",
        headers=headers,
        json={
            "plan_title": "Cycle Test",
            "tasks": [
                {
                    "temp_id": "T1",
                    "title": "One",
                    "description": "One",
                    "priority": "HIGH",
                    "estimated_hours": 2,
                    "milestone_key": "M1",
                    "dependencies": ["T2"],
                    "execution_order": 1,
                },
                {
                    "temp_id": "T2",
                    "title": "Two",
                    "description": "Two",
                    "priority": "MEDIUM",
                    "estimated_hours": 2,
                    "milestone_key": "M1",
                    "dependencies": ["T1"],
                    "execution_order": 2,
                },
            ],
        },
    )
    assert val_resp.status_code == 200
    assert val_resp.json()["is_valid"] is False
    assert val_resp.json()["status"] == "INVALID"


def test_planner_generate_isolation_history_approve_and_duplicate_protection(
    isolated_planner_db: str,
) -> None:
    """Verify plan persistence, user isolation, history pagination, approval, and duplicate guard."""
    client_a = TestClient(app)
    client_b = TestClient(app)

    headers_a = _register_and_login(client_a, full_name="Alice", email="alice@agentflow.dev")
    headers_b = _register_and_login(client_b, full_name="Bob", email="bob@agentflow.dev")

    # Alice generates 2 plans
    gen1 = client_a.post(
        "/api/planner/generate",
        headers=headers_a,
        json={
            "goal": ECOMMERCE_GOAL,
            "preferred_tech_stack": "React, FastAPI, PostgreSQL",
            "max_tasks": 6,
        },
    )
    assert gen1.status_code == 201
    plan1 = gen1.json()
    plan1_id = plan1["id"]
    assert plan1["status"] == "DRAFT"
    assert plan1["is_fallback"] is True
    assert len(plan1["tasks"]) == 6

    # Before approval, NO Project or Task records were created
    assert client_a.get("/api/projects", headers=headers_a).json()["total"] == 0
    assert client_a.get("/api/tasks", headers=headers_a).json()["total"] == 0

    gen2 = client_a.post(
        "/api/planner/generate",
        headers=headers_a,
        json={"goal": "Build an analytics workspace with role-based permissions.", "max_tasks": 4},
    )
    assert gen2.status_code == 201
    plan2_id = gen2.json()["id"]

    # Bob cannot read, approve, or reject Alice's plan
    assert client_b.get(f"/api/planner/{plan1_id}", headers=headers_b).status_code == 403
    assert client_b.post(f"/api/planner/{plan1_id}/approve", headers=headers_b).status_code == 403
    assert client_b.post(f"/api/planner/{plan1_id}/reject", headers=headers_b).status_code == 403
    assert client_b.get("/api/planner/history", headers=headers_b).json()["total"] == 0

    # Alice's history pagination
    hist_page1 = client_a.get(
        "/api/planner/history",
        headers=headers_a,
        params={"limit": 1, "offset": 0},
    ).json()
    hist_page2 = client_a.get(
        "/api/planner/history",
        headers=headers_a,
        params={"limit": 1, "offset": 1},
    ).json()
    assert hist_page1["total"] == 2
    assert len(hist_page1["items"]) == 1
    assert len(hist_page2["items"]) == 1
    assert hist_page1["items"][0]["id"] != hist_page2["items"][0]["id"]

    # Alice approves plan1 with an edited project name & edited first task title
    edited_tasks = [
        {
            "temp_id": t["temp_id"],
            "title": "Custom Edited Architecture Task" if idx == 0 else t["title"],
            "description": t["description"],
            "priority": "URGENT" if idx == 0 else t["priority"],
            "estimated_hours": t["estimated_hours"],
            "milestone_key": t["milestone_key"] or "M1",
            "dependencies": t["dependencies"],
            "execution_order": t["execution_order"],
            "requires_human_approval": t["requires_human_approval"],
            "subtasks": t["subtasks"],
        }
        for idx, t in enumerate(plan1["tasks"])
    ]
    approve_resp = client_a.post(
        f"/api/planner/{plan1_id}/approve",
        headers=headers_a,
        json={"project_name": "E-Commerce MVP", "tasks": edited_tasks},
    )
    assert approve_resp.status_code == 200
    approved_payload = approve_resp.json()
    assert approved_payload["project_name"] == "E-Commerce MVP"
    assert approved_payload["created_task_count"] == 6
    assert approved_payload["plan"]["status"] == "APPROVED"

    created_project_id = approved_payload["project_id"]
    proj_tasks = client_a.get(
        f"/api/projects/{created_project_id}/tasks",
        headers=headers_a,
        params={"sort_by": "created_at", "sort_order": "asc"},
    ).json()
    assert proj_tasks["total"] == 6
    titles = [t["title"] for t in proj_tasks["items"]]
    assert "Custom Edited Architecture Task" in titles

    # Duplicate approval is blocked with 409 Conflict
    dup_approve = client_a.post(f"/api/planner/{plan1_id}/approve", headers=headers_a)
    assert dup_approve.status_code == 409

    # Rejecting an already-approved plan is blocked with 409
    assert client_a.post(f"/api/planner/{plan1_id}/reject", headers=headers_a).status_code == 409

    # Alice rejects plan2 cleanly; cannot approve afterward
    rej_resp = client_a.post(
        f"/api/planner/{plan2_id}/reject",
        headers=headers_a,
        json={"reason": "Not needed"},
    )
    assert rej_resp.status_code == 200
    assert rej_resp.json()["status"] == "REJECTED"
    assert client_a.post(f"/api/planner/{plan2_id}/approve", headers=headers_a).status_code == 409


def test_plan_approval_rolls_back_atomically_on_failure(
    isolated_planner_db: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If task creation fails mid-approval, the entire Project + Task transaction rolls back."""
    client = TestClient(app)
    headers = _register_and_login(client, full_name="Rollback Tester", email="rollback@agentflow.dev")

    gen_resp = client.post(
        "/api/planner/generate",
        headers=headers,
        json={"goal": ECOMMERCE_GOAL, "max_tasks": 5},
    )
    assert gen_resp.status_code == 201
    plan_id = uuid.UUID(gen_resp.json()["id"])

    # Simulate a DB error when inserting Task records during approval
    from sqlalchemy.exc import OperationalError

    original_task_init = Task.__init__
    call_counter = {"count": 0}

    def _failing_task_init(self: Task, *args: Any, **kwargs: Any) -> None:
        call_counter["count"] += 1
        if call_counter["count"] >= 2:
            raise OperationalError("Simulated DB failure", None, Exception("disk error"))
        original_task_init(self, *args, **kwargs)

    monkeypatch.setattr(Task, "__init__", _failing_task_init)

    with get_session_factory()() as db:
        session = db.scalar(select(PlanningSession).where(PlanningSession.id == plan_id))
        assert session is not None
        owner_id = session.owner_id

        with pytest.raises(Exception):
            planner_service.approve_planning_session(db, plan_id, owner_id=owner_id)

    # Restore Task.__init__ and confirm ZERO partial Project or Task records exist
    monkeypatch.undo()
    with get_session_factory()() as db:
        assert db.scalars(select(Project)).all() == []
        assert db.scalars(select(Task)).all() == []
        refreshed_plan = db.scalar(select(PlanningSession).where(PlanningSession.id == plan_id))
        assert refreshed_plan is not None
        assert refreshed_plan.status.value == "DRAFT"
        assert refreshed_plan.approved_project_id is None


def test_delete_individual_draft_approved_rejected_and_ownership_checks(
    isolated_planner_db: str,
) -> None:
    """Verify individual plan deletion across statuses, 403/404 handling, and project/task survival."""
    from app.models.planner import PlanningMilestone, PlanningTask, PlanningTaskDependency

    client_a = TestClient(app)
    client_b = TestClient(app)
    headers_a = _register_and_login(client_a, full_name="Owner Delete", email="owner_del@agentflow.dev")
    headers_b = _register_and_login(client_b, full_name="Other User", email="other_del@agentflow.dev")

    # Generate 3 plans for Alice: DRAFT, APPROVED, REJECTED
    draft_plan = client_a.post(
        "/api/planner/generate",
        headers=headers_a,
        json={"goal": ECOMMERCE_GOAL, "max_tasks": 4},
    ).json()
    approved_source = client_a.post(
        "/api/planner/generate",
        headers=headers_a,
        json={"goal": "Build an API gateway with rate limiting and telemetry.", "max_tasks": 5},
    ).json()
    rejected_source = client_a.post(
        "/api/planner/generate",
        headers=headers_a,
        json={"goal": "Build a notification service with email templates.", "max_tasks": 3},
    ).json()

    approve_resp = client_a.post(
        f"/api/planner/{approved_source['id']}/approve",
        headers=headers_a,
        json={"project_name": "Surviving Gateway Project"},
    )
    assert approve_resp.status_code == 200
    created_project_id = approve_resp.json()["project_id"]

    reject_resp = client_a.post(
        f"/api/planner/{rejected_source['id']}/reject",
        headers=headers_a,
        json={"reason": "No longer required"},
    )
    assert reject_resp.status_code == 200

    # Cross-user delete must fail with 403 and keep Alice's draft intact
    forbidden_resp = client_b.delete(f"/api/planner/{draft_plan['id']}", headers=headers_b)
    assert forbidden_resp.status_code == 403
    assert client_a.get(f"/api/planner/{draft_plan['id']}", headers=headers_a).status_code == 200

    # Nonexistent plan delete must return 404
    missing_resp = client_a.delete(f"/api/planner/{uuid.uuid4()}", headers=headers_a)
    assert missing_resp.status_code == 404

    # Delete DRAFT plan
    del_draft = client_a.delete(f"/api/planner/{draft_plan['id']}", headers=headers_a)
    assert del_draft.status_code == 204
    assert client_a.get(f"/api/planner/{draft_plan['id']}", headers=headers_a).status_code == 404

    # Delete APPROVED plan -> returns 204, Project & Tasks survive untouched
    del_approved = client_a.delete(f"/api/planner/{approved_source['id']}", headers=headers_a)
    assert del_approved.status_code == 204
    assert client_a.get(f"/api/planner/{approved_source['id']}", headers=headers_a).status_code == 404

    project_resp = client_a.get(f"/api/projects/{created_project_id}", headers=headers_a)
    assert project_resp.status_code == 200
    assert project_resp.json()["name"] == "Surviving Gateway Project"
    tasks_resp = client_a.get(
        f"/api/projects/{created_project_id}/tasks",
        headers=headers_a,
    )
    assert tasks_resp.status_code == 200
    assert tasks_resp.json()["total"] == 5

    # Delete REJECTED plan
    del_rejected = client_a.delete(f"/api/planner/{rejected_source['id']}", headers=headers_a)
    assert del_rejected.status_code == 204
    assert client_a.get("/api/planner/history", headers=headers_a).json()["total"] == 0

    # Confirm all planner child rows were cleaned up in DB
    with get_session_factory()() as db:
        assert db.scalars(select(PlanningSession)).all() == []
        assert db.scalars(select(PlanningMilestone)).all() == []
        assert db.scalars(select(PlanningTask)).all() == []
        assert db.scalars(select(PlanningTaskDependency)).all() == []


def test_clear_planner_history_isolates_users_and_preserves_approved_projects(
    isolated_planner_db: str,
) -> None:
    """Clear history removes only the authenticated user's plans while keeping approved Projects/Tasks and other users' history."""
    client_a = TestClient(app)
    client_b = TestClient(app)
    headers_a = _register_and_login(client_a, full_name="Clear Alice", email="clear_a@agentflow.dev")
    headers_b = _register_and_login(client_b, full_name="Keep Bob", email="keep_b@agentflow.dev")

    alice_draft = client_a.post(
        "/api/planner/generate",
        headers=headers_a,
        json={"goal": ECOMMERCE_GOAL, "max_tasks": 4},
    ).json()
    alice_approved_src = client_a.post(
        "/api/planner/generate",
        headers=headers_a,
        json={"goal": "Build a CI/CD deployment pipeline with rollback checks.", "max_tasks": 3},
    ).json()
    approved_payload = client_a.post(
        f"/api/planner/{alice_approved_src['id']}/approve",
        headers=headers_a,
        json={"project_name": "Persisted Pipeline Project"},
    ).json()
    persisted_project_id = approved_payload["project_id"]

    bob_plan = client_b.post(
        "/api/planner/generate",
        headers=headers_b,
        json={"goal": "Build a billing reconciliation microservice.", "max_tasks": 4},
    ).json()

    assert client_a.get("/api/planner/history", headers=headers_a).json()["total"] == 2
    assert client_b.get("/api/planner/history", headers=headers_b).json()["total"] == 1

    # Alice clears her history
    clear_resp = client_a.delete("/api/planner/history", headers=headers_a)
    assert clear_resp.status_code == 200
    assert clear_resp.json()["deleted_count"] == 2

    assert client_a.get("/api/planner/history", headers=headers_a).json()["total"] == 0
    assert client_a.get(f"/api/planner/{alice_draft['id']}", headers=headers_a).status_code == 404

    # Idempotent clear on empty history returns deleted_count=0
    second_clear = client_a.delete("/api/planner/history", headers=headers_a)
    assert second_clear.status_code == 200
    assert second_clear.json()["deleted_count"] == 0

    # Alice's approved Project and Tasks survive clear history
    assert (
        client_a.get(f"/api/projects/{persisted_project_id}", headers=headers_a).status_code == 200
    )
    assert (
        client_a.get(f"/api/projects/{persisted_project_id}/tasks", headers=headers_a).json()["total"]
        == 3
    )

    # Bob's planner history is completely untouched
    bob_history = client_b.get("/api/planner/history", headers=headers_b).json()
    assert bob_history["total"] == 1
    assert bob_history["items"][0]["id"] == bob_plan["id"]
    assert client_b.get(f"/api/planner/{bob_plan['id']}", headers=headers_b).status_code == 200


def test_delete_plan_rolls_back_on_database_error(
    isolated_planner_db: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A DB failure during plan deletion rolls back cleanly and keeps the planning session intact."""
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session as OrmSession

    client = TestClient(app)
    headers = _register_and_login(
        client, full_name="Delete Rollback", email="del_rollback@agentflow.dev"
    )
    plan_id = client.post(
        "/api/planner/generate",
        headers=headers,
        json={"goal": ECOMMERCE_GOAL, "max_tasks": 4},
    ).json()["id"]

    original_commit = OrmSession.commit

    def _failing_commit(self: OrmSession) -> None:
        raise OperationalError("Simulated commit failure", None, Exception("disk error"))

    monkeypatch.setattr(OrmSession, "commit", _failing_commit)
    try:
        err_resp = client.delete(f"/api/planner/{plan_id}", headers=headers)
        assert err_resp.status_code == 500
    finally:
        monkeypatch.setattr(OrmSession, "commit", original_commit)

    # Confirm plan and all its generated tasks remain intact after rollback
    intact_resp = client.get(f"/api/planner/{plan_id}", headers=headers)
    assert intact_resp.status_code == 200
    assert len(intact_resp.json()["tasks"]) == 4
    assert client.get("/api/planner/history", headers=headers).json()["total"] == 1
