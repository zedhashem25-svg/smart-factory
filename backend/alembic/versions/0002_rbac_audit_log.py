"""Add audit_logs table for RBAC and security event tracking

Revision ID: 0002_rbac_audit_log
Revises: 0001_initial_telemetry
Create Date: 2026-11-27 20:18:00.000000
"""
from __future__ import annotations

from alembic import op

revision = "0002_rbac_audit_log"
down_revision = "0001_initial_telemetry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id BIGSERIAL PRIMARY KEY,
            ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            actor TEXT NOT NULL,
            role TEXT NOT NULL,
            action TEXT NOT NULL,
            resource TEXT NOT NULL,
            outcome TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT ''
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_audit_logs_ts
        ON audit_logs (ts DESC, id DESC)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_audit_logs_ts")
    op.execute("DROP TABLE IF EXISTS audit_logs")
