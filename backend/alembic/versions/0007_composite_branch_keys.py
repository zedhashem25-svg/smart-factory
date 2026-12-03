"""Convert operational table primary keys to composite (branch_id, id) keys non-destructively.

Revision ID: 0007_composite_branch_keys
Revises: 0006_security_closure_fixes
Create Date: 2026-12-03 23:48:00.000000

Allows multiple branches to share identical machine_id, conn_id, or setting keys
without cross-branch conflicts or ON CONFLICT branch hijacking.
"""
from __future__ import annotations

from alembic import op

revision = "0007_composite_branch_keys"
down_revision = "0006_security_closure_fixes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. work_orders: PRIMARY KEY (branch_id, machine_id)
    op.execute("ALTER TABLE work_orders DROP CONSTRAINT IF EXISTS work_orders_pkey")
    op.execute("ALTER TABLE work_orders ADD CONSTRAINT work_orders_pkey PRIMARY KEY (branch_id, machine_id)")

    # 2. erp_connections: PRIMARY KEY (branch_id, conn_id)
    op.execute("ALTER TABLE erp_connections DROP CONSTRAINT IF EXISTS erp_connections_pkey")
    op.execute("ALTER TABLE erp_connections ADD CONSTRAINT erp_connections_pkey PRIMARY KEY (branch_id, conn_id)")

    # 3. system_settings: PRIMARY KEY (branch_id, key)
    op.execute("ALTER TABLE system_settings DROP CONSTRAINT IF EXISTS system_settings_pkey")
    op.execute("ALTER TABLE system_settings ADD CONSTRAINT system_settings_pkey PRIMARY KEY (branch_id, key)")


def downgrade() -> None:
    op.execute("ALTER TABLE system_settings DROP CONSTRAINT IF EXISTS system_settings_pkey")
    op.execute("ALTER TABLE system_settings ADD CONSTRAINT system_settings_pkey PRIMARY KEY (key)")

    op.execute("ALTER TABLE erp_connections DROP CONSTRAINT IF EXISTS erp_connections_pkey")
    op.execute("ALTER TABLE erp_connections ADD CONSTRAINT erp_connections_pkey PRIMARY KEY (conn_id)")

    op.execute("ALTER TABLE work_orders DROP CONSTRAINT IF EXISTS work_orders_pkey")
    op.execute("ALTER TABLE work_orders ADD CONSTRAINT work_orders_pkey PRIMARY KEY (machine_id)")
