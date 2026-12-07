"""Architecture and technology stack recommender for the Research Agent."""

from ai_engine.research.domain_analyzer import DomainAnalysis
from ai_engine.research.schemas import TechnologyRecommendation


class TechnologyRecommender:
    """Recommends pragmatic technology choices grounded in project requirements."""

    def recommend(
        self,
        goal: str,
        *,
        domain_analysis: DomainAnalysis,
        preferred_tech_stack: str | None = None,
    ) -> list[TechnologyRecommendation]:
        """Generate structured technology recommendations respecting user stack preferences."""
        goal_lower = goal.lower()
        preferred = (preferred_tech_stack or "").strip()
        recommendations: list[TechnologyRecommendation] = []

        if preferred:
            recommendations.append(
                TechnologyRecommendation(
                    category="Requested Stack Alignment",
                    recommendation=preferred,
                    rationale=(
                        f"Honors user-specified stack constraints for the {domain_analysis.domain} "
                        "system to minimize onboarding and integration friction."
                    ),
                    tradeoffs=[
                        "Requires verifying team familiarity and library compatibility across modules."
                    ],
                    alternatives=["Modular FastAPI + React + PostgreSQL baseline"],
                )
            )

        recommendations.append(
            TechnologyRecommendation(
                category="Backend API Framework",
                recommendation="Python + FastAPI + Pydantic v2",
                rationale=(
                    "Provides typed request/response validation, clean dependency injection, "
                    "and OpenAPI documentation well suited for modular service orchestration."
                ),
                tradeoffs=["Requires explicit async vs sync discipline with SQLAlchemy sessions."],
                alternatives=["Django REST Framework", "Node.js + NestJS"],
            )
        )

        recommendations.append(
            TechnologyRecommendation(
                category="Frontend Client",
                recommendation="React + TypeScript + Tailwind CSS",
                rationale=(
                    "Strongly typed component state reduces integration bugs between complex "
                    "forms, dashboards, and confirmation workflows."
                ),
                tradeoffs=["Requires disciplined shared API types between backend schemas and UI."],
                alternatives=["Next.js", "Vue 3 + TypeScript"],
            )
        )

        recommendations.append(
            TechnologyRecommendation(
                category="Primary Database & Migrations",
                recommendation="PostgreSQL + SQLAlchemy 2.0 + Alembic",
                rationale=(
                    f"Relational ACID guarantees and explicit schema migrations protect data "
                    f"integrity in {domain_analysis.domain} workflows."
                ),
                tradeoffs=["Schema changes require coordinated upgrade/downgrade migration scripts."],
                alternatives=["MySQL 8", "Managed Cloud SQL"],
            )
        )

        if any(kw in goal_lower for kw in ("auth", "user", "admin", "login", "role")):
            recommendations.append(
                TechnologyRecommendation(
                    category="Authentication & Authorization",
                    recommendation="Short-lived JWT Access Tokens + HttpOnly Refresh Rotation + Argon2",
                    rationale=(
                        "Balances stateless API verification with revocable refresh sessions and "
                        "memory-hard password hashing."
                    ),
                    tradeoffs=["Needs CSRF-safe cookie settings and refresh reuse detection."],
                    alternatives=["OAuth2 / OIDC Identity Provider (Auth0, Keycloak)"],
                )
            )

        if any(kw in goal_lower for kw in ("payment", "checkout", "stripe", "billing")):
            recommendations.append(
                TechnologyRecommendation(
                    category="Payments Integration",
                    recommendation="Hosted Checkout + Idempotent Webhook Processor",
                    rationale=(
                        "Offloads card handling scope while keeping local order state synchronized "
                        "via verified asynchronous webhooks."
                    ),
                    tradeoffs=["Requires dead-letter handling and signature replay protection."],
                    alternatives=["Stripe Payment Links", "Adyen / Razorpay SDK"],
                )
            )

        if any(kw in goal_lower for kw in ("ai", "llm", "agent", "rag", "search")):
            recommendations.append(
                TechnologyRecommendation(
                    category="AI & Vector Layer",
                    recommendation="Provider-Agnostic JSON Adapter + Deterministic Fallback",
                    rationale=(
                        "Prevents outages, rate limits, or missing API keys from blocking "
                        "end-to-end execution workflows."
                    ),
                    tradeoffs=["Fallback heuristics offer narrower synthesis than live frontier models."],
                    alternatives=["pgvector semantic retrieval + queued worker execution"],
                )
            )

        return recommendations
