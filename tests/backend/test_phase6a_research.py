"""Phase 6A tests covering modular ResearchAgent, LLM/fallback behavior, DB/API isolation, and Planner integration."""

from pathlib import Path
import sys
from typing import Any
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.planner import (  # noqa: E402
    LLMMalformedOutputError,
    LLMProvider,
    LLMRateLimitError,
    LLMTimeoutError,
    NullLLMProvider,
    OpenAICompatibleLLMProvider,
    PlannerAgent,
    build_llm_provider,
)
from ai_engine.research import (  # noqa: E402
    FALLBACK_KNOWLEDGE_NOTE,
    ResearchAgent,
    ResearchValidator,
)
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.planner import PlanningSession  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.research import ResearchReport  # noqa: E402
from app.models.task import Task  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
ECOMMERCE_GOAL = (
    "Build an e-commerce website with user authentication, product management, "
    "payment integration, shopping cart and admin dashboard."
)


@pytest.fixture
def isolated_research_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Run all Alembic migrations (including 0005) on an isolated SQLite DB."""
    db_file = tmp_path / "phase6a_research.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase6a-test-secret-key-at-least-32-chars")
    monkeypatch.setenv("AGENTFLOW_LLM_PROVIDER", "fallback")
    monkeypatch.delenv("AGENTFLOW_LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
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
    password: str = "StrongPass!2026",
) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": password},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Engine Unit Tests
# ---------------------------------------------------------------------------


def test_deterministic_research_agent_works_without_api_key() -> None:
    """Missing API key uses NullLLMProvider and yields a valid fallback research report."""
    provider = build_llm_provider(
        provider="openai_compatible",
        api_key=None,
        base_url="https://api.openai.com/v1",
        model_name="gpt-4o-mini",
    )
    assert isinstance(provider, NullLLMProvider)

    agent = ResearchAgent(llm_provider=provider)
    result = agent.generate_research(
        ECOMMERCE_GOAL,
        constraints="MVP within 4 weeks",
        preferred_tech_stack=None,
    )

    assert result.is_fallback is True
    assert result.provider == "deterministic_fallback"
    assert result.model_name is None
    assert result.validation.is_valid is True
    assert result.report.domain == "E-Commerce"
    assert len(result.report.functional_requirements) >= 3
    assert len(result.report.technical_requirements) >= 2
    assert len(result.report.non_functional_requirements) >= 3
    assert len(result.report.technology_recommendations) >= 3
    assert len(result.report.implementation_challenges) >= 2
    assert len(result.report.technical_risks) >= 2
    assert len(result.report.development_approach.recommended_phases) >= 3
    assert len(result.report.assumptions) >= 2
    assert len(result.report.missing_information) >= 1
    assert result.report.knowledge_basis_note == FALLBACK_KNOWLEDGE_NOTE
    assert "no external web search" in result.report.executive_summary.lower()


def test_llm_provider_integration_and_failure_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mocked OpenAI-compatible HTTP responses work cleanly and failures fall back safely."""

    class _MockResponse:
        def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
            self.status_code = status_code
            self._payload = payload

        def json(self) -> dict[str, Any]:
            return self._payload

    valid_json_content = """{
      "report_title": "LLM E-Commerce Architecture Study",
      "executive_summary": "Architectural analysis for an e-commerce store.",
      "domain": "E-Commerce",
      "sub_domains": ["Catalog", "Payments"],
      "domain_context": "High integrity transactional commerce.",
      "functional_requirements": ["Product catalog", "Checkout flow"],
      "technical_requirements": ["Relational ACID storage", "Signed webhooks"],
      "non_functional_requirements": ["Role-scoped authorization"],
      "technology_recommendations": [
        {
          "category": "Backend",
          "recommendation": "FastAPI + PostgreSQL",
          "rationale": "Strong typing and relational integrity",
          "tradeoffs": ["Requires Alembic migrations"],
          "alternatives": ["Django"]
        }
      ],
      "implementation_challenges": ["Webhook idempotency"],
      "technical_risks": [
        {
          "title": "Duplicate Payment Callbacks",
          "severity": "CRITICAL",
          "impact": "Double order confirmation",
          "mitigation": "Store webhook event IDs"
        }
      ],
      "development_approach": {
        "methodology": "Iterative delivery",
        "architecture_pattern": "Modular Monolith",
        "recommended_phases": ["Schema", "API", "UI", "Tests"],
        "verification_strategy": "Automated pytest suite"
      },
      "assumptions": ["Single currency MVP"],
      "missing_information": ["Target payment gateway not chosen"],
      "planner_hints": ["Implement idempotency keys early"]
    }"""

    class _OkClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> "_OkClient":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, *args: Any, **kwargs: Any) -> _MockResponse:
            return _MockResponse(
                200,
                {"choices": [{"message": {"content": valid_json_content}}]},
            )

    monkeypatch.setattr(httpx, "Client", _OkClient)
    ok_provider = OpenAICompatibleLLMProvider(
        api_key="test-key-not-real",
        model_name="gpt-4o-mini",
    )
    agent = ResearchAgent(llm_provider=ok_provider)
    ok_res = agent.generate_research(ECOMMERCE_GOAL)

    assert ok_res.is_fallback is False
    assert ok_res.provider == "openai_compatible"
    assert ok_res.model_name == "gpt-4o-mini"
    assert ok_res.report.report_title == "LLM E-Commerce Architecture Study"
    assert ok_res.report.technical_risks[0].severity == "CRITICAL"

    # Now simulate timeout, rate limit, malformed JSON, and invalid payload -> fallback
    class _StubProvider(LLMProvider):
        provider_name = "mock_llm"
        model_name = "mock-v1"

        def __init__(self, outcome: Exception | dict[str, Any]) -> None:
            self._outcome = outcome

        def generate_structured_plan(
            self, prompt: str, *, max_tasks: int, timeout_seconds: float
        ) -> dict[str, Any]:
            return {}

        def generate_structured_json(
            self, *, system_prompt: str, user_prompt: str, timeout_seconds: float
        ) -> dict[str, Any]:
            if isinstance(self._outcome, Exception):
                raise self._outcome
            return self._outcome

    for exc, expected in (
        (LLMTimeoutError("Timed out."), "timed out"),
        (LLMRateLimitError("Rate limited."), "rate limited"),
        (LLMMalformedOutputError("Malformed JSON output."), "malformed json"),
        (
            {
                "report_title": "Incomplete",
                "executive_summary": "Missing everything",
                "functional_requirements": [],
                "technical_requirements": [],
                "technology_recommendations": [],
            },
            "invalid research",
        ),
    ):
        fb_agent = ResearchAgent(llm_provider=_StubProvider(exc))
        fb_res = fb_agent.generate_research(ECOMMERCE_GOAL)
        assert fb_res.is_fallback is True
        assert fb_res.provider == "deterministic_fallback"
        assert fb_res.fallback_reason is not None
        assert expected in fb_res.fallback_reason.lower()
        assert fb_res.validation.is_valid is True


def test_research_validator_rejects_invalid_output() -> None:
    """ResearchValidator strictly rejects schema-invalid and semantically empty reports."""
    validator = ResearchValidator()

    # 1. Schema-level validation failure (empty objective & executive_summary)
    schema_report, schema_val = validator.validate_report(
        {
            "report_title": "Broken Research",
            "executive_summary": "",
            "objective": "",
            "domain": "Web Application",
            "domain_context": "Context",
            "functional_requirements": ["Auth"],
            "technology_recommendations": [
                {
                    "category": "Backend",
                    "recommendation": "FastAPI",
                    "rationale": "Typed API",
                }
            ],
            "development_approach": {
                "methodology": "Iterative",
                "architecture_pattern": "Monolith",
                "recommended_phases": ["P1"],
                "verification_strategy": "pytest",
            },
        },
        repair=False,
    )
    assert schema_report is None
    assert schema_val.is_valid is False
    assert schema_val.status == "INVALID"
    assert len(schema_val.errors) == 2

    # 2. Semantic validation failure (empty requirements and empty tech recommendations)
    semantic_report, semantic_val = validator.validate_report(
        {
            "report_title": "Empty Analysis",
            "executive_summary": "Summary present.",
            "objective": "Objective present.",
            "domain": "Web Application",
            "domain_context": "Context",
            "functional_requirements": [],
            "technical_requirements": [],
            "technology_recommendations": [],
            "development_approach": {
                "methodology": "Iterative",
                "architecture_pattern": "Monolith",
                "recommended_phases": ["P1"],
                "verification_strategy": "pytest",
            },
        },
        repair=False,
    )
    assert semantic_report is None
    assert semantic_val.is_valid is False
    assert semantic_val.status == "INVALID"
    assert any("requirement" in err.lower() for err in semantic_val.errors)
    assert any("technology recommendation" in err.lower() for err in semantic_val.errors)


# ---------------------------------------------------------------------------
# API, Persistence, Isolation, Deletion & Planner Integration Tests
# ---------------------------------------------------------------------------


def test_research_api_auth_isolation_persistence_and_deletion(
    isolated_research_db: str,
) -> None:
    """Verify /api/research/* auth, user isolation, DB persistence, and cascade-safe deletion."""
    client_a = TestClient(app)
    client_b = TestClient(app)
    missing_id = str(uuid.uuid4())

    # Unauthenticated requests must be rejected
    assert client_a.post("/api/research/generate", json={"goal": ECOMMERCE_GOAL}).status_code == 401
    assert client_a.get("/api/research/history").status_code == 401
    assert client_a.get(f"/api/research/{missing_id}").status_code == 401
    assert client_a.delete(f"/api/research/{missing_id}").status_code == 401

    headers_a = _register_and_login(
        client_a, full_name="Research Alice", email="research_a@agentflow.dev"
    )
    headers_b = _register_and_login(
        client_b, full_name="Research Bob", email="research_b@agentflow.dev"
    )

    # Validation checks on short/empty goal
    assert (
        client_a.post("/api/research/generate", headers=headers_a, json={"goal": "  hi  "}).status_code
        == 422
    )

    # Alice generates a persisted research report
    gen_resp = client_a.post(
        "/api/research/generate",
        headers=headers_a,
        json={
            "goal": ECOMMERCE_GOAL,
            "constraints": "4-week timeline",
            "preferred_tech_stack": "React, FastAPI, PostgreSQL",
        },
    )
    assert gen_resp.status_code == 201
    report = gen_resp.json()
    report_id = report["id"]
    assert report["domain"] == "E-Commerce"
    assert report["is_fallback"] is True
    assert len(report["technology_recommendations"]) >= 3
    assert len(report["technical_risks"]) >= 2

    # History returns Alice's report
    hist_a = client_a.get("/api/research/history", headers=headers_a).json()
    assert hist_a["total"] == 1
    assert hist_a["items"][0]["id"] == report_id

    # Cross-user isolation: Bob cannot see, get, or delete Alice's report
    assert client_b.get("/api/research/history", headers=headers_b).json()["total"] == 0
    assert client_b.get(f"/api/research/{report_id}", headers=headers_b).status_code == 403
    assert client_b.delete(f"/api/research/{report_id}", headers=headers_b).status_code == 403
    assert (
        client_b.post(
            "/api/planner/generate",
            headers=headers_b,
            json={"goal": ECOMMERCE_GOAL, "research_report_id": report_id},
        ).status_code
        == 403
    )

    # Missing report returns 404
    assert client_a.get(f"/api/research/{missing_id}", headers=headers_a).status_code == 404
    assert client_a.delete(f"/api/research/{missing_id}", headers=headers_a).status_code == 404

    # Alice sends research -> Planner Agent creates a DRAFT (not auto-approved) plan
    plan_resp = client_a.post(
        "/api/planner/generate",
        headers=headers_a,
        json={
            "goal": ECOMMERCE_GOAL,
            "constraints": "4-week timeline",
            "preferred_tech_stack": "React, FastAPI, PostgreSQL",
            "max_tasks": 6,
            "research_report_id": report_id,
        },
    )
    assert plan_resp.status_code == 201
    plan = plan_resp.json()
    assert plan["status"] == "DRAFT"
    assert plan["research_report_id"] == report_id
    assert report["report_title"] in plan["plan_summary"]

    # Plan was NOT auto-approved: zero Project or Task rows exist
    assert client_a.get("/api/projects", headers=headers_a).json()["total"] == 0
    assert client_a.get("/api/tasks", headers=headers_a).json()["total"] == 0

    # Alice deletes the research report -> linked plan survives with research_report_id=None
    del_resp = client_a.delete(f"/api/research/{report_id}", headers=headers_a)
    assert del_resp.status_code == 204
    assert client_a.get(f"/api/research/{report_id}", headers=headers_a).status_code == 404
    assert client_a.get("/api/research/history", headers=headers_a).json()["total"] == 0

    refreshed_plan = client_a.get(f"/api/planner/{plan['id']}", headers=headers_a)
    assert refreshed_plan.status_code == 200
    assert refreshed_plan.json()["research_report_id"] is None

    with get_session_factory()() as db:
        assert db.scalars(select(ResearchReport)).all() == []
        db_plan = db.scalar(select(PlanningSession).where(PlanningSession.id == uuid.UUID(plan["id"])))
        assert db_plan is not None
        assert db_plan.research_report_id is None


def test_planner_engine_with_and_without_research_context(
    isolated_research_db: str,
) -> None:
    """PlannerAgent honors optional research_context and preserves exact baseline without it."""
    planner = PlannerAgent()
    baseline = planner.generate_plan(ECOMMERCE_GOAL, max_tasks=6)
    assert baseline.validation.is_valid is True
    assert len(baseline.plan.tasks) == 6

    research_result = ResearchAgent().generate_research(
        ECOMMERCE_GOAL,
        preferred_tech_stack="React, FastAPI, PostgreSQL",
    )
    ctx = ResearchAgent.build_planner_context(research_result.report, is_fallback=True)
    enriched = planner.generate_plan(
        ECOMMERCE_GOAL,
        preferred_tech_stack="React, FastAPI, PostgreSQL",
        max_tasks=6,
        research_context=ctx,
    )
    assert enriched.validation.is_valid is True
    assert len(enriched.plan.tasks) == 6
    assert any("PostgreSQL" in req for req in enriched.plan.goal_analysis.technical_requirements)
    assert len(enriched.plan.risks) >= len(baseline.plan.risks)

    # Without research context in API, existing planner remains unaffected
    client = TestClient(app)
    headers = _register_and_login(
        client, full_name="Baseline User", email="baseline_p6a@agentflow.dev"
    )
    direct_plan = client.post(
        "/api/planner/generate",
        headers=headers,
        json={"goal": ECOMMERCE_GOAL, "max_tasks": 5},
    )
    assert direct_plan.status_code == 201
    assert direct_plan.json()["research_report_id"] is None
    assert direct_plan.json()["status"] == "DRAFT"
    with get_session_factory()() as db:
        assert db.scalars(select(Project)).all() == []
        assert db.scalars(select(Task)).all() == []
