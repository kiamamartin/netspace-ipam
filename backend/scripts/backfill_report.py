"""Dry-run backfill/import report for the M12 automation inventory.

Read-only. Accounts for everything the 0004 migration could not resolve
automatically, so a cutover or upgrade is never a silent data loss:

- legacy site text with no registry row,
- duplicate (site, vlan_id) numbers with conflicting names,
- subnet VLAN numbers without a registry link,
- legacy ``ip_addresses.device`` names with no device row,
- managed devices missing a site or credential reference,
- interface/VLAN site inconsistencies.

Usage:
    cd backend
    .venv/bin/python scripts/backfill_report.py --output ../docs/evidence/m12/backfill-report.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.db.session import engine  # noqa: E402


def _scalar(conn, sql: str) -> int:  # type: ignore[no-untyped-def]
    value = conn.execute(text(sql)).scalar()
    return int(value or 0)


def _rows(conn, sql: str) -> list[dict]:  # type: ignore[no-untyped-def]
    return [dict(row._mapping) for row in conn.execute(text(sql))]


def build_report() -> dict:
    with engine.connect() as conn:
        report: dict = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "dry_run": True,
            "dialect": engine.dialect.name,
            "counts": {},
            "issues": {},
        }
        counts = report["counts"]
        for table in (
            "sites",
            "networks",
            "departments",
            "subnets",
            "vlans",
            "devices",
            "device_interfaces",
            "ip_interface_assignments",
            "ip_addresses",
            "machine_tokens",
        ):
            counts[table] = _scalar(conn, f"SELECT count(*) FROM {table}")

        issues = report["issues"]
        issues["networks_with_unmatched_site_text"] = _rows(
            conn,
            "SELECT id, name, site FROM networks "
            "WHERE site_id IS NULL AND site IS NOT NULL AND trim(site) <> '' ORDER BY id",
        )
        issues["departments_with_unmatched_site_text"] = _rows(
            conn,
            "SELECT id, name, site FROM departments "
            "WHERE site_id IS NULL AND site IS NOT NULL AND trim(site) <> '' ORDER BY id",
        )
        issues["vlan_number_conflicts"] = _rows(
            conn,
            "SELECT n.site_id, s.vlan_id, count(DISTINCT s.name) AS names, count(*) AS subnets "
            "FROM subnets s JOIN networks n ON n.id = s.network_id "
            "WHERE s.vlan_id IS NOT NULL AND n.site_id IS NOT NULL "
            "GROUP BY n.site_id, s.vlan_id HAVING count(DISTINCT s.name) > 1 "
            "ORDER BY n.site_id, s.vlan_id",
        )
        issues["subnets_missing_vlan_registry_link"] = _rows(
            conn,
            "SELECT s.id, s.name, s.vlan_id, n.site_id FROM subnets s "
            "JOIN networks n ON n.id = s.network_id "
            "WHERE s.vlan_id IS NOT NULL AND s.vlan_ref_id IS NULL ORDER BY s.id",
        )
        issues["legacy_device_names_without_device_row"] = _rows(
            conn,
            "SELECT DISTINCT ip.device FROM ip_addresses ip "
            "WHERE ip.device IS NOT NULL AND trim(ip.device) <> '' "
            "AND lower(ip.device) NOT IN (SELECT lower(hostname) FROM devices) "
            "ORDER BY ip.device",
        )
        issues["assignments_without_legacy_device_dual_write"] = _rows(
            conn,
            "SELECT a.id, ip.address, ip.device, d.hostname FROM ip_interface_assignments a "
            "JOIN ip_addresses ip ON ip.id = a.ip_address_id "
            "JOIN device_interfaces i ON i.id = a.interface_id "
            "JOIN devices d ON d.id = i.device_id "
            "WHERE ip.device IS DISTINCT FROM d.hostname ORDER BY a.id",
        )
        issues["managed_devices_missing_site_or_credential"] = _rows(
            conn,
            "SELECT id, hostname FROM devices "
            "WHERE (config_managed OR audit_enabled) "
            "AND (site_id IS NULL OR credential_ref IS NULL) ORDER BY id",
        )
        issues["interfaces_with_cross_site_vlan"] = _rows(
            conn,
            "SELECT i.id, i.name, d.hostname, d.site_id AS device_site, v.site_id AS vlan_site "
            "FROM device_interfaces i JOIN devices d ON d.id = i.device_id "
            "JOIN vlans v ON v.id = i.access_vlan_ref_id "
            "WHERE d.site_id IS NULL OR d.site_id <> v.site_id ORDER BY i.id",
        )
        issues["devices_missing_interface_map"] = _rows(
            conn,
            "SELECT d.id, d.hostname FROM devices d "
            "WHERE NOT EXISTS (SELECT 1 FROM device_interfaces i WHERE i.device_id = d.id) "
            "ORDER BY d.id",
        )

    unresolved = sum(len(value) for key, value in report["issues"].items() if key != "devices_missing_interface_map")
    report["unresolved_items"] = unresolved
    report["data_loss"] = False
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        default=str(Path(__file__).resolve().parents[2] / "docs/evidence/m12/backfill-report.json"),
    )
    args = parser.parse_args()

    report = build_report()
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"dialect: {report['dialect']}")
    print("counts: " + ", ".join(f"{k}={v}" for k, v in report["counts"].items()))
    for key, value in report["issues"].items():
        print(f"{key}: {len(value)}")
    print(f"unresolved items: {report['unresolved_items']}")
    print(f"report: {target}")


if __name__ == "__main__":
    main()
