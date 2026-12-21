"""Verify the Alembic migration creates the complete schema."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path

from alembic import command
from alembic.config import Config

BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_upgrade_head_creates_all_tables() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "migrated.db"
        os.environ["NETSPACE_DATABASE_URL"] = f"sqlite:///{db_path}"
        try:
            cfg = Config(str(BACKEND_DIR / "alembic.ini"))
            cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
            cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
            command.upgrade(cfg, "head")
        finally:
            os.environ["NETSPACE_DATABASE_URL"] = "sqlite:///:memory:"

        con = sqlite3.connect(db_path)
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.close()
        assert {
            "networks",
            "subnets",
            "ip_addresses",
            "departments",
            "allocation_plans",
            "audit_events",
            "sites",
            "vlans",
            "devices",
            "device_interfaces",
            "ip_interface_assignments",
            "machine_tokens",
            "alembic_version",
        } <= tables


def test_m12_backfill_links_legacy_site_and_vlan_data() -> None:
    """Migration 0004 backfills the registries from legacy text/number fields."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "backfill.db"
        cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
        command.upgrade(cfg, "0003")

        now = "2026-12-01 00:00:00"
        con = sqlite3.connect(db_path)
        con.execute(
            "INSERT INTO networks (id, name, cidr, family, description, environment, site, status, created_at, updated_at) "
            "VALUES (1, 'HQ', '10.10.0.0/16', 4, NULL, 'production', 'London HQ', 'active', ?, ?)",
            (now, now),
        )
        con.execute(
            "INSERT INTO subnets (id, network_id, name, cidr, prefix_length, vlan_id, gateway, status, description, "
            "created_at, updated_at) VALUES (1, 1, 'HQ-Users', '10.10.0.0/24', 24, 10, NULL, 'allocated', NULL, ?, ?)",
            (now, now),
        )
        con.commit()
        con.close()

        command.upgrade(cfg, "head")
        con = sqlite3.connect(db_path)
        site = con.execute("SELECT id, code, name FROM sites").fetchall()
        vlan = con.execute("SELECT site_id, vlan_id, name FROM vlans").fetchall()
        links = con.execute("SELECT site_id FROM networks").fetchall()
        subnet_ref = con.execute("SELECT vlan_ref_id, vlan_id FROM subnets").fetchone()
        con.close()

    assert site == [(1, "LONDON-HQ", "London HQ")]
    assert vlan == [(1, 10, "HQ-Users")]
    assert links == [(1,)]
    assert subnet_ref is not None and subnet_ref[0] is not None  # registry link set
    assert subnet_ref[1] == 10  # legacy field preserved



def test_m12_downgrade_restores_legacy_shape() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "downgrade-m12.db"
        cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "0003")

        con = sqlite3.connect(db_path)
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        subnet_columns = {row[1] for row in con.execute("PRAGMA table_info(subnets)")}
        network_columns = {row[1] for row in con.execute("PRAGMA table_info(networks)")}
        con.close()

    assert not ({"sites", "vlans", "devices", "device_interfaces", "machine_tokens"} & tables)
    assert "vlan_ref_id" not in subnet_columns
    assert "site_id" not in network_columns
    assert "vlan_id" in subnet_columns  # legacy field survives the downgrade


def test_audit_correlation_id_migration_is_reversible() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "corr.db"
        cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
        command.upgrade(cfg, "head")
        con = sqlite3.connect(db_path)
        upgraded = {row[1] for row in con.execute("PRAGMA table_info(audit_events)")}
        con.close()
        command.downgrade(cfg, "0004")
        con = sqlite3.connect(db_path)
        downgraded = {row[1] for row in con.execute("PRAGMA table_info(audit_events)")}
        con.close()
    assert "correlation_id" in upgraded
    assert "correlation_id" not in downgraded and "summary" in downgraded


def test_downgrade_removes_tables() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "downgraded.db"
        cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "base")
        con = sqlite3.connect(db_path)
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.close()
        assert "networks" not in tables
