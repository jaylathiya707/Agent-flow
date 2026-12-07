"""Domain classification and contextual analysis for the Research Agent."""

from dataclasses import dataclass
import re

_DOMAIN_CATALOG: dict[str, dict[str, object]] = {
    "E-Commerce": {
        "keywords": (
            "e-commerce",
            "ecommerce",
            "cart",
            "checkout",
            "payment",
            "store",
            "product",
            "catalog",
            "inventory",
            "order",
        ),
        "sub_domains": ("Catalog & Inventory", "Checkout & Payments", "Order Lifecycle"),
        "context": (
            "Transactional commerce workflows require strict inventory consistency, "
            "idempotent checkout state transitions, and secure role boundaries between shoppers and admins."
        ),
    },
    "AI & Multi-Agent Platform": {
        "keywords": (
            "agent",
            "llm",
            "rag",
            "langgraph",
            "orchestration",
            "embedding",
            "pgvector",
            "prompt",
            "ai",
        ),
        "sub_domains": ("Model Orchestration", "Structured Output Validation", "Fallback Reliability"),
        "context": (
            "AI-driven systems require bounded schemas, deterministic fallbacks for offline or "
            "rate-limited providers, and strict verification before side-effecting state changes."
        ),
    },
    "FinTech": {
        "keywords": ("bank", "ledger", "invoice", "fintech", "transaction", "wallet", "billing"),
        "sub_domains": ("Double-Entry Ledger", "Audit Trail", "Reconciliation & Compliance"),
        "context": (
            "Financial workflows demand atomic transactions, immutable audit records, "
            "idempotency keys, and strict authorization isolation across accounts."
        ),
    },
    "Healthcare": {
        "keywords": ("patient", "clinic", "medical", "ehr", "appointment", "health"),
        "sub_domains": ("Clinical Scheduling", "Protected Health Records", "Access Auditing"),
        "context": (
            "Healthcare applications center on strict privacy boundaries, least-privilege access, "
            "reliable scheduling state machines, and traceable administrative actions."
        ),
    },
    "Education & LMS": {
        "keywords": ("course", "student", "quiz", "learning", "lms", "classroom"),
        "sub_domains": ("Curriculum Delivery", "Assessment & Grading", "Cohort Management"),
        "context": (
            "Learning platforms balance structured content hierarchies, role-scoped "
            "instructor/student views, and reliable submission and progress tracking."
        ),
    },
    "SaaS & Productivity": {
        "keywords": ("dashboard", "workspace", "crm", "task", "project", "analytics", "kanban"),
        "sub_domains": ("Workspace Management", "Task Workflows", "Operational Reporting"),
        "context": (
            "Multi-user productivity platforms emphasize fast CRUD workflows, owner-scoped "
            "isolation, predictable filtering/pagination, and actionable summary views."
        ),
    },
    "DevOps & Infrastructure": {
        "keywords": ("pipeline", "ci/cd", "deploy", "kubernetes", "docker", "telemetry", "gateway"),
        "sub_domains": ("Automation Pipelines", "Service Observability", "Rollout Safety"),
        "context": (
            "Infrastructure systems require idempotent deployment steps, clear health probes, "
            "secret isolation, and fast rollback guarantees."
        ),
    },
}


@dataclass(frozen=True)
class DomainAnalysis:
    """Identified primary domain, sub-domains, and operational domain context."""

    domain: str
    sub_domains: list[str]
    domain_context: str


class DomainAnalyzer:
    """Identifies the primary domain and architectural characteristics from a goal."""

    def analyze(self, goal: str) -> DomainAnalysis:
        """Classify a natural-language project goal into a structured DomainAnalysis."""
        cleaned = re.sub(r"\s+", " ", goal.strip())
        goal_lower = cleaned.lower()

        best_domain = "Web Application"
        best_hits = 0
        for domain, spec in _DOMAIN_CATALOG.items():
            keywords = spec["keywords"]
            assert isinstance(keywords, tuple)
            hits = sum(1 for kw in keywords if kw in goal_lower)
            if hits > best_hits:
                best_hits = hits
                best_domain = domain

        if best_domain in _DOMAIN_CATALOG:
            spec = _DOMAIN_CATALOG[best_domain]
            sub_domains = list(spec["sub_domains"])  # type: ignore[arg-type]
            domain_context = str(spec["context"])
        else:
            sub_domains = ["Core Domain API", "Interactive Client UI", "Persistence & Auth"]
            domain_context = (
                "General web applications benefit from clear API contracts, relational persistence "
                "with migrations, owner-scoped authentication, and end-to-end automated tests."
            )

        return DomainAnalysis(
            domain=best_domain,
            sub_domains=sub_domains,
            domain_context=domain_context,
        )
