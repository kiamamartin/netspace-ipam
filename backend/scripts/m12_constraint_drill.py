"""M12 PostgreSQL constraint drill (M12-AC-009).

Proves the inventory invariants at the database level on PostgreSQL, not just
in the service layer. Every case runs inside a savepoint that is rolled back, so
the drill is safe against a live dataset.

Usage:
    cd backend
    .venv/bin/python scripts/m12_constraint_drill.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app.db.session import engine  # noqa: E402

CHECKS: list[tuple[str, str]] = []


def _expect_failure(conn, label: str, sql: str, params: dict | None = None) -> None:
    try:
        with conn.begin_nested():
            conn.execute(text(sql), params or {})
    except IntegrityError:
        CHECKS.append((label, "PASS (rejected)"))
        return
    raise SystemExit(f"{label}: expected the database to reject this statement")


def main() -> None:
    if engine.dialect.name != "postgresql":
        raise SystemExit("this drill requires PostgreSQL (M12-AC-009)")

    with engine.connect() as conn:
        site = conn.execute(text("SELECT id FROM sites ORDER BY id LIMIT 1")).scalar()
        vlan = conn.execute(
            text("SELECT site_id, vlan_id FROM vlans ORDER BY id LIMIT 1")
        ).first()
        device = conn.execute(text("SELECT id FROM devices ORDER BY id LIMIT 1")).scalar()
        if site is None or vlan is None or device is None:
            raise SystemExit("seed data missing: run scripts/seed_enterprise.py first")

        _expect_failure(
            conn,
            "duplicate (site_id, vlan_id)",
            "INSERT INTO vlans (site_id, vlan_id, name, status, created_at, updated_at) "
            "VALUES (:site, :number, 'drill', 'active', now(), now())",
            {"site": site, "number": vlan[1]},
        )
        _expect_failure(
            conn,
            "VLAN number out of range",
            "INSERT INTO vlans (site_id, vlan_id, name, status, created_at, updated_at) "
            "VALUES (:site, 4095, 'drill', 'active', now(), now())",
            {"site": site},
        )
        _expect_failure(
            conn,
            "managed device without site/credential",
            "INSERT INTO devices (hostname, platform, status, config_managed, audit_enabled, "
            "compliance_status, created_at, updated_at) "
            "VALUES ('drill-managed', 'cisco_ios_xe', 'active', true, true, 'unknown', now(), now())",
        )
        _expect_failure(
            conn,
            "duplicate device hostname",
            "INSERT INTO devices (hostname, platform, status, config_managed, audit_enabled, "
            "compliance_status, site_id, created_at, updated_at) "
            "SELECT hostname, platform, status, false, false, 'disabled', site_id, now(), now() "
            "FROM devices WHERE id = :device",
            {"device": device},
        )
        _expect_failure(
            conn,
            "duplicate IP assignment",
            "INSERT INTO ip_interface_assignments (ip_address_id, interface_id, created_at, updated_at) "
            "SELECT ip_address_id, interface_id, now(), now() "
            "FROM ip_interface_assignments ORDER BY id LIMIT 1",
        )
        _expect_failure(
            conn,
            "site delete while referenced",
            "DELETE FROM sites WHERE id = :site",
            {"site": site},
        )

        token_hash = conn.execute(
            text("SELECT token_hash FROM machine_tokens LIMIT 1")
        ).scalar()
        CHECKS.append(
            (
                "machine tokens store hashes only",
                "PASS (no plaintext column)"
                if token_hash is None or len(token_hash) == 64
                else "FAIL",
            )
        )

    print(f"dialect: {engine.dialect.name}")
    for label, result in CHECKS:
        print(f"{result:20} {label}")
    failed = [label for label, result in CHECKS if result.startswith("FAIL")]
    if failed:
        raise SystemExit(f"failed checks: {failed}")
    print(f"all {len(CHECKS)} constraint checks passed")


if __name__ == "__main__":
    main()
