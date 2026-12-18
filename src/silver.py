"""Silver boundary: standardise, row-level checks, quarantine, content dedup, upsert.

Version key: (source, state_code, period_start, report_version).
  * Grid-India: report_version = published_at (ISO date), so versions order by the
    publisher's date, never by arrival order.
  * CEA: report_version = 'revised' / 'provisional' (from the PDF title).
"""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

import duckdb

from src import config
from src.models import EnergyRecord, ParsedFile

DDL = [
    """
    CREATE TABLE IF NOT EXISTS silver_state_energy (
        source              VARCHAR NOT NULL,
        state_code          VARCHAR NOT NULL,
        state_label         VARCHAR,
        period_type         VARCHAR NOT NULL,   -- day | month
        period_start        DATE NOT NULL,
        report_version      VARCHAR NOT NULL,
        published_at        DATE,
        energy_required_mu  DOUBLE,
        energy_supplied_mu  DOUBLE,
        energy_shortfall_mu DOUBLE,
        required_is_derived BOOLEAN,
        is_simulated        BOOLEAN,
        content_hash        VARCHAR,
        source_file         VARCHAR,
        source_file_id      VARCHAR,
        ingested_at         TIMESTAMP,
        PRIMARY KEY (source, state_code, period_start, report_version)
    )""",
    """
    CREATE TABLE IF NOT EXISTS silver_quarantine (
        run_id              VARCHAR,
        check_name          VARCHAR,   -- negative_value | duplicate_state_in_file | balance_mismatch | null_value
        reason              VARCHAR,
        source              VARCHAR,
        source_file         VARCHAR,
        source_file_id      VARCHAR,
        state_code          VARCHAR,
        period_start        DATE,
        report_version      VARCHAR,
        energy_required_mu  DOUBLE,
        energy_supplied_mu  DOUBLE,
        energy_shortfall_mu DOUBLE,
        quarantined_at      TIMESTAMP
    )""",
]


@dataclass
class SilverStats:
    written: int = 0
    no_new_version: int = 0
    quarantined: int = 0
    quarantine_checks: Counter = field(default_factory=Counter)


def ensure(con: duckdb.DuckDBPyConnection) -> None:
    for ddl in DDL:
        con.execute(ddl)


def content_hash(r: EnergyRecord) -> str:
    """Hash of the numbers only: a re-issued file with identical numbers is not a new version."""
    vals = [r.source, r.state_code, r.period_type, r.period_start.isoformat()] + [
        "" if v is None else f"{v:.6f}" for v in (r.energy_required_mu, r.energy_supplied_mu, r.energy_shortfall_mu)
    ]
    return hashlib.sha256("|".join(vals).encode()).hexdigest()


def row_checks(records: list[EnergyRecord]) -> list[tuple[EnergyRecord, str, str]]:
    """Return (record, check_name, reason) for every record that must not reach silver."""
    bad = []
    counts = Counter(r.state_code for r in records)
    tol = config.QUALITY_THRESHOLDS["balance_tolerance_mu"]
    for r in records:
        values = {
            "required": r.energy_required_mu,
            "supplied": r.energy_supplied_mu,
            "shortfall": r.energy_shortfall_mu,
        }
        if counts[r.state_code] > 1:
            bad.append((r, "duplicate_state_in_file", f"{r.state_code} appears {counts[r.state_code]}x in one file"))
        elif r.energy_supplied_mu is None:
            bad.append((r, "null_value", "energy supplied (met) is blank"))
        elif any(v is not None and v < 0 for v in values.values()):
            neg = ", ".join(f"{k}={v}" for k, v in values.items() if v is not None and v < 0)
            bad.append((r, "negative_value", f"negative energy: {neg}"))
        elif (
            r.source == config.SOURCE_CEA
            and None not in values.values()
            and abs(r.energy_required_mu - r.energy_supplied_mu - r.energy_shortfall_mu) > tol
        ):
            gap = r.energy_required_mu - r.energy_supplied_mu - r.energy_shortfall_mu
            bad.append((r, "balance_mismatch", f"required - supplied - not_supplied = {gap:+.2f} MU (tol {tol})"))
    return bad


def _latest_hash(con, r: EnergyRecord) -> str | None:
    row = con.execute(
        """SELECT content_hash FROM silver_state_energy
           WHERE source = ? AND state_code = ? AND period_start = ?
           ORDER BY published_at DESC NULLS LAST, report_version DESC LIMIT 1""",
        [r.source, r.state_code, r.period_start],
    ).fetchone()
    return row[0] if row else None


def _same_key_hash(con, r: EnergyRecord) -> str | None:
    row = con.execute(
        """SELECT content_hash FROM silver_state_energy
           WHERE source = ? AND state_code = ? AND period_start = ? AND report_version = ?""",
        [r.source, r.state_code, r.period_start, r.report_version],
    ).fetchone()
    return row[0] if row else None


def load(con: duckdb.DuckDBPyConnection, parsed: ParsedFile, source_file_id: str, run_id: str,
         quality_log=None) -> SilverStats:
    stats = SilverStats()
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    bad = row_checks(parsed.records)
    bad_ids = {id(r) for r, _, _ in bad}
    for r, check, reason in bad:
        con.execute(
            "INSERT INTO silver_quarantine VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [run_id, check, reason, r.source, r.source_file, source_file_id, r.state_code, r.period_start,
             r.report_version, r.energy_required_mu, r.energy_supplied_mu, r.energy_shortfall_mu, now],
        )
        stats.quarantined += 1
        stats.quarantine_checks[check] += 1
        if quality_log:
            quality_log(boundary="silver", check_name=check, severity="error", status="fail",
                        state_code=r.state_code, date=r.period_start, source_file=r.source_file,
                        detail=f"quarantined: {reason}")

    for r in parsed.records:
        if id(r) in bad_ids:
            continue
        h = content_hash(r)
        # Content dedup: identical numbers to the current latest version (or to the same key) -> no new version.
        if h in (_latest_hash(con, r), _same_key_hash(con, r)):
            stats.no_new_version += 1
            continue
        con.execute(
            """INSERT INTO silver_state_energy VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT (source, state_code, period_start, report_version) DO UPDATE SET
                 state_label = excluded.state_label, published_at = excluded.published_at,
                 energy_required_mu = excluded.energy_required_mu, energy_supplied_mu = excluded.energy_supplied_mu,
                 energy_shortfall_mu = excluded.energy_shortfall_mu, required_is_derived = excluded.required_is_derived,
                 is_simulated = excluded.is_simulated, content_hash = excluded.content_hash,
                 source_file = excluded.source_file, source_file_id = excluded.source_file_id,
                 ingested_at = excluded.ingested_at""",
            [r.source, r.state_code, r.state_label, r.period_type, r.period_start, r.report_version, r.published_at,
             r.energy_required_mu, r.energy_supplied_mu, r.energy_shortfall_mu, r.required_is_derived,
             r.is_simulated, h, r.source_file, source_file_id, now],
        )
        stats.written += 1
    return stats
