"""Add approval spec hashes and encrypted workflow task override storage.

Revision ID: 0010_phase9_sec_hardening
Revises: 0009_phase9_external_tools
Create Date: 2026-12-07

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0010_phase9_sec_hardening"
down_revision: Union[str, Sequence[str], None] = "0009_phase9_external_tools"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add cryptographic approval-binding hashes and encrypted secret payload columns."""
    op.add_column(
        "execution_sessions",
        sa.Column("approved_spec_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "execution_sessions",
        sa.Column("encrypted_task_specs", sa.Text(), nullable=True),
    )
    op.add_column(
        "workflow_runs",
        sa.Column("encrypted_task_overrides", sa.Text(), nullable=True),
    )
    op.add_column(
        "workflow_runs",
        sa.Column("approved_spec_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "workflow_runs",
        sa.Column("tool_approval_hash", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    """Revert Phase 9 security hardening columns cleanly."""
    op.drop_column("workflow_runs", "tool_approval_hash")
    op.drop_column("workflow_runs", "approved_spec_hash")
    op.drop_column("workflow_runs", "encrypted_task_overrides")
    op.drop_column("execution_sessions", "encrypted_task_specs")
    op.drop_column("execution_sessions", "approved_spec_hash")
