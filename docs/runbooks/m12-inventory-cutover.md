# M12 — Automation inventory migration and cutover runbook

Applies to the additive migration `0004_automation_inventory` (sites, VLAN
registry, devices/interfaces, IP-to-interface assignments, machine tokens) and
to the legacy-field backfill it performs.

## 1. Pre-flight

1. Take a database backup. For the Docker/SQLite stack use
   `./scripts/backup-restore-drill.sh`; for PostgreSQL use your provider's
   snapshot/`pg_dump` path. Do not migrate without a restorable artifact.
2. Record row counts *before* the upgrade:

   ```sh
   cd backend
   .venv/bin/python scripts/backfill_report.py --output /tmp/backfill-pre.json
   ```

3. Confirm the current revision:

   ```sh
   .venv/bin/python -m alembic current
   ```

## 2. Upgrade

```sh
cd backend
.venv/bin/python -m alembic upgrade head
```

The migration is additive and reversible. It:

- creates `sites`, `vlans`, `devices`, `device_interfaces`,
  `ip_interface_assignments`, `machine_tokens`;
- adds nullable `networks.site_id`, `departments.site_id`,
  `subnets.vlan_ref_id`;
- backfills sites from distinct `networks.site` / `departments.site` text
  (legacy text is preserved), and VLANs from `(site, subnets.vlan_id)`
  assignments;
- leaves `subnets.vlan_id` and `ip_addresses.device` untouched and writable.

Site codes are derived deterministically from the legacy text
(`"London HQ"` → `LONDON-HQ`, collisions suffixed `-2`, `-3`, …).

## 3. Post-upgrade verification

```sh
cd backend
.venv/bin/python scripts/backfill_report.py --output ../docs/evidence/m12/backfill-report.json
```

Review these sections; each must be empty or explicitly accepted:

| Report section | Meaning |
| --- | --- |
| `networks_with_unmatched_site_text` | Legacy site text with no registry row |
| `departments_with_unmatched_site_text` | Same, for departments |
| `vlan_number_conflicts` | Same `(site, vlan)` number used by differently named subnets |
| `subnets_missing_vlan_registry_link` | VLAN number set but no registry row linked |
| `legacy_device_names_without_device_row` | Inventory text with no device row (expected until devices are imported) |
| `assignments_without_legacy_device_dual_write` | Assignment exists but `ip_addresses.device` disagrees |
| `managed_devices_missing_site_or_credential` | Violates the inventory-first rule; must be empty |
| `interfaces_with_cross_site_vlan` | Interface VLAN from another site; must be empty |

Constraint checks on PostgreSQL (the registry's deliberate guards):

```sql
-- VLAN numbers are unique per site, not globally
SELECT site_id, vlan_id, count(*) FROM vlans GROUP BY 1,2 HAVING count(*) > 1;
-- managed devices always carry a site and a credential reference
SELECT id, hostname FROM devices
WHERE (config_managed OR audit_enabled) AND (site_id IS NULL OR credential_ref IS NULL);
-- one interface per IP address
SELECT ip_address_id, count(*) FROM ip_interface_assignments GROUP BY 1 HAVING count(*) > 1;
```

## 4. Rollback

```sh
cd backend
.venv/bin/python -m alembic downgrade 0003
```

Downgrade drops the six new tables and the three new columns and restores the
v1 shape. Legacy columns (`networks.site`, `departments.site`,
`subnets.vlan_id`, `ip_addresses.device`) are never modified by the downgrade.
If a restore is required instead, restore the pre-flight backup.

## 5. Cutover from the legacy SQLite file

`scripts/sqlite_to_postgres_cutover.py` performs the whole sequence: backup
(SQLite online backup + SHA-256) → upgrade a staged copy to head (the source
file is never modified) → upgrade the empty PostgreSQL target to head → copy
all tables in foreign-key order with IDs preserved, in one transaction →
advance the id sequences → reconcile row counts, id sets and foreign keys →
verify the backup is unmodified and intact. It refuses a non-empty target.

```sh
cd backend
NETSPACE_CUTOVER_TARGET_URL='postgresql+psycopg://…' \
  .venv/bin/python scripts/sqlite_to_postgres_cutover.py \
  --source netspace.db --workdir <backup-dir> --report cutover-report.json
```

The target URL comes from the environment so credentials stay out of shell
history and the report. Exit status is non-zero unless `result` is `PASS`.

**Rollback** is the backup *and* the pre-M12 release together: redeploy
`netspace-v1.0.0-rc1` (schema `0003`) with `NETSPACE_DATABASE_URL` pointing at
the backup file, then discard the target. Current code cannot run on the backup
(it expects the `0004`+ schema). Drill evidence:
`docs/evidence/m12/cutover-report.json` (359 rows, 13 tables, no mismatches or
orphans) and a recorded boot of `v1.0.0-rc1` on the backup (health 200, 12
networks / 42 subnets, matching pre-cutover counts).

Automation against imported data must not be enabled until this drill passes
on the real target (M12-AC-011).

**Production status (checked 2026-12-22):** the Neon production branch is the
live database and has no SQLite source to import. It was not filled from
`backend/netspace.db`: the network CIDRs match but the IDs differ, and it holds
later activity. Do not run this script against it; it refuses a non-empty
target. This section applies only if a SQLite deployment holding data of
record is migrated in future.
