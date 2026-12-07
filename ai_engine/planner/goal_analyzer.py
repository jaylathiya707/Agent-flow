"""Goal analysis component extracting domain, requirements, gaps, and assumptions."""

import re

from ai_engine.planner.schemas import GoalAnalysis, ResearchContextInput

_DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "E-Commerce": ("e-commerce", "ecommerce", "cart", "checkout", "payment", "store", "product"),
    "AI & Multi-Agent Platform": ("agent", "llm", "rag", "langgraph", "orchestration", "ai"),
    "FinTech": ("bank", "ledger", "invoice", "fintech", "transaction", "wallet"),
    "Healthcare": ("patient", "clinic", "medical", "ehr", "appointment", "health"),
    "Education & LMS": ("course", "student", "quiz", "learning", "lms", "classroom"),
    "SaaS & Productivity": ("dashboard", "workspace", "crm", "task", "project", "analytics"),
}


def _detect_domain(goal_lower: str) -> str:
    best_domain = "Web Application"
    best_hits = 0
    for domain, keywords in _DOMAIN_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in goal_lower)
        if hits > best_hits:
            best_hits = hits
            best_domain = domain
    return best_domain


def _extract_clauses(goal: str) -> list[str]:
    """Split natural-language feature clauses into clean requirement statements."""
    normalized = re.sub(r"\s+", " ", goal.strip())
    # Look for "with ..." or "including ..." feature lists first.
    match = re.search(r"\b(?:with|including|featuring|supporting)\s+(.+)$", normalized, re.I)
    clause_source = match.group(1) if match else normalized
    parts = re.split(r",|\band\b|;", clause_source)
    cleaned: list[str] = []
    for part in parts:
        item = part.strip(" .:-")
        if len(item) >= 3:
            cleaned.append(item[:1].upper() + item[1:])
    return cleaned


class GoalAnalyzer:
    """Extracts structured requirements, constraints, gaps, and assumptions from a goal."""

    def analyze(
        self,
        goal: str,
        *,
        constraints: str | None = None,
        preferred_tech_stack: str | None = None,
        research_context: ResearchContextInput | None = None,
    ) -> GoalAnalysis:
        """Analyze a natural-language objective into a structured GoalAnalysis."""
        cleaned_goal = re.sub(r"\s+", " ", goal.strip())
        goal_lower = cleaned_goal.lower()
        domain = _detect_domain(goal_lower)
        if research_context and research_context.domain and research_context.domain.strip():
            domain = research_context.domain.strip()[:120]

        clauses = _extract_clauses(cleaned_goal)
        functional_reqs = list(dict.fromkeys(clauses)) or [cleaned_goal]
        if research_context and research_context.functional_requirements:
            functional_reqs = list(
                dict.fromkeys(
                    [*functional_reqs, *research_context.functional_requirements]
                )
            )

        tech_reqs: list[str] = []
        if preferred_tech_stack and preferred_tech_stack.strip():
            tech_reqs.append(f"Use preferred technology stack: {preferred_tech_stack.strip()}")
        if any(kw in goal_lower for kw in ("auth", "login", "user", "account", "admin")):
            tech_reqs.append("Secure authentication, password hashing, and role-based access control")
        if any(kw in goal_lower for kw in ("payment", "stripe", "checkout", "billing")):
            tech_reqs.append("Idempotent payment webhook handling and PCI-safe checkout integration")
        if any(kw in goal_lower for kw in ("dashboard", "admin", "analytics", "report")):
            tech_reqs.append("Aggregated reporting APIs and responsive management UI")
        tech_reqs.append("Relational persistence with schema migrations and automated tests")

        parsed_constraints: list[str] = []
        if constraints and constraints.strip():
            for line in re.split(r"[\n;]+", constraints.strip()):
                stripped = line.strip(" -•")
                if stripped:
                    parsed_constraints.append(stripped)

        missing_info: list[str] = []
        if not preferred_tech_stack or not preferred_tech_stack.strip():
            missing_info.append("Preferred technology stack was not specified.")
        if not constraints or not constraints.strip():
            missing_info.append("Target timeline, budget, and compliance constraints were not specified.")
        if "payment" in goal_lower and not any(
            gw in goal_lower for gw in ("stripe", "razorpay", "paypal")
        ):
            missing_info.append("Specific payment gateway provider (e.g., Stripe, Razorpay) not specified.")

        assumptions = [
            "Project will be delivered incrementally across setup, core features, and hardening milestones.",
            "Automated API and integration tests will validate each core workflow before release.",
        ]
        if any(kw in goal_lower for kw in ("payment", "admin", "delete")):
            assumptions.append(
                "High-impact operations (payments, schema changes, admin controls) require human review."
            )

        if research_context:
            if research_context.technical_requirements:
                tech_reqs.extend(research_context.technical_requirements)
            if research_context.recommended_technologies:
                tech_reqs.append(
                    "Research-recommended technologies: "
                    + "; ".join(research_context.recommended_technologies[:5])
                )
            if research_context.missing_information:
                missing_info = list(
                    dict.fromkeys([*missing_info, *research_context.missing_information])
                )
            if research_context.assumptions:
                assumptions = list(
                    dict.fromkeys([*assumptions, *research_context.assumptions])
                )

        return GoalAnalysis(
            main_objective=cleaned_goal,
            domain=domain,
            functional_requirements=functional_reqs,
            technical_requirements=list(dict.fromkeys(tech_reqs)),
            constraints=parsed_constraints,
            missing_information=missing_info,
            assumptions=assumptions,
        )
