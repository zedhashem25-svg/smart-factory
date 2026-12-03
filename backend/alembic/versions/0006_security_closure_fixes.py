"""Add PostgreSQL-backed login_rate_limits table and branch_id indexes for Phase 3A closure.

Revision ID: 0006_security_closure_fixes
Revises: 0005_auth_and_branch_foundation
Create Date: 2026-12-03 23:28:00.000000
"""
from __future__ import annotations

from alembic import op

revision = "0006_security_closure_fixes"
down_revision = "0005_auth_and_branch_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS login_rate_limits (
            id BIGSERIAL PRIMARY KEY,
            ip_address TEXT NOT NULL,
            attempted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_login_rate_limits_ip_time
        ON login_rate_limits (ip_address, attempted_at DESC)
    """)

    # Branch isolation indexes on operational tables
    for table_name in (
        "audit_logs",
        "work_orders",
        "downtime_events",
        "cmms_work_orders",
        "control_command_logs",
        "erp_connections",
        "erp_sync_logs",
    ):
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_{table_name}_branch_id ON {table_name} (branch_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_login_rate_limits_ip_time")
    op.execute("DROP TABLE IF EXISTS login_rate_limits")
