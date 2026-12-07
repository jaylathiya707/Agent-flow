"""SQLAlchemy ORM model for persistent Phase 6A Research Agent reports."""

from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import Boolean, Enum, ForeignKey, JSON, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ResearchValidationStatus

if TYPE_CHECKING:
    from app.models.planner import PlanningSession
    from app.models.user import User


class ResearchReport(Base, TimestampMixin):
    """Persisted AI/fallback research report owned by an authenticated user."""

    __tablename__ = "research_reports"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    constraints: Mapped[str | None] = mapped_column(Text, nullable=True)
    preferred_tech_stack: Mapped[str | None] = mapped_column(String(255), nullable=True)

    report_title: Mapped[str] = mapped_column(String(200), nullable=False)
    executive_summary: Mapped[str] = mapped_column(Text, nullable=False)
    objective: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    sub_domains_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    domain_context: Mapped[str] = mapped_column(Text, nullable=False)

    functional_requirements_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    technical_requirements_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    non_functional_requirements_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    technology_recommendations_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    implementation_challenges_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    technical_risks_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    development_approach_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    assumptions_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    missing_information_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    planner_hints_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    knowledge_basis_note: Mapped[str] = mapped_column(Text, nullable=False)

    validation_status: Mapped[ResearchValidationStatus] = mapped_column(
        Enum(
            ResearchValidationStatus,
            name="research_validation_status",
            native_enum=False,
            length=24,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        default=ResearchValidationStatus.VALID,
        server_default=text("'VALID'"),
        nullable=False,
    )
    validation_warnings_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    repaired_issues_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )

    generation_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    is_fallback: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    fallback_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    owner: Mapped["User"] = relationship(back_populates="research_reports")
    planning_sessions: Mapped[list["PlanningSession"]] = relationship(
        back_populates="research_report",
    )
