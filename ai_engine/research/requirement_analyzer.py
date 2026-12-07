"""Requirement, assumption, and missing-information extraction for Research Agent."""

from dataclasses import dataclass
import re

from ai_engine.research.domain_analyzer import DomainAnalysis


@dataclass(frozen=True)
class RequirementAnalysis:
    """Extracted functional, technical, NFR, assumption, and gap signals."""

    functional_requirements: list[str]
    technical_requirements: list[str]
    non_functional_requirements: list[str]
    assumptions: list[str]
    missing_information: list[str]


def _extract_feature_clauses(goal: str) -> list[str]:
    normalized = re.sub(r"\s+", " ", goal.strip())
    match = re.search(r"\b(?:with|including|featuring|supporting)\s+(.+)$", normalized, re.I)
    clause_source = match.group(1) if match else normalized
    parts = re.split(r",|\band\b|;", clause_source)
    items: list[str] = []
    for part in parts:
        cleaned = part.strip(" .:-")
        if len(cleaned) >= 3:
            items.append(cleaned[:1].upper() + cleaned[1:])
    return list(dict.fromkeys(items)) or [normalized]


class RequirementAnalyzer:
    """Extracts functional, technical, and non-functional requirements plus gaps."""

    def analyze(
        self,
        goal: str,
        *,
        domain_analysis: DomainAnalysis,
        constraints: str | None = None,
        preferred_tech_stack: str | None = None,
    ) -> RequirementAnalysis:
        """Extract structured requirements, assumptions, and missing details."""
        cleaned_goal = re.sub(r"\s+", " ", goal.strip())
        goal_lower = cleaned_goal.lower()

        functional_reqs = _extract_feature_clauses(cleaned_goal)

        technical_reqs: list[str] = []
        if preferred_tech_stack and preferred_tech_stack.strip():
            technical_reqs.append(
                f"Align architecture with preferred stack: {preferred_tech_stack.strip()}"
            )

        if any(kw in goal_lower for kw in ("auth", "login", "user", "account", "admin", "role")):
            technical_reqs.append(
                "Password hashing, token-based authentication, and strict resource ownership checks"
            )
        if any(kw in goal_lower for kw in ("payment", "checkout", "stripe", "billing")):
            technical_reqs.append(
                "Idempotent payment transaction handling and signed webhook verification"
            )
        if any(kw in goal_lower for kw in ("search", "filter", "analytics", "dashboard")):
            technical_reqs.append(
                "Indexed database query endpoints with server-side pagination and aggregation"
            )
        if any(kw in goal_lower for kw in ("ai", "llm", "agent", "rag", "search")):
            technical_reqs.append(
                "Schema-validated model responses with deterministic offline fallback behavior"
            )

        technical_reqs.append(
            f"Normalized {domain_analysis.domain} relational schema with versioned Alembic migrations"
        )
        technical_reqs.append(
            "Layered backend separation across API routes, domain services, and persistence models"
        )

        nfrs = [
            "Security: Enforce authentication and per-user ownership isolation across all protected APIs.",
            "Reliability: Wrap multi-step database state changes in atomic transactions with clean rollback.",
            "Maintainability: Keep modular separation between UI, API routes, service layer, and AI engine.",
            "Testability: Provide automated unit and integration coverage using isolated test databases.",
        ]
        if constraints and constraints.strip():
            nfrs.append(f"Project Constraints: {constraints.strip()}")

        assumptions = [
            "The system will be built incrementally using modular milestones rather than a monolithic release.",
            "Core workflows will be backed by persistent storage and automated regression tests.",
        ]
        if any(kw in goal_lower for kw in ("payment", "admin", "delete", "deploy")):
            assumptions.append(
                "High-impact or irreversible operations require explicit user confirmation."
            )

        missing_info: list[str] = []
        if not preferred_tech_stack or not preferred_tech_stack.strip():
            missing_info.append(
                "Preferred technology stack was not specified (defaulted to standard modular stack recommendations)."
            )
        if not constraints or not constraints.strip():
            missing_info.append(
                "Delivery timeline, team size, budget, and compliance targets were not specified."
            )
        if not any(kw in goal_lower for kw in ("scale", "users", "traffic", "concurrent", "sla")):
            missing_info.append(
                "Expected concurrency, throughput, and availability SLA targets were not provided."
            )
        if "payment" in goal_lower and not any(
            gw in goal_lower for gw in ("stripe", "razorpay", "paypal")
        ):
            missing_info.append(
                "Specific payment gateway provider and regional currency/tax rules were not specified."
            )
        if any(kw in goal_lower for kw in ("ai", "llm", "agent")) and "budget" not in goal_lower:
            missing_info.append(
                "Target LLM latency limits, token budget, and hosting preference (cloud vs local) were not specified."
            )

        return RequirementAnalysis(
            functional_requirements=list(dict.fromkeys(functional_reqs)),
            technical_requirements=list(dict.fromkeys(technical_reqs)),
            non_functional_requirements=list(dict.fromkeys(nfrs)),
            assumptions=list(dict.fromkeys(assumptions)),
            missing_information=missing_info,
        )
