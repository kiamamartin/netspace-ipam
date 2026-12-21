"""Record the request correlation ID on audit events (M12-AC-010).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-21

Additive only: one nullable, indexed column on ``audit_events``. Existing rows
keep NULL; the downgrade drops the column and index.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_events", sa.Column("correlation_id", sa.String(length=64), nullable=True))
    op.create_index("ix_audit_events_correlation_id", "audit_events", ["correlation_id"])


def downgrade() -> None:
    op.drop_index("ix_audit_events_correlation_id", table_name="audit_events")
    with op.batch_alter_table("audit_events") as batch:
        batch.drop_column("correlation_id")
