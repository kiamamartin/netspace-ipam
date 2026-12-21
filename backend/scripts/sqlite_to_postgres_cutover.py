"""SQLite -> PostgreSQL cutover with reconciliation and rollback check (M12-AC-011).

Sequence (docs/runbooks/m12-inventory-cutover.md §5):

1. back up the SQLite source (online backup API) and checksum it;
2. stage a copy of the backup and upgrade it to Alembic head (runs the 0004
   backfill on the copy; the source file is never modified);
3. upgrade the target to head and refuse to continue unless it is empty;
4. copy every table in foreign-key order, preserving primary keys, in one
   target transaction, then advance the PostgreSQL id sequences;
5. reconcile per-table row counts and id sets, and check every foreign key for
   orphans on the target;
6. verify the rollback artifact: the backup is intact, unmodified and still
   holds the pre-cutover row counts. Rollback is the backup *plus* the pre-M12
   release (schema 0003): current code expects the 0004 schema and cannot run
   on the backup.

The target URL is read from ``NETSPACE_CUTOVER_TARGET_URL`` so credentials stay
out of shell history and the report. Exit status is non-zero on any mismatch.

Usage:
    cd backend
    NETSPACE_CUTOVER_TARGET_URL=postgresql+psycopg://... \\
        .venv/bin/python scripts/sqlite_to_postgres_cutover.py \\
        --source netspace.db --workdir /path/to/cutover --report report.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, func, select, text  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402

from app import models  # noqa: E402

BATCH = 500


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _alembic(url: str) -> Config:
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def _revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _sqlite_counts(path: Path) -> dict[str, int]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {n: conn.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0] for n in sorted(names)}
    finally:
        conn.close()


def _counts_and_ids(engine: Engine) -> dict[str, dict]:
    out: dict[str, dict] = {}
    with engine.connect() as conn:
        for table in models.Base.metadata.sorted_tables:
            ids = [r[0] for r in conn.execute(select(table.c.id).order_by(table.c.id))]
            out[table.name] = {
                "rows": len(ids),
                "id_digest": hashlib.sha256(",".join(map(str, ids)).encode()).hexdigest(),
            }
    return out


def _fk_orphans(engine: Engine) -> list[dict]:
    orphans = []
    with engine.connect() as conn:
        for table in models.Base.metadata.sorted_tables:
            for fk in table.foreign_keys:
                child, parent = fk.parent, fk.column
                stmt = (
                    select(func.count())
                    .select_from(table.outerjoin(parent.table, child == parent))
                    .where(child.is_not(None), parent.is_(None))
                )
                missing = conn.execute(stmt).scalar_one()
                if missing:
                    orphans.append({"fk": f"{table.name}.{child.name} -> {parent.table.name}", "orphans": missing})
    return orphans


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, type=Path, help="legacy SQLite database file")
    ap.add_argument("--workdir", required=True, type=Path, help="directory for the backup and staged copy")
    ap.add_argument("--report", required=True, type=Path, help="JSON reconciliation report path")
    args = ap.parse_args()

    target_url = os.environ.get("NETSPACE_CUTOVER_TARGET_URL", "").strip()
    if not target_url:
        raise SystemExit("set NETSPACE_CUTOVER_TARGET_URL to the PostgreSQL target")
    target = create_engine(target_url)
    if target.dialect.name != "postgresql":
        raise SystemExit("target must be PostgreSQL (M12-AC-009)")
    source = args.source.resolve()
    if not source.is_file():
        raise SystemExit(f"source not found: {source}")

    report: dict = {"started_at": datetime.now(timezone.utc).isoformat(), "source": source.name}

    # 1. backup
    args.workdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = args.workdir / f"pre-cutover-{stamp}.db"
    src_conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst_conn = sqlite3.connect(backup)
    with dst_conn:
        src_conn.backup(dst_conn)
    src_conn.close()
    dst_conn.close()
    pre_counts = _sqlite_counts(backup)
    backup_sha = _sha256(backup)
    source_engine = create_engine(f"sqlite:///{backup}")
    report["backup"] = {
        "file": backup.name,
        "sha256": backup_sha,
        "revision": _revision(source_engine),
        "row_counts": pre_counts,
    }
    source_engine.dispose()

    # 2. stage and upgrade a copy of the backup
    staged = args.workdir / f"staged-{stamp}.db"
    shutil.copyfile(backup, staged)
    staged_url = f"sqlite:///{staged}"
    command.upgrade(_alembic(staged_url), "head")
    staged_engine = create_engine(staged_url)
    report["staged_revision"] = _revision(staged_engine)

    # 3. target at head and empty
    command.upgrade(_alembic(target_url), "head")
    report["target_revision"] = _revision(target)
    if report["target_revision"] != report["staged_revision"]:
        raise SystemExit("target and staged revisions differ")
    non_empty = {n: v["rows"] for n, v in _counts_and_ids(target).items() if v["rows"]}
    if non_empty:
        raise SystemExit(f"target is not empty, refusing to import: {non_empty}")

    # 4. copy in FK order, one transaction, ids preserved
    copied: dict[str, int] = {}
    with staged_engine.connect() as src, target.begin() as dst:
        for table in models.Base.metadata.sorted_tables:
            n = 0
            result = src.execution_options(stream_results=True).execute(select(table).order_by(table.c.id))
            while rows := result.fetchmany(BATCH):
                dst.execute(table.insert(), [dict(r._mapping) for r in rows])
                n += len(rows)
            copied[table.name] = n
            dst.execute(
                text(
                    "SELECT setval(pg_get_serial_sequence(:t, 'id'), "
                    f"COALESCE((SELECT max(id) FROM {table.name}), 0) + 1, false)"
                ),
                {"t": table.name},
            )
    report["copied"] = copied

    # 5. reconcile
    staged_state = _counts_and_ids(staged_engine)
    target_state = _counts_and_ids(target)
    mismatches = [
        {"table": n, "staged": staged_state[n], "target": target_state.get(n)}
        for n in staged_state
        if staged_state[n] != target_state.get(n)
    ]
    report["reconciliation"] = {
        "tables": {n: {"staged_rows": staged_state[n]["rows"], "target_rows": target_state[n]["rows"]} for n in staged_state},
        "row_and_id_mismatches": mismatches,
        "target_fk_orphans": _fk_orphans(target),
        "staged_fk_violations": len(sqlite3.connect(staged).execute("PRAGMA foreign_key_check").fetchall()),
    }
    staged_engine.dispose()

    # 6. rollback artifact
    rb_conn = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
    integrity = rb_conn.execute("PRAGMA integrity_check").fetchone()[0]
    rb_conn.close()
    report["rollback"] = {
        "procedure": (
            "redeploy the pre-M12 release (netspace-v1.0.0-rc1, schema 0003) with "
            "NETSPACE_DATABASE_URL pointing at the backup; the target can be discarded"
        ),
        "backup_unmodified": _sha256(backup) == backup_sha,
        "backup_integrity": integrity,
        "backup_row_counts_match_pre_cutover": _sqlite_counts(backup) == pre_counts,
    }

    ok = (
        not mismatches
        and not report["reconciliation"]["target_fk_orphans"]
        and report["reconciliation"]["staged_fk_violations"] == 0
        and report["rollback"]["backup_unmodified"]
        and integrity == "ok"
        and report["rollback"]["backup_row_counts_match_pre_cutover"]
    )
    report["result"] = "PASS" if ok else "FAIL"
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"cutover {report['result']}: {sum(copied.values())} rows across {len(copied)} tables -> {args.report}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
