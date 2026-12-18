"""Central configuration for the GridPower pipeline.

The three blocks at the top are the live knobs: edit them and re-run
`python -m src.run`. Everything else is derived from them.
"""
from __future__ import annotations

# =============================================================================
# LIVE KNOBS: safe to edit during a walkthrough
# =============================================================================

# State code -> name as printed in Grid-India's daily PSP (Section C, "States").
TARGET_STATES: dict[str, str] = {
    "PB": "Punjab",
    "MH": "Maharashtra",
    "KL": "Kerala",
}

# Inclusive event-date window (ISO dates). Gold = TARGET_STATES x these days.
DATE_WINDOW: tuple[str, str] = ("2026-10-01", "2026-10-07")

QUALITY_THRESHOLDS: dict[str, float] = {
    # cea_month_check: warn if |grid 7-day sum vs prorated CEA| exceeds this %.
    "cea_month_dev_pct": 5.0,
    # CEA silver rows: |required - supplied - not_supplied| must be <= this (MU).
    "balance_tolerance_mu": 0.5,
    # Unit sanity (error): a daily state value above this is almost surely MW, not MU.
    "max_plausible_daily_mu": 2000.0,
    # Optional plausibility (warn): value within +/- this % of the state's window median.
    "plausible_range_pct": 30.0,
}

# =============================================================================
# Derived settings: normally not edited
# =============================================================================
import calendar  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

# Project root resolves from this file's location, so it works on any machine.
# The default resolves to /Users/mayankambalaljain/GridPower on the author's laptop.
PROJECT_ROOT: Path = Path(os.environ.get("GRIDPOWER_ROOT", Path(__file__).resolve().parents[1]))

DATA_DIR = PROJECT_ROOT / "data"
BRONZE_DIR = DATA_DIR / "bronze"
GRID_INDIA_DIR = BRONZE_DIR / "grid_india_psp"
CEA_DIR = BRONZE_DIR / "cea_psp"
SAMPLES_DIR = DATA_DIR / "samples"
MANIFEST_CSV = BRONZE_DIR / "manifest.csv"
WAREHOUSE_PATH = Path(os.environ.get("GRIDPOWER_WAREHOUSE", DATA_DIR / "warehouse.duckdb"))
DBT_DIR = PROJECT_ROOT / "dbt"
ANALYSIS_SQL = PROJECT_ROOT / "analysis" / "queries.sql"

# dbt runs from the same venv as Python unless overridden (fail-closed if missing).
DBT_EXECUTABLE: str = os.environ.get("GRIDPOWER_DBT", str(Path(sys.executable).parent / "dbt"))

SOURCE_GRID_INDIA = "grid_india_psp"
SOURCE_CEA = "cea_psp"

# Every name variant seen in the sources, mapped to our state code.
# CEA prints Kerala as "Keralam" (verified in the Oct-2026 Revised PDF).
STATE_ALIASES: dict[str, str] = {
    "punjab": "PB",
    "maharashtra": "MH",
    "kerala": "KL",
    "keralam": "KL",
}

# Where each source is published. Grid-India's daily list renders client-side, so
# no per-file URL was confirmed: we record the landing page (url_verified=false).
# The CEA month link comes from the CEA listing page; its bytes were not hash-checked.
SOURCE_URLS: dict[str, dict[str, str]] = {
    SOURCE_GRID_INDIA: {
        "default": "https://grid-india.in/en/reports/daily-psp-report",
    },
    SOURCE_CEA: {
        "default": (
            "https://cea.nic.in/reports/dashboardView?headingId=107&subHeadingId=1003"
            "&subSubHeadingId=10010&title=Power%20Supply%20Position%20-%20Energy&lang=en"
        ),
        "2026-10": "https://cea.nic.in/api/dashboardReports/download-pdf/en/348debff-7960-40eb-9cc6-d074ac279e1d",
    },
}


def window_dates() -> list[date]:
    start, end = (date.fromisoformat(d) for d in DATE_WINDOW)
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def days_in_month(d: date) -> int:
    """Proration denominator from the calendar (31 for October), never hard-coded."""
    return calendar.monthrange(d.year, d.month)[1]


def code_for(name: str) -> str | None:
    """Map a source state label to a target state code (None if not targeted)."""
    code = STATE_ALIASES.get(name.strip().lower())
    return code if code in TARGET_STATES else None


def expected_states_per_file() -> int:
    return len(TARGET_STATES)


def expected_gold_rows() -> int:
    return len(TARGET_STATES) * len(window_dates())


def dbt_vars() -> str:
    """Thresholds and expectations passed to dbt via --vars (single source of truth)."""
    return json.dumps(
        {
            **QUALITY_THRESHOLDS,
            "expected_rows": expected_gold_rows(),
            "state_codes": sorted(TARGET_STATES),
            "window_start": DATE_WINDOW[0],
            "window_end": DATE_WINDOW[1],
        }
    )
