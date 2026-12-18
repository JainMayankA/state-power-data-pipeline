"""Example analytical results over the published gold layer, each printed with its limitations.

    python -m src.analysis [--warehouse FILE] [--state MH --date 2026-10-04]
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import duckdb
import pandas as pd

from src import config

TITLES = {
    "worst_shortfall": "(a) Worst shortfall % by state and day (top 5)",
    "daily_supplied": "(b) Daily energy supplied per state (MU)",
    "grid_vs_cea": "(c) Grid-India window sum vs prorated CEA monthly (MU)",
    "coverage": "(d) Data coverage per state",
    "version_history": "(e) Version history for one state-day (silver)",
}

LIMITATIONS = {
    "worst_shortfall": [
        "Required is DERIVED as met + shortage, so shortfall % only covers shortage Grid-India reported; "
        "it is not true unserved demand (load shedding that was not reported isn't counted).",
        "Next-day operational figures from a single source (Grid-India/NLDC); no RLDC or SLDC cross-check.",
    ],
    "daily_supplied": [
        "Single daily source (Grid-India 'Energy Met'); no independent daily cross-check (no RLDC data).",
        "Values are D+1 operational figures; a later re-issue would change them (gold uses the latest published_at).",
    ],
    "grid_vs_cea": [
        "CEA is monthly only: the comparison prorates the month flat (days_with_data / calendar days in month), "
        "which ignores within-month seasonality.",
        "Hypothesis, not a finding: a large positive gap for PB may reflect early-October load (paddy/irrigation "
        "tail) running above the month average. Confirming it needs the full month of Grid-India dailies.",
        "CEA input is the Oct-2026 REVISED report only; no Provisional file was available.",
    ],
    "coverage": [
        "'derived' = every present day: Grid-India publishes met and shortage, not requirement.",
        "'flagged' = quality_status 'warning' (warn-level checks); see quality_notes and quality_results.",
    ],
    "version_history": [
        "Versions are ordered by published_at (the Date of Reporting printed in the file), never by arrival order.",
        "Any SIMULATED REVISION version comes from the demo and is not a real Grid-India re-issue.",
    ],
}


def load_queries(path: Path = config.ANALYSIS_SQL) -> dict[str, str]:
    text = path.read_text()
    blocks = re.split(r"^-- name:\s*(\w+)\s*$", text, flags=re.MULTILINE)
    return {blocks[i]: blocks[i + 1].strip().rstrip(";") for i in range(1, len(blocks), 2)}


def run_query(con, name: str, sql: str, state: str, event_date: str) -> pd.DataFrame:
    params = {"state_code": state, "event_date": event_date} if "$state_code" in sql else None
    return con.execute(sql, params).df() if params else con.execute(sql).df()


def results(warehouse: Path, state: str = "MH", event_date: str = "2026-10-04") -> dict[str, pd.DataFrame]:
    con = duckdb.connect(str(warehouse), read_only=True)
    try:
        return {name: run_query(con, name, sql, state, event_date) for name, sql in load_queries().items()}
    finally:
        con.close()


def render(name: str, df: pd.DataFrame) -> str:
    with pd.option_context("display.width", 200, "display.max_columns", 30):
        body = df.to_string(index=False) if len(df) else "(no rows)"
    lim = "\n".join(f"  - {line}" for line in LIMITATIONS.get(name, []))
    return f"\n--- {TITLES.get(name, name)} ---\n{body}\nLimitations:\n{lim}\n"


def print_all(warehouse: Path, state: str = "MH", event_date: str = "2026-10-04", only: list[str] | None = None):
    for name, df in results(warehouse, state, event_date).items():
        if only and name not in only:
            continue
        print(render(name, df))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--warehouse", type=Path, default=config.WAREHOUSE_PATH)
    ap.add_argument("--state", default="MH")
    ap.add_argument("--date", default="2026-10-04")
    ap.add_argument("--only", nargs="*", help="query names to print, e.g. version_history")
    a = ap.parse_args()
    print_all(a.warehouse, a.state, a.date, a.only)


if __name__ == "__main__":
    main()
