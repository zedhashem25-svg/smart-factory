"""Add authentication, sessions, branches, system_settings, and branch_id columns.

Revision ID: 0005_auth_and_branch_foundation
Revises: 0004_enterprise_suite
Create Date: 2026-12-03 23:05:00.000000
"""
from __future__ import annotations

from alembic import op

revision = "0005_auth_and_branch_foundation"
down_revision = "0004_enterprise_suite"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS branches (
            branch_id TEXT PRIMARY KEY,
            factory_id TEXT NOT NULL,
            site_id TEXT NOT NULL,
            node_id TEXT NOT NULL,
            name_ar TEXT NOT NULL,
            name_en TEXT NOT NULL,
            is_local BOOLEAN NOT NULL DEFAULT TRUE,
            active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

    op.execute("""
        INSERT INTO branches (branch_id, factory_id, site_id, node_id, name_ar, name_en, is_local, active)
        VALUES (
            'f1',
            'f1',
            's1',
            'edge-node-f1',
            'مصنع السادس من أكتوبر للبلاستيك والتعبئة (f1)',
            '6th of October Plastics & Packaging Plant (f1)',
            TRUE,
            TRUE
        )
        ON CONFLICT (branch_id) DO NOTHING
    """)

    op.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id BIGSERIAL PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            full_name TEXT NOT NULL,
            role TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            branch_id TEXT NOT NULL DEFAULT 'f1' REFERENCES branches(branch_id),
            scope TEXT NOT NULL DEFAULT 'branch',
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            failed_login_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_users_username ON users (username)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_users_branch_id ON users (branch_id)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS user_sessions (
            id BIGSERIAL PRIMARY KEY,
            token_hash TEXT NOT NULL UNIQUE,
            user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            branch_id TEXT NOT NULL DEFAULT 'f1',
            ip_address TEXT NOT NULL DEFAULT '',
            user_agent TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ NULL
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_user_sessions_user_id ON user_sessions (user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_user_sessions_expires_at ON user_sessions (expires_at)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS system_settings (
            key TEXT PRIMARY KEY,
            branch_id TEXT NOT NULL DEFAULT 'f1',
            value_json TEXT NOT NULL,
            updated_by TEXT NOT NULL DEFAULT 'system',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

    # Non-destructive multi-branch readiness on existing operational tables
    for table_name in (
        "audit_logs",
        "work_orders",
        "downtime_events",
        "system_alerts",
        "cmms_work_orders",
        "erp_connections",
        "erp_sync_logs",
        "control_command_logs",
    ):
        op.execute(f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS branch_id TEXT NOT NULL DEFAULT 'f1'")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_user_sessions_expires_at")
    op.execute("DROP INDEX IF EXISTS ix_user_sessions_user_id")
    op.execute("DROP TABLE IF EXISTS user_sessions")
    op.execute("DROP INDEX IF EXISTS ix_users_branch_id")
    op.execute("DROP INDEX IF EXISTS ix_users_username")
    op.execute("DROP TABLE IF EXISTS users")
    op.execute("DROP TABLE IF EXISTS system_settings")
    op.execute("DROP TABLE IF EXISTS branches")
