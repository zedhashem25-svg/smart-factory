"""Add work_orders, downtime_events, and system_alerts tables for Commercial v1.0

Revision ID: 0003_commercial_suite
Revises: 0002_rbac_audit_log
Create Date: 2026-11-28 00:00:00.000000
"""
from __future__ import annotations

from alembic import op

revision = "0003_commercial_suite"
down_revision = "0002_rbac_audit_log"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS work_orders (
            machine_id TEXT PRIMARY KEY,
            order_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            machine_title_ar TEXT NOT NULL,
            protocol_label TEXT NOT NULL,
            target_qty BIGINT NOT NULL DEFAULT 6000,
            ideal_cycle_ms DOUBLE PRECISION NOT NULL DEFAULT 4000.0,
            unit_value_egp DOUBLE PRECISION NOT NULL DEFAULT 3.50,
            downtime_hour_cost_egp DOUBLE PRECISION NOT NULL DEFAULT 6500.0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS downtime_events (
            id BIGSERIAL PRIMARY KEY,
            ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            machine_id TEXT NOT NULL,
            state_desc TEXT NOT NULL DEFAULT 'FAULT',
            duration_min DOUBLE PRECISION NOT NULL DEFAULT 15.0,
            reason_code TEXT NOT NULL,
            reason_label_ar TEXT NOT NULL,
            cost_loss_egp DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            note TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT 'operator-01'
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_downtime_events_ts
        ON downtime_events (ts DESC, id DESC)
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS system_alerts (
            id BIGSERIAL PRIMARY KEY,
            ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            machine_id TEXT NOT NULL,
            severity TEXT NOT NULL,
            category TEXT NOT NULL,
            title_ar TEXT NOT NULL,
            detail_ar TEXT NOT NULL,
            impact_egp_hr DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            acknowledged BOOLEAN NOT NULL DEFAULT FALSE,
            ack_by TEXT NOT NULL DEFAULT ''
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_system_alerts_ts
        ON system_alerts (ts DESC, id DESC)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_system_alerts_ts")
    op.execute("DROP TABLE IF EXISTS system_alerts")
    op.execute("DROP INDEX IF EXISTS ix_downtime_events_ts")
    op.execute("DROP TABLE IF EXISTS downtime_events")
    op.execute("DROP TABLE IF EXISTS work_orders")
