"""Implementation challenge, technical risk, and approach analyzer for Research Agent."""

from dataclasses import dataclass

from ai_engine.research.domain_analyzer import DomainAnalysis
from ai_engine.research.requirement_analyzer import RequirementAnalysis
from ai_engine.research.schemas import DevelopmentApproach, TechnicalRisk


@dataclass(frozen=True)
class RiskAndApproachAnalysis:
    """Challenges, technical risks, development approach, and planner hints."""

    implementation_challenges: list[str]
    technical_risks: list[TechnicalRisk]
    development_approach: DevelopmentApproach
    planner_hints: list[str]


class RiskAnalyzer:
    """Identifies implementation challenges, technical risks, and engineering strategy."""

    def analyze(
        self,
        goal: str,
        *,
        domain_analysis: DomainAnalysis,
        req_analysis: RequirementAnalysis,
    ) -> RiskAndApproachAnalysis:
        """Produce domain-aware challenges, risks, development methodology, and planner hints."""
        goal_lower = goal.lower()

        challenges: list[str] = [
            (
                f"Coordinating clean data boundaries and state transitions across "
                f"{', '.join(domain_analysis.sub_domains)}."
            ),
            (
                "Keeping frontend TypeScript contracts aligned with evolving Pydantic API schemas "
                "and Alembic migrations."
            ),
        ]

        risks: list[TechnicalRisk] = [
            TechnicalRisk(
                title="Ambiguous Requirements Causing Mid-Build Rework",
                severity="MEDIUM",
                impact="Unclarified stack or SLA choices can force schema or API redesign later.",
                mitigation=(
                    "Resolve missing information upfront and validate each module behind stable "
                    "service interfaces before adding downstream integrations."
                ),
            ),
            TechnicalRisk(
                title="Insufficient Ownership Isolation (IDOR / BOLA)",
                severity="HIGH",
                impact="Cross-user resource leaks could expose or mutate private workspace records.",
                mitigation=(
                    "Require authenticated user dependencies on every endpoint and enforce owner_id "
                    "filtering at the service layer with negative cross-user tests."
                ),
            ),
        ]

        if any(kw in goal_lower for kw in ("payment", "checkout", "stripe", "billing")):
            challenges.append(
                "Handling duplicate webhooks, partial payment failures, and inventory locking safely."
            )
            risks.append(
                TechnicalRisk(
                    title="Payment State Divergence or Duplicate Processing",
                    severity="CRITICAL",
                    impact="Webhook retries or network drops could double-charge or lose orders.",
                    mitigation=(
                        "Verify webhook signatures, enforce idempotency keys, and wrap status "
                        "updates inside atomic database transactions."
                    ),
                )
            )

        if any(kw in goal_lower for kw in ("ai", "llm", "agent", "rag")):
            challenges.append(
                "Validating non-deterministic LLM JSON outputs and keeping workflows operational offline."
            )
            risks.append(
                TechnicalRisk(
                    title="External LLM Outage, Latency, or Schema Drift",
                    severity="HIGH",
                    impact="Unbounded model responses or missing API keys can break orchestration.",
                    mitigation=(
                        "Route outputs through strict schema validation with bounded timeouts and "
                        "an explicit deterministic fallback path."
                    ),
                )
            )

        if any(kw in goal_lower for kw in ("admin", "dashboard", "analytics", "report")):
            challenges.append(
                "Preventing N+1 queries and slow aggregations as workspace volume grows."
            )

        approach = DevelopmentApproach(
            methodology="Iterative Vertical-Slice Delivery with Human-in-the-Loop Checkpoints",
            architecture_pattern=(
                f"Layered Modular Monolith ({domain_analysis.domain}): React UI -> FastAPI Routes -> "
                "Transactional Services -> SQLAlchemy/PostgreSQL + Isolated AI Engine"
            ),
            recommended_phases=[
                "Phase 1: Schema design, Alembic migrations, and ownership-enforced core models",
                "Phase 2: Service layer, Pydantic validation contracts, and REST API endpoints",
                "Phase 3: Frontend workspace integration, error states, and confirmation dialogs",
                "Phase 4: End-to-end automated regression tests, edge-case hardening, and CI checks",
            ],
            verification_strategy=(
                "Combine isolated pytest API/transaction tests (covering auth, ownership, and DB "
                "rollback) with TypeScript strict build checks before promoting changes."
            ),
        )

        planner_hints = [
            "Start with database schema/migrations and authentication ownership guards before feature endpoints.",
            "Include explicit validation and human-confirmation gates around high-impact workflows.",
            f"Break {domain_analysis.domain} requirements into small, testable milestones matching the 4 delivery phases.",
        ]
        if req_analysis.missing_information:
            planner_hints.append(
                "Schedule an early architecture clarification task to resolve open missing-information items."
            )

        return RiskAndApproachAnalysis(
            implementation_challenges=challenges,
            technical_risks=risks,
            development_approach=approach,
            planner_hints=planner_hints,
        )
