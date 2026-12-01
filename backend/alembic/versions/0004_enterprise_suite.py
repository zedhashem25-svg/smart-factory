"""Add enterprise tables: machine_profiles, cmms_work_orders, assets_registry, erp_connections, erp_sync_logs, alarm_rules, control_command_logs, factory_sites

Revision ID: 0004_enterprise_suite
Revises: 0003_commercial_suite
Create Date: 2026-11-29 02:05:00.000000
"""
from __future__ import annotations

from alembic import op

revision = "0004_enterprise_suite"
down_revision = "0003_commercial_suite"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS factory_sites (
            factory_id TEXT NOT NULL,
            site_id TEXT NOT NULL,
            factory_name_ar TEXT NOT NULL,
            factory_name_en TEXT NOT NULL,
            site_name_ar TEXT NOT NULL,
            site_name_en TEXT NOT NULL,
            location_city TEXT NOT NULL DEFAULT '6th of October Industrial City',
            timezone TEXT NOT NULL DEFAULT 'Africa/Cairo',
            active BOOLEAN NOT NULL DEFAULT TRUE,
            PRIMARY KEY (factory_id, site_id)
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS machine_profiles (
            machine_id TEXT PRIMARY KEY,
            factory_id TEXT NOT NULL DEFAULT 'f1',
            site_id TEXT NOT NULL DEFAULT 's1',
            line_id TEXT NOT NULL DEFAULT 'l1',
            machine_name_ar TEXT NOT NULL,
            machine_name_en TEXT NOT NULL,
            manufacturer TEXT NOT NULL,
            model TEXT NOT NULL,
            serial_number TEXT NOT NULL,
            machine_type TEXT NOT NULL,
            installation_date TEXT NOT NULL,
            plc_vendor TEXT NOT NULL,
            plc_Address TEXT NOT NULL,
            protocol TEXT NOT NULL,
            mqtt_topic TEXT NOT NULL,
            nodered_flow_id TEXT NOT NULL DEFAULT 'tab-minj',
            control_mode TEXT NOT NULL DEFAULT 'MONITORING_ONLY',
            floor_x INTEGER NOT NULL DEFAULT 100,
            floor_y INTEGER NOT NULL DEFAULT 100,
            supported_tags TEXT NOT NULL DEFAULT 'power_kw,current_a,voltage_v,pf,temp_c,cycle_time_ms,total_count,good_count,reject_count'
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS cmms_work_orders (
            id BIGSERIAL PRIMARY KEY,
            wo_number TEXT NOT NULL,
            machine_id TEXT NOT NULL,
            maintenance_type TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'HIGH',
            title_ar TEXT NOT NULL,
            title_en TEXT NOT NULL,
            assigned_tech TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            trigger_rule TEXT NOT NULL DEFAULT 'Time-Based / Runtime Hours',
            estimated_cost_egp DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            spare_parts TEXT NOT NULL DEFAULT '',
            scheduled_date TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS assets_registry (
            asset_code TEXT PRIMARY KEY,
            machine_id TEXT NOT NULL,
            factory_id TEXT NOT NULL DEFAULT 'f1',
            site_id TEXT NOT NULL DEFAULT 's1',
            line_id TEXT NOT NULL DEFAULT 'l1',
            asset_name_ar TEXT NOT NULL,
            asset_name_en TEXT NOT NULL,
            category TEXT NOT NULL,
            acquisition_date TEXT NOT NULL,
            acquisition_value_egp DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            warranty_until TEXT NOT NULL,
            lifecycle_stage TEXT NOT NULL DEFAULT 'OPERATIONAL',
            criticality TEXT NOT NULL DEFAULT 'A-CRITICAL'
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS alarm_rules (
            rule_id TEXT PRIMARY KEY,
            metric_key TEXT NOT NULL,
            operator TEXT NOT NULL,
            threshold DOUBLE PRECISION NOT NULL,
            severity TEXT NOT NULL,
            title_ar TEXT NOT NULL,
            title_en TEXT NOT NULL,
            enabled BOOLEAN NOT NULL DEFAULT TRUE
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS erp_connections (
            conn_id TEXT PRIMARY KEY,
            erp_type TEXT NOT NULL,
            display_name TEXT NOT NULL,
            endpoint_url TEXT NOT NULL,
            auth_mode TEXT NOT NULL,
            protocol_type TEXT NOT NULL DEFAULT 'REST_JSON',
            sync_schedule TEXT NOT NULL DEFAULT 'Every 15m / Shift End',
            enabled BOOLEAN NOT NULL DEFAULT FALSE,
            status TEXT NOT NULL DEFAULT 'NOT_CONFIGURED',
            field_mapping_json TEXT NOT NULL DEFAULT '{}',
            last_sync_at TEXT NOT NULL DEFAULT '',
            last_sync_result TEXT NOT NULL DEFAULT ''
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS erp_sync_logs (
            id BIGSERIAL PRIMARY KEY,
            ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            conn_id TEXT NOT NULL,
            erp_type TEXT NOT NULL,
            direction TEXT NOT NULL DEFAULT 'OUTBOUND',
            records_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            detail TEXT NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS control_command_logs (
            id BIGSERIAL PRIMARY KEY,
            ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            machine_id TEXT NOT NULL,
            command_type TEXT NOT NULL,
            target_parameter TEXT NOT NULL,
            requested_value TEXT NOT NULL,
            actor TEXT NOT NULL,
            role TEXT NOT NULL,
            status TEXT NOT NULL,
            interlock_check TEXT NOT NULL
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS control_command_logs")
    op.execute("DROP TABLE IF EXISTS erp_sync_logs")
    op.execute("DROP TABLE IF EXISTS erp_connections")
    op.execute("DROP TABLE IF EXISTS alarm_rules")
    op.execute("DROP TABLE IF EXISTS assets_registry")
    op.execute("DROP TABLE IF EXISTS cmms_work_orders")
    op.execute("DROP TABLE IF EXISTS machine_profiles")
    op.execute("DROP TABLE IF EXISTS factory_sites")
