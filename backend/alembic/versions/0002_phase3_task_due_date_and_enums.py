"""Add due_date to tasks and standardize Phase 3 status and priority values.

Revision ID: 0002_phase3_due_date
Revises: 0001_initial_core_models
Create Date: 2026-12-06

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0002_phase3_due_date"
down_revision: Union[str, Sequence[str], None] = "0001_initial_core_models"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _drop_postgres_check_constraints(table_name: str) -> None:
    """Drop existing CHECK constraints on a PostgreSQL table regardless of generated name."""
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = to_regclass(:table_name) AND contype = 'c'"
        ),
        {"table_name": table_name},
    ).fetchall()
    for (constraint_name,) in rows:
        safe_name = str(constraint_name).replace('"', '""')
        op.execute(sa.text(f'ALTER TABLE "{table_name}" DROP CONSTRAINT "{safe_name}"'))


def _get_sqlite_check_constraint_names(table_name: str) -> list[str]:
    """Inspect existing named CHECK constraints on a SQLite table."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return [
        str(item["name"])
        for item in inspector.get_check_constraints(table_name)
        if item.get("name")
    ]


def _migrate_rows_to_phase3() -> None:
    """Normalize existing lowercase Phase 2 status/priority rows to Phase 3 values."""
    status_mapping = {
        "pending": "TODO",
        "in_progress": "IN_PROGRESS",
        "completed": "COMPLETED",
        "awaiting_approval": "AWAITING_APPROVAL",
        "failed": "FAILED",
        "cancelled": "CANCELLED",
    }
    for old_val, new_val in status_mapping.items():
        op.execute(
            sa.text("UPDATE tasks SET status = :new_val WHERE status = :old_val").bindparams(
                old_val=old_val,
                new_val=new_val,
            )
        )

    priority_mapping = {
        "low": "LOW",
        "medium": "MEDIUM",
        "high": "HIGH",
        "critical": "URGENT",
    }
    for old_val, new_val in priority_mapping.items():
        op.execute(
            sa.text("UPDATE tasks SET priority = :new_val WHERE priority = :old_val").bindparams(
                old_val=old_val,
                new_val=new_val,
            )
        )


def _migrate_rows_to_phase2() -> None:
    """Revert Phase 3 status/priority values back to Phase 2 values during downgrade."""
    status_mapping = {
        "TODO": "pending",
        "IN_PROGRESS": "in_progress",
        "COMPLETED": "completed",
        "AWAITING_APPROVAL": "awaiting_approval",
        "FAILED": "failed",
        "CANCELLED": "cancelled",
    }
    for new_val, old_val in status_mapping.items():
        op.execute(
            sa.text("UPDATE tasks SET status = :old_val WHERE status = :new_val").bindparams(
                old_val=old_val,
                new_val=new_val,
            )
        )

    priority_mapping = {
        "LOW": "low",
        "MEDIUM": "medium",
        "HIGH": "high",
        "URGENT": "critical",
    }
    for new_val, old_val in priority_mapping.items():
        op.execute(
            sa.text("UPDATE tasks SET priority = :old_val WHERE priority = :new_val").bindparams(
                old_val=old_val,
                new_val=new_val,
            )
        )


def upgrade() -> None:
    """Add tasks.due_date and update status/priority columns and constraints."""
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "postgresql":
        if not op.get_context().as_sql:
            _drop_postgres_check_constraints("tasks")
        else:
            op.execute(sa.text('ALTER TABLE "tasks" DROP CONSTRAINT IF EXISTS "task_status"'))
            op.execute(sa.text('ALTER TABLE "tasks" DROP CONSTRAINT IF EXISTS "task_priority"'))

        op.alter_column(
            "tasks",
            "status",
            existing_type=sa.String(length=17),
            type_=sa.String(length=32),
            existing_nullable=False,
            server_default=sa.text("'TODO'"),
        )
        op.alter_column(
            "tasks",
            "priority",
            existing_type=sa.String(length=8),
            type_=sa.String(length=16),
            existing_nullable=False,
            server_default=sa.text("'MEDIUM'"),
        )
        _migrate_rows_to_phase3()
        op.create_check_constraint(
            "task_status",
            "tasks",
            "status IN ('TODO', 'IN_PROGRESS', 'COMPLETED', 'AWAITING_APPROVAL', 'FAILED', 'CANCELLED')",
        )
        op.create_check_constraint(
            "task_priority",
            "tasks",
            "priority IN ('LOW', 'MEDIUM', 'HIGH', 'URGENT')",
        )
        op.add_column(
            "tasks",
            sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index(op.f("ix_tasks_due_date"), "tasks", ["due_date"], unique=False)
    else:
        existing_checks = _get_sqlite_check_constraint_names("tasks")
        with op.batch_alter_table("tasks", recreate="always") as batch_op:
            for constraint_name in existing_checks:
                batch_op.drop_constraint(op.f(constraint_name), type_="check")
            batch_op.alter_column(
                "status",
                existing_type=sa.String(length=17),
                type_=sa.String(length=32),
                existing_nullable=False,
                server_default=sa.text("'TODO'"),
            )
            batch_op.alter_column(
                "priority",
                existing_type=sa.String(length=8),
                type_=sa.String(length=16),
                existing_nullable=False,
                server_default=sa.text("'MEDIUM'"),
            )
            batch_op.add_column(
                sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
            )
            batch_op.create_index(op.f("ix_tasks_due_date"), ["due_date"], unique=False)

        _migrate_rows_to_phase3()

        with op.batch_alter_table("tasks", recreate="always") as batch_op:
            batch_op.create_check_constraint(
                "task_status",
                "status IN ('TODO', 'IN_PROGRESS', 'COMPLETED', 'AWAITING_APPROVAL', 'FAILED', 'CANCELLED')",
            )
            batch_op.create_check_constraint(
                "task_priority",
                "priority IN ('LOW', 'MEDIUM', 'HIGH', 'URGENT')",
            )


def downgrade() -> None:
    """Remove tasks.due_date and restore Phase 2 status/priority columns and constraints."""
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "postgresql":
        op.drop_index(op.f("ix_tasks_due_date"), table_name="tasks")
        op.drop_column("tasks", "due_date")

        if not op.get_context().as_sql:
            _drop_postgres_check_constraints("tasks")
        else:
            op.execute(sa.text('ALTER TABLE "tasks" DROP CONSTRAINT IF EXISTS "ck_tasks_task_status"'))
            op.execute(sa.text('ALTER TABLE "tasks" DROP CONSTRAINT IF EXISTS "ck_tasks_task_priority"'))

        _migrate_rows_to_phase2()
        op.alter_column(
            "tasks",
            "status",
            existing_type=sa.String(length=32),
            type_=sa.String(length=17),
            existing_nullable=False,
            server_default=sa.text("'pending'"),
        )
        op.alter_column(
            "tasks",
            "priority",
            existing_type=sa.String(length=16),
            type_=sa.String(length=8),
            existing_nullable=False,
            server_default=sa.text("'medium'"),
        )
        op.create_check_constraint(
            "task_status",
            "tasks",
            "status IN ('pending', 'in_progress', 'awaiting_approval', 'completed', 'failed', 'cancelled')",
        )
        op.create_check_constraint(
            "task_priority",
            "tasks",
            "priority IN ('low', 'medium', 'high', 'critical')",
        )
    else:
        existing_checks = _get_sqlite_check_constraint_names("tasks")
        with op.batch_alter_table("tasks", recreate="always") as batch_op:
            for constraint_name in existing_checks:
                batch_op.drop_constraint(op.f(constraint_name), type_="check")
            batch_op.drop_index(op.f("ix_tasks_due_date"))
            batch_op.drop_column("due_date")

        _migrate_rows_to_phase2()

        with op.batch_alter_table("tasks", recreate="always") as batch_op:
            batch_op.alter_column(
                "status",
                existing_type=sa.String(length=32),
                type_=sa.String(length=17),
                existing_nullable=False,
                server_default=sa.text("'pending'"),
            )
            batch_op.alter_column(
                "priority",
                existing_type=sa.String(length=16),
                type_=sa.String(length=8),
                existing_nullable=False,
                server_default=sa.text("'medium'"),
            )
            batch_op.create_check_constraint(
                "task_status",
                "status IN ('pending', 'in_progress', 'awaiting_approval', 'completed', 'failed', 'cancelled')",
            )
            batch_op.create_check_constraint(
                "task_priority",
                "priority IN ('low', 'medium', 'high', 'critical')",
            )
