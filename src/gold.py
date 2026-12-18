"""Gold boundary: build gold_staging + cea_month_check, annotate quality, publish (WAP).

gold_staging   = spine(TARGET_STATES x DATE_WINDOW) LEFT JOIN latest Grid-India silver
                 version per (state, date), latest = max(published_at). Missing dates stay
                 as explicit rows (is_missing = true, quality_status = 'missing').
cea_month_check = per state and month: Grid-India sum over the days we have vs
                 CEA monthly figure x days_with_data / days_in_month (calendar). CEA is
                 never split into daily rows.
publish()      = CREATE OR REPLACE TABLE gold_state_daily_energy AS SELECT * FROM gold_staging,
                 called only when the audit has zero error-severity failures.
"""
from __future__ import annotations

from collections import defaultdict

import duckdb
import pandas as pd

from src import config

GOLD_COLUMNS = [
    "state_code", "state_name", "date", "energy_required_mu", "energy_supplied_mu", "energy_shortfall_mu",
    "shortfall_pct", "source", "report_version", "source_file_id", "source_file", "quality_status",
    "quality_notes", "cea_month_check", "required_is_derived", "published_at", "n_versions", "is_missing",
    "is_simulated", "updated_at",
]


def _spine(con) -> None:
    rows = [
        {"state_code": code, "state_name": name, "date": d, "month_start": d.replace(day=1),
         "days_in_month": config.days_in_month(d)}
        for code, name in config.TARGET_STATES.items()
        for d in config.window_dates()
    ]
    spine_df = pd.DataFrame(rows)  # noqa: F841  (referenced by name in SQL)
    con.execute("CREATE OR REPLACE TABLE gold_spine AS SELECT state_code, state_name, CAST(date AS DATE) AS date, "
                "CAST(month_start AS DATE) AS month_start, CAST(days_in_month AS INTEGER) AS days_in_month FROM spine_df")


def build_staging(con: duckdb.DuckDBPyConnection) -> int:
    _spine(con)
    con.execute(f"""
        CREATE OR REPLACE TABLE gold_staging AS
        WITH versions AS (
            SELECT *,
                   row_number() OVER (PARTITION BY state_code, period_start ORDER BY published_at DESC) AS rn,
                   count(*)     OVER (PARTITION BY state_code, period_start) AS n_versions
            FROM silver_state_energy
            WHERE source = '{config.SOURCE_GRID_INDIA}' AND period_type = 'day'
        )
        SELECT
            s.state_code, s.state_name, s.date,
            v.energy_required_mu, v.energy_supplied_mu, v.energy_shortfall_mu,
            CASE WHEN v.energy_required_mu > 0
                 THEN round(100.0 * v.energy_shortfall_mu / v.energy_required_mu, 3) END AS shortfall_pct,
            v.source, v.report_version, v.source_file_id, v.source_file,
            CASE WHEN v.state_code IS NULL THEN 'missing' ELSE 'ok' END AS quality_status,
            CAST(NULL AS VARCHAR) AS quality_notes,
            CAST(NULL AS VARCHAR) AS cea_month_check,
            coalesce(v.required_is_derived, false) AS required_is_derived,
            v.published_at,
            coalesce(v.n_versions, 0) AS n_versions,
            v.state_code IS NULL AS is_missing,
            coalesce(v.is_simulated, false) AS is_simulated,
            v.ingested_at AS updated_at          -- when this row's current value entered the warehouse
        FROM gold_spine s
        LEFT JOIN versions v ON v.state_code = s.state_code AND v.period_start = s.date AND v.rn = 1
        ORDER BY s.state_code, s.date
    """)
    build_cea_month_check(con)
    return con.execute("SELECT count(*) FROM gold_staging").fetchone()[0]


def build_cea_month_check(con: duckdb.DuckDBPyConnection) -> None:
    thr = config.QUALITY_THRESHOLDS["cea_month_dev_pct"]
    con.execute(f"""
        CREATE OR REPLACE TABLE cea_month_check AS
        WITH grid AS (
            SELECT s.state_code, s.month_start, any_value(s.days_in_month) AS days_in_month,
                   count(*) AS days_in_window,
                   count(g.energy_supplied_mu) AS days_with_data,
                   sum(g.energy_supplied_mu) AS grid_sum_supplied_mu,
                   sum(g.energy_required_mu) AS grid_sum_required_mu
            FROM gold_spine s
            LEFT JOIN gold_staging g ON g.state_code = s.state_code AND g.date = s.date
            GROUP BY 1, 2
        ),
        cea AS (
            SELECT *, row_number() OVER (
                PARTITION BY state_code, period_start
                ORDER BY CASE report_version WHEN 'revised' THEN 0 ELSE 1 END) AS rn
            FROM silver_state_energy
            WHERE source = '{config.SOURCE_CEA}' AND period_type = 'month'
        )
        SELECT
            g.state_code, g.month_start, g.days_in_window, g.days_with_data, g.days_in_month,
            round(g.grid_sum_supplied_mu, 3) AS grid_sum_supplied_mu,
            round(g.grid_sum_required_mu, 3) AS grid_sum_required_mu,
            c.report_version AS cea_report_version,
            c.energy_supplied_mu AS cea_supplied_mu,
            c.energy_required_mu AS cea_required_mu,
            round(c.energy_supplied_mu * g.days_with_data / g.days_in_month, 3) AS prorated_cea_supplied_mu,
            round(c.energy_required_mu * g.days_with_data / g.days_in_month, 3) AS prorated_cea_required_mu,
            round(100.0 * (g.grid_sum_supplied_mu / nullif(c.energy_supplied_mu * g.days_with_data / g.days_in_month, 0) - 1), 2)
                AS dev_pct,
            round(100.0 * (g.grid_sum_required_mu / nullif(c.energy_required_mu * g.days_with_data / g.days_in_month, 0) - 1), 2)
                AS dev_pct_required,
            {thr} AS threshold_pct,
            CASE
                WHEN g.days_with_data = 0 THEN 'no_grid_data'
                WHEN c.energy_supplied_mu IS NULL THEN 'no_cea_data'
                WHEN abs(100.0 * (g.grid_sum_supplied_mu / (c.energy_supplied_mu * g.days_with_data / g.days_in_month) - 1)) > {thr}
                    THEN 'warn'
                ELSE 'pass'
            END AS status
        FROM grid g
        LEFT JOIN cea c ON c.state_code = g.state_code AND c.period_start = g.month_start AND c.rn = 1
        ORDER BY g.state_code, g.month_start
    """)
    con.execute("""
        UPDATE gold_staging AS g SET cea_month_check =
            CASE WHEN c.dev_pct IS NULL THEN c.status
                 ELSE c.status || ':' || CASE WHEN c.dev_pct >= 0 THEN '+' ELSE '' END || printf('%.1f', c.dev_pct) || '%' END
        FROM cea_month_check c
        WHERE c.state_code = g.state_code AND c.month_start = date_trunc('month', g.date)
    """)


def annotate(con: duckdb.DuckDBPyConnection, warn_rows: list[dict]) -> None:
    """Set quality_status / quality_notes from this run's warn-level gold failures.

    Vocabulary is fixed (ok / warning / missing), so no second audit pass is needed.
    """
    notes: dict[tuple, list[str]] = defaultdict(list)
    warned: set[tuple] = set()
    by_state: dict[str, list[str]] = defaultdict(list)
    for w in warn_rows:
        check, state, d = w["check_name"], w.get("state_code"), w.get("date")
        if check == "gold_no_missing_dates":
            continue  # these rows are already 'missing'
        if state is None:
            continue
        if d is None:  # state-level warning (e.g. cea_month_check) applies to all its rows
            by_state[state].append(check)
            continue
        key = (state, pd.Timestamp(d).date())
        warned.add(key)
        notes[key].append(f"{check}: {w.get('detail')}")

    rows = con.execute(
        "SELECT state_code, date, is_missing, required_is_derived, is_simulated, source_file, "
        "cea_month_check, n_versions, published_at FROM gold_staging"
    ).fetchall()
    updates = []
    for state, d, missing, derived, simulated, source_file, cea, n_versions, published_at in rows:
        key = (state, d)
        parts: list[str] = []
        status = "missing" if missing else "ok"
        if missing:
            parts.append("no valid Grid-India file loaded for this date")
        else:
            if derived:
                parts.append("required derived as met + shortage")
            if simulated:
                label = "SIMULATED REVISION" if "SIMULATED_REVISION" in (source_file or "").upper() else "SIMULATED data"
                parts.append(f"{label} ({source_file})")
            if n_versions and n_versions > 1:
                parts.append(f"{n_versions} versions in silver; using latest published_at {published_at}")
            if key in warned:
                status = "warning"
                parts.extend(notes[key])
        if cea and cea.startswith("warn") and state in by_state:
            if status == "ok":
                status = "warning"
            parts.append(f"cea_month_check warn: {cea.split(':', 1)[1]} vs prorated CEA (monthly, see cea_month_check)")
        elif cea and cea.startswith("no_"):
            parts.append(f"cea_month_check {cea}")
        updates.append([status, "; ".join(parts), state, d])
    con.executemany("UPDATE gold_staging SET quality_status = ?, quality_notes = ? WHERE state_code = ? AND date = ?",
                    updates)


def publish(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("CREATE OR REPLACE TABLE gold_state_daily_energy AS SELECT * FROM gold_staging ORDER BY state_code, date")
