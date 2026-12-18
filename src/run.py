"""Pipeline entry point:  python -m src.run [--bronze-dir DIR] [--warehouse FILE] [--no-analysis]

ingest (bronze gate) -> silver (quarantine, dedup, upsert) -> gold_staging + cea_month_check
-> dbt test (audit) -> annotate quality -> publish gold_state_daily_energy only if no error failures.
"""
from __future__ import annotations

import argparse
import uuid
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from src import config, gold, ingest, quality, silver
from src import parse_cea_psp, parse_grid_india_psp
from src.models import ParseError

PARSERS = {config.SOURCE_GRID_INDIA: parse_grid_india_psp.parse, config.SOURCE_CEA: parse_cea_psp.parse}


def _report_date_hint(bf: ingest.BronzeFile):
    if bf.source == config.SOURCE_GRID_INDIA:
        try:
            return parse_grid_india_psp.parse_filename(bf.path.name)[0]
        except ParseError:
            return None
    return None


def run(bronze_dir: Path | None = None, warehouse: Path | None = None, analysis: bool = True,
        verbose: bool = True) -> dict:
    bronze_dir = Path(bronze_dir or config.BRONZE_DIR)
    warehouse = Path(warehouse or config.WAREHOUSE_PATH)
    warehouse.parent.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    qlog = quality.QualityLog(run_id)
    summary = {"run_id": run_id, "files_new": 0, "files_skipped": 0, "files_errored": 0, "silver_written": 0,
               "silver_no_new_version": 0, "quarantined": 0, "gold_rows": 0}

    con = duckdb.connect(str(warehouse))
    try:
        for mod in (ingest, silver, quality):
            mod.ensure(con)

        # ---- BRONZE: hash, skip known files, parse, sanity gate ------------------------------
        files = ingest.discover(bronze_dir)
        for bf in files:
            if ingest.already_loaded(con, bf.sha256):
                ingest.record(con, run_id, bf, "skipped_duplicate_hash", _report_date_hint(bf))
                summary["files_skipped"] += 1
                continue
            try:
                parsed = PARSERS[bf.source](bf.path)
            except Exception as e:  # corrupt / unreadable / wrong layout: isolate and continue the batch
                msg = f"{type(e).__name__}: {e}"
                ingest.record(con, run_id, bf, "error", _report_date_hint(bf), msg[:500])
                qlog(boundary="bronze", check_name="file_readable_and_parseable", severity="error", status="fail",
                     date=_report_date_hint(bf), source_file=bf.path.name, detail=msg[:500])
                summary["files_errored"] += 1
                continue
            found = parsed.distinct_target_states()
            if len(found) != config.expected_states_per_file():
                msg = f"expected {config.expected_states_per_file()} target states, found {sorted(found)}"
                ingest.record(con, run_id, bf, "error", parsed.period_start, msg)
                qlog(boundary="bronze", check_name="expected_target_states", severity="error", status="fail",
                     date=parsed.period_start, source_file=bf.path.name, detail=msg)
                summary["files_errored"] += 1
                continue
            ingest.record(con, run_id, bf, "loaded", parsed.period_start)
            summary["files_new"] += 1

            # ---- SILVER ----------------------------------------------------------------------
            st = silver.load(con, parsed, bf.sha256, run_id, quality_log=qlog)
            summary["silver_written"] += st.written
            summary["silver_no_new_version"] += st.no_new_version
            summary["quarantined"] += st.quarantined

        if bronze_dir.resolve() == config.BRONZE_DIR.resolve():
            ingest.write_manifest_csv(bronze_dir, files, con)
        qlog.summarise("bronze", quality.BRONZE_CHECKS)
        qlog.summarise("silver", quality.SILVER_CHECKS)
        qlog.flush(con)

        # ---- GOLD: write to staging --------------------------------------------------------
        summary["gold_rows"] = gold.build_staging(con)
    finally:
        con.close()  # dbt needs the DuckDB file lock

    # ---- AUDIT: dbt test on silver + gold_staging -------------------------------------------
    audit = quality.audit(warehouse, run_id)
    summary.update(checks_error=audit.errors, checks_warn=audit.warnings, tests_run=audit.tests_run)

    # ---- ANNOTATE + PUBLISH ------------------------------------------------------------------
    con = duckdb.connect(str(warehouse))
    try:
        gold.annotate(con, audit.warn_rows)
        if audit.ok:
            gold.publish(con)
            summary["publish"] = "PUBLISHED"
        else:
            summary["publish"] = "BLOCKED" + (f" ({audit.detail})" if audit.detail else "")
        summary["silver_total"] = con.execute("SELECT count(*) FROM silver_state_energy").fetchone()[0]
        summary["quarantine_total"] = con.execute("SELECT count(*) FROM silver_quarantine").fetchone()[0]
    finally:
        con.close()

    if verbose:
        print_summary(summary)
    if analysis and summary["publish"] == "PUBLISHED":
        from src import analysis as analysis_mod
        analysis_mod.print_all(warehouse)
    return summary


def print_summary(s: dict) -> None:
    line = "=" * 72
    print(line)
    print(f"GridPower run {s['run_id']}")
    print(line)
    print(f"Bronze  files new: {s['files_new']}   skipped (known hash): {s['files_skipped']}   "
          f"errored: {s['files_errored']}")
    print(f"Silver  rows written: {s['silver_written']}   no new version (same content): "
          f"{s['silver_no_new_version']}   quarantined: {s['quarantined']}   "
          f"(table totals: silver={s.get('silver_total')}, quarantine={s.get('quarantine_total')})")
    print(f"Gold    staging rows: {s['gold_rows']} (expected {config.expected_gold_rows()})")
    print(f"Checks  dbt tests run: {s.get('tests_run', 0)}   failed error-severity: {s.get('checks_error', 0)}   "
          f"warnings: {s.get('checks_warn', 0)}")
    print(f"Publish {s['publish']}")
    print(line)


def main() -> None:
    ap = argparse.ArgumentParser(description="GridPower state-level power data pipeline")
    ap.add_argument("--bronze-dir", type=Path, default=None, help="folder holding grid_india_psp/ and cea_psp/")
    ap.add_argument("--warehouse", type=Path, default=None, help="DuckDB file (default data/warehouse.duckdb)")
    ap.add_argument("--no-analysis", action="store_true", help="skip the example analysis outputs")
    ap.add_argument("--quiet", action="store_true", help="print nothing (used by tests)")
    args = ap.parse_args()
    s = run(args.bronze_dir, args.warehouse, analysis=not args.no_analysis and not args.quiet,
            verbose=not args.quiet)
    raise SystemExit(0 if s["publish"] == "PUBLISHED" else 1)


if __name__ == "__main__":
    main()
