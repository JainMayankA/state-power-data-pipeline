"""Quality results + dbt test runner (the audit step of Write-Audit-Publish).

quality_results holds, per run:
  * one 'summary' row per check (check_name, severity, status, failures_count)
  * one 'failure' row per failing record (state_code, date, detail)
Bronze / silver checks run in Python and log here too; gold checks run as dbt tests.

Fail-closed: if dbt cannot run or its results cannot be read, the audit reports an
error-severity failure and gold is NOT published.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from src import config

DDL = """
CREATE TABLE IF NOT EXISTS quality_results (
    run_id         VARCHAR,
    checked_at     TIMESTAMP,
    boundary       VARCHAR,   -- bronze | silver | gold
    check_name     VARCHAR,
    severity       VARCHAR,   -- error | warn
    record_type    VARCHAR,   -- summary | failure
    status         VARCHAR,   -- pass | fail | warn | error
    failures_count INTEGER,
    state_code     VARCHAR,
    date           DATE,
    source_file    VARCHAR,
    detail         VARCHAR
)
"""


def ensure(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(DDL)


class QualityLog:
    """Collects Python-side (bronze/silver) results for one run and flushes them to DuckDB."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.rows: list[list] = []

    def __call__(self, *, boundary, check_name, severity, status, record_type="failure", failures_count=None,
                 state_code=None, date=None, source_file=None, detail=None):
        self.rows.append([self.run_id, _now(), boundary, check_name, severity, record_type, status,
                          failures_count, state_code, date, source_file, detail])

    def summarise(self, boundary: str, checks: dict[str, str]) -> None:
        """Add one summary row per known check of a boundary (pass when it had no failures)."""
        for check, severity in checks.items():
            n = sum(1 for r in self.rows if r[2] == boundary and r[3] == check and r[5] == "failure")
            self(boundary=boundary, check_name=check, severity=severity, record_type="summary",
                 status="pass" if n == 0 else ("fail" if severity == "error" else "warn"), failures_count=n)

    def flush(self, con) -> None:
        if self.rows:
            con.executemany("INSERT INTO quality_results VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", self.rows)
        self.rows.clear()


BRONZE_CHECKS = {"file_readable_and_parseable": "error", "expected_target_states": "error"}
SILVER_CHECKS = {"duplicate_state_in_file": "error", "null_value": "error", "negative_value": "error",
                 "balance_mismatch": "error"}


@dataclass
class AuditResult:
    ok: bool
    errors: int = 0
    warnings: int = 0
    tests_run: int = 0
    detail: str = ""
    warn_rows: list[dict] = field(default_factory=list)  # failures of warn-severity gold checks


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _boundary(node: dict) -> str:
    srcs = [s[-1] for s in node.get("sources", [])]
    return "silver" if srcs and all(s.startswith("silver") for s in srcs) else "gold"


def run_dbt(warehouse: Path) -> tuple[dict | None, str]:
    """Run `dbt test`. The caller must have closed its DuckDB connection (file lock)."""
    target = config.DBT_DIR / "target"
    results_file = target / "run_results.json"
    results_file.unlink(missing_ok=True)
    env = {**os.environ, "GRIDPOWER_DUCKDB_PATH": str(Path(warehouse).resolve()),
           "DBT_SEND_ANONYMOUS_USAGE_STATS": "False"}
    cmd = [config.DBT_EXECUTABLE, "test", "--store-failures", "--vars", config.dbt_vars(),
           "--project-dir", str(config.DBT_DIR), "--profiles-dir", str(config.DBT_DIR),
           "--target-path", str(target), "--log-path", str(config.DBT_DIR / "logs"), "--quiet"]
    try:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
    except (FileNotFoundError, PermissionError, subprocess.TimeoutExpired) as e:
        return None, f"dbt could not run: {type(e).__name__}: {e}"
    if not results_file.exists():
        return None, f"dbt produced no run_results.json (exit {proc.returncode}): {(proc.stdout + proc.stderr)[-800:]}"
    manifest = json.loads((target / "manifest.json").read_text())
    return {"results": json.loads(results_file.read_text())["results"], "nodes": manifest["nodes"]}, ""


def audit(warehouse: Path, run_id: str) -> AuditResult:
    """Run dbt tests on silver + gold_staging and write results to quality_results."""
    out, err = run_dbt(warehouse)
    con = duckdb.connect(str(warehouse))
    try:
        ensure(con)
        if out is None:
            con.execute("INSERT INTO quality_results VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        [run_id, _now(), "gold", "dbt_test_execution", "error", "summary", "error", 1,
                         None, None, None, err])
            return AuditResult(ok=False, errors=1, detail=err)

        res = AuditResult(ok=True)
        rows = []
        for r in out["results"]:
            node = out["nodes"].get(r["unique_id"], {})
            name = node.get("name", r["unique_id"])
            severity = str(node.get("config", {}).get("severity", "error")).lower()
            status = r["status"]  # pass | warn | fail | error
            failures = int(r.get("failures") or 0)
            boundary = _boundary(node)
            res.tests_run += 1
            if status in ("fail", "error"):
                res.errors += 1
            elif status == "warn":
                res.warnings += 1
            detail = None if status == "pass" else (r.get("message") or "")[:500]
            rows.append([run_id, _now(), boundary, name, severity, "summary", status, failures,
                         None, None, None, detail])
            relation = node.get("relation_name")
            if status in ("fail", "warn") and relation:
                try:
                    cur = con.execute(f"SELECT * FROM {relation} LIMIT 200")
                    cols = [d[0] for d in cur.description]
                    for rec in cur.fetchall():
                        d = dict(zip(cols, rec))
                        rows.append([run_id, _now(), boundary, name, severity, "failure", status, None,
                                     d.get("state_code"), d.get("date"), d.get("source_file"),
                                     str(d.get("detail") or {k: str(v) for k, v in d.items()})[:500]])
                        if status == "warn" and boundary == "gold":
                            res.warn_rows.append({"check_name": name, **d})
                except duckdb.Error as e:
                    rows.append([run_id, _now(), boundary, name, severity, "failure", status, None,
                                 None, None, None, f"could not read stored failures: {e}"])
        if rows:
            con.executemany("INSERT INTO quality_results VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        res.ok = res.errors == 0 and res.tests_run > 0
        if res.tests_run == 0:
            res.detail = "no dbt tests ran"
        return res
    finally:
        con.close()
