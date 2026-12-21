"""automation inventory and identity foundation (M12)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-12

Additive only. Adds the site registry, site-scoped VLAN registry, device and
interface inventory, IP-to-interface assignments, and hashed machine tokens.
Legacy ``networks.site`` / ``departments.site`` text, ``subnets.vlan_id`` and
``ip_addresses.device`` stay intact; this migration backfills the new registry
columns from them (and is safe to re-run against partially migrated data).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _site_code(name: str, used: set[str]) -> str:
    """Deterministic, stable site code derived from the legacy site text."""
    base = re.sub(r"[^A-Z0-9]+", "-", name.strip().upper()).strip("-")[:20] or "SITE"
    code = base
    suffix = 2
    while code in used:
        code = f"{base[: 20 - len(str(suffix)) - 1]}-{suffix}"
        suffix += 1
    used.add(code)
    return code


def _backfill_sites(conn) -> None:
    texts: list[str] = []
    for table in ("networks", "departments"):
        rows = conn.execute(
            sa.text(f"SELECT DISTINCT site FROM {table} WHERE site IS NOT NULL AND trim(site) <> ''")
        ).scalars()
        for text in rows:
            value = text.strip()[:200]
            if value and value not in texts:
                texts.append(value)
    if not texts:
        return

    sites = sa.Table("sites", sa.MetaData(), autoload_with=conn)
    existing = {row.name: row.id for row in conn.execute(sa.select(sites.c.id, sites.c.name))}
    used_codes = {row.code for row in conn.execute(sa.select(sites.c.code))}

    resolved: dict[str, int] = dict(existing)
    for name in texts:
        if name in resolved:
            continue
        now = _utcnow()
        result = conn.execute(
            sites.insert().values(
                code=_site_code(name, used_codes),
                name=name,
                description=f"Imported from legacy site text '{name}'",
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
        resolved[name] = result.inserted_primary_key[0]

    for table in ("networks", "departments"):
        for name, site_id in resolved.items():
            conn.execute(
                sa.text(
                    f"UPDATE {table} SET site_id = :site_id "
                    f"WHERE site_id IS NULL AND site IS NOT NULL AND trim(site) = :name"
                ),
                {"site_id": site_id, "name": name},
            )


def _backfill_vlans(conn) -> None:
    rows = list(
        conn.execute(
            sa.text(
                "SELECT s.id AS subnet_id, s.name AS subnet_name, s.vlan_id, n.site_id "
                "FROM subnets s JOIN networks n ON n.id = s.network_id "
                "WHERE s.vlan_id IS NOT NULL AND n.site_id IS NOT NULL "
                "ORDER BY s.id"
            )
        ).mappings()
    )
    if not rows:
        return

    vlans = sa.Table("vlans", sa.MetaData(), autoload_with=conn)
    known: dict[tuple[int, int], int] = {
        (row.site_id, row.vlan_id): row.id
        for row in conn.execute(sa.select(vlans.c.id, vlans.c.site_id, vlans.c.vlan_id))
    }
    for row in rows:
        key = (row["site_id"], row["vlan_id"])
        vlan_pk = known.get(key)
        if vlan_pk is None:
            now = _utcnow()
            result = conn.execute(
                vlans.insert().values(
                    site_id=row["site_id"],
                    vlan_id=row["vlan_id"],
                    name=(row["subnet_name"] or f"VLAN {row['vlan_id']}")[:200],
                    description="Imported from legacy subnet VLAN assignment",
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
            )
            vlan_pk = result.inserted_primary_key[0]
            known[key] = vlan_pk
        conn.execute(
            sa.text("UPDATE subnets SET vlan_ref_id = :vlan WHERE id = :subnet"),
            {"vlan": vlan_pk, "subnet": row["subnet_id"]},
        )


def upgrade() -> None:
    op.create_table(
        "sites",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("address", sa.String(length=300), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'planned', 'decommissioned')", name="ck_site_status"
        ),
        sa.CheckConstraint("length(code) >= 2 AND length(code) <= 32", name="ck_site_code_length"),
        sa.UniqueConstraint("code"),
        sa.UniqueConstraint("name"),
    )
    op.create_index("ix_sites_code", "sites", ["code"])
    op.create_index("ix_sites_name", "sites", ["name"])
    op.create_index("ix_sites_status", "sites", ["status"])
    op.create_index("ix_sites_created_at", "sites", ["created_at"])

    op.create_table(
        "vlans",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "site_id", sa.Integer(), sa.ForeignKey("sites.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("vlan_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("vlan_id >= 1 AND vlan_id <= 4094", name="ck_vlan_number"),
        sa.CheckConstraint(
            "status IN ('active', 'reserved', 'deprecated')", name="ck_vlan_status"
        ),
        sa.UniqueConstraint("site_id", "vlan_id", name="uq_vlan_site_number"),
    )
    op.create_index("ix_vlans_site_id", "vlans", ["site_id"])
    op.create_index("ix_vlans_vlan_id", "vlans", ["vlan_id"])
    op.create_index("ix_vlans_name", "vlans", ["name"])
    op.create_index("ix_vlans_status", "vlans", ["status"])
    op.create_index("ix_vlans_created_at", "vlans", ["created_at"])

    op.create_table(
        "devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hostname", sa.String(length=255), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column(
            "site_id", sa.Integer(), sa.ForeignKey("sites.id", ondelete="RESTRICT"), nullable=True
        ),
        sa.Column("platform", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=True),
        sa.Column("serial_number", sa.String(length=120), nullable=True),
        sa.Column("management_ip", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("config_managed", sa.Boolean(), nullable=False),
        sa.Column("audit_enabled", sa.Boolean(), nullable=False),
        sa.Column("credential_ref", sa.String(length=255), nullable=True),
        sa.Column("template_release", sa.String(length=64), nullable=True),
        sa.Column("template_path", sa.String(length=255), nullable=True),
        sa.Column("compliance_status", sa.String(length=32), nullable=False),
        sa.Column("last_audited_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'planned', 'retired')", name="ck_device_status"
        ),
        sa.CheckConstraint(
            "compliance_status IN ('disabled', 'unknown', 'compliant', 'drift', 'error')",
            name="ck_device_compliance",
        ),
        sa.CheckConstraint(
            "(config_managed = false AND audit_enabled = false) "
            "OR (site_id IS NOT NULL AND credential_ref IS NOT NULL)",
            name="ck_device_managed_scope",
        ),
        sa.UniqueConstraint("hostname"),
        sa.UniqueConstraint("management_ip"),
    )
    op.create_index("ix_devices_hostname", "devices", ["hostname"])
    op.create_index("ix_devices_site_id", "devices", ["site_id"])
    op.create_index("ix_devices_platform", "devices", ["platform"])
    op.create_index("ix_devices_status", "devices", ["status"])
    op.create_index("ix_devices_compliance_status", "devices", ["compliance_status"])
    op.create_index("ix_devices_created_at", "devices", ["created_at"])
    op.create_index("ix_devices_site_platform", "devices", ["site_id", "platform"])

    op.create_table(
        "device_interfaces",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "device_id", sa.Integer(), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column(
            "access_vlan_ref_id",
            sa.Integer(),
            sa.ForeignKey("vlans.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("mode IN ('access', 'trunk', 'routed')", name="ck_interface_mode"),
        sa.CheckConstraint("status IN ('up', 'down', 'admin_down')", name="ck_interface_status"),
        sa.UniqueConstraint("device_id", "name", name="uq_interface_device_name"),
    )
    op.create_index("ix_device_interfaces_device_id", "device_interfaces", ["device_id"])
    op.create_index("ix_device_interfaces_access_vlan_ref_id", "device_interfaces", ["access_vlan_ref_id"])
    op.create_index("ix_device_interfaces_created_at", "device_interfaces", ["created_at"])

    op.create_table(
        "machine_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("token_prefix", sa.String(length=16), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("scopes", sa.String(length=300), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('auditor', 'provisioner', 'worker')", name="ck_machine_token_kind"
        ),
        sa.UniqueConstraint("name"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_machine_tokens_name", "machine_tokens", ["name"])
    op.create_index("ix_machine_tokens_kind", "machine_tokens", ["kind"])
    op.create_index("ix_machine_tokens_token_prefix", "machine_tokens", ["token_prefix"])
    op.create_index("ix_machine_tokens_expires_at", "machine_tokens", ["expires_at"])

    op.create_table(
        "ip_interface_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "ip_address_id",
            sa.Integer(),
            sa.ForeignKey("ip_addresses.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "interface_id",
            sa.Integer(),
            sa.ForeignKey("device_interfaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("ip_address_id", name="uq_assignment_ip"),
    )
    op.create_index("ix_ip_interface_assignments_ip_address_id", "ip_interface_assignments", ["ip_address_id"])
    op.create_index("ix_ip_interface_assignments_interface_id", "ip_interface_assignments", ["interface_id"])
    op.create_index("ix_ip_interface_assignments_created_at", "ip_interface_assignments", ["created_at"])

    with op.batch_alter_table("networks") as batch:
        batch.add_column(sa.Column("site_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_networks_site_id", "sites", ["site_id"], ["id"], ondelete="RESTRICT"
        )
        batch.create_index("ix_networks_site_id", ["site_id"])

    with op.batch_alter_table("departments") as batch:
        batch.add_column(sa.Column("site_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_departments_site_id", "sites", ["site_id"], ["id"], ondelete="RESTRICT"
        )
        batch.create_index("ix_departments_site_id", ["site_id"])

    with op.batch_alter_table("subnets") as batch:
        batch.add_column(sa.Column("vlan_ref_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_subnets_vlan_ref_id", "vlans", ["vlan_ref_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_index("ix_subnets_vlan_ref_id", ["vlan_ref_id"])

    conn = op.get_bind()
    _backfill_sites(conn)
    _backfill_vlans(conn)


def downgrade() -> None:
    with op.batch_alter_table("subnets") as batch:
        batch.drop_index("ix_subnets_vlan_ref_id")
        batch.drop_constraint("fk_subnets_vlan_ref_id", type_="foreignkey")
        batch.drop_column("vlan_ref_id")

    with op.batch_alter_table("departments") as batch:
        batch.drop_index("ix_departments_site_id")
        batch.drop_constraint("fk_departments_site_id", type_="foreignkey")
        batch.drop_column("site_id")

    with op.batch_alter_table("networks") as batch:
        batch.drop_index("ix_networks_site_id")
        batch.drop_constraint("fk_networks_site_id", type_="foreignkey")
        batch.drop_column("site_id")

    op.drop_index("ix_ip_interface_assignments_created_at", table_name="ip_interface_assignments")
    op.drop_index("ix_ip_interface_assignments_interface_id", table_name="ip_interface_assignments")
    op.drop_index("ix_ip_interface_assignments_ip_address_id", table_name="ip_interface_assignments")
    op.drop_table("ip_interface_assignments")

    op.drop_index("ix_machine_tokens_expires_at", table_name="machine_tokens")
    op.drop_index("ix_machine_tokens_token_prefix", table_name="machine_tokens")
    op.drop_index("ix_machine_tokens_kind", table_name="machine_tokens")
    op.drop_index("ix_machine_tokens_name", table_name="machine_tokens")
    op.drop_table("machine_tokens")

    op.drop_index("ix_device_interfaces_created_at", table_name="device_interfaces")
    op.drop_index("ix_device_interfaces_access_vlan_ref_id", table_name="device_interfaces")
    op.drop_index("ix_device_interfaces_device_id", table_name="device_interfaces")
    op.drop_table("device_interfaces")

    op.drop_index("ix_devices_site_platform", table_name="devices")
    op.drop_index("ix_devices_created_at", table_name="devices")
    op.drop_index("ix_devices_compliance_status", table_name="devices")
    op.drop_index("ix_devices_status", table_name="devices")
    op.drop_index("ix_devices_platform", table_name="devices")
    op.drop_index("ix_devices_site_id", table_name="devices")
    op.drop_index("ix_devices_hostname", table_name="devices")
    op.drop_table("devices")

    op.drop_index("ix_vlans_created_at", table_name="vlans")
    op.drop_index("ix_vlans_status", table_name="vlans")
    op.drop_index("ix_vlans_name", table_name="vlans")
    op.drop_index("ix_vlans_vlan_id", table_name="vlans")
    op.drop_index("ix_vlans_site_id", table_name="vlans")
    op.drop_table("vlans")

    op.drop_index("ix_sites_created_at", table_name="sites")
    op.drop_index("ix_sites_status", table_name="sites")
    op.drop_index("ix_sites_name", table_name="sites")
    op.drop_index("ix_sites_code", table_name="sites")
    op.drop_table("sites")
