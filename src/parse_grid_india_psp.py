"""Parser for Grid-India (NLDC) daily Power Supply Position reports.

Verified layout (Oct 2026 files, legacy BIFF8 .xls; .xlsx with the same layout is accepted):
  * sheet ``MOP_E``
  * ``"Date of Reporting:"`` label; the date string is in the next non-empty cell to the
    right (e.g. ``02-Oct-2026``) -> ``published_at``
  * ``"C. Power Supply Position in States"`` title row; the two rows below hold the
    column headers. ``States`` names the state column; ``Energy Met (MU)`` and
    ``Energy Shortage (MU)`` are found by header text. MW columns are ignored.
  * The block moves by one row between files (row 17 vs 18), so everything is found by
    label, never by fixed position.

The event date is the filename prefix ``DD.MM.YY`` ("Report for previous day").
Rule: ``published_at >= event_date + 1 day`` (a later re-issue / revision is allowed).
"""
from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import xlrd

from src import config
from src.models import EnergyRecord, ParsedFile, ParseError

SHEET = "MOP_E"
FILENAME_RE = re.compile(
    r"^(?P<dd>\d{2})\.(?P<mm>\d{2})\.(?P<yy>\d{2})_NLDC_PSP_\d+(?P<suffix>(?:_[A-Z0-9]+)*)\.(?P<ext>xlsx?)$",
    re.IGNORECASE,
)
SECTION_C = "c. power supply position in states"


def parse_filename(name: str) -> tuple[date, bool]:
    """Return (event_date, is_simulated) from e.g. 04.10.26_NLDC_PSP_696_SIMULATED_REVISION.xlsx."""
    m = FILENAME_RE.match(name)
    if not m:
        raise ParseError(f"filename does not match DD.MM.YY_NLDC_PSP_<n>[_SUFFIX].xls(x): {name}")
    event = date(2000 + int(m["yy"]), int(m["mm"]), int(m["dd"]))
    return event, "SIMULATED" in m["suffix"].upper()


def _text(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else re.sub(r"\s+", " ", str(v)).strip()


def _num(v) -> float | None:
    s = _text(v)
    if s in ("", "-"):
        return None
    try:
        return float(s.replace(",", ""))
    except ValueError as e:
        raise ParseError(f"non-numeric energy value {s!r}") from e


def _parse_report_date(v) -> date:
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.date()
    if isinstance(v, date):
        return v
    s = _text(v)
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ParseError(f"unrecognised Date of Reporting value {s!r}")


def read_sheet(path: Path) -> pd.DataFrame:
    """Return sheet MOP_E as a grid of raw cell values (row/col = Excel position - 1)."""
    try:
        if path.suffix.lower() == ".xls":
            # Legacy BIFF8 workbook: read with xlrd directly (pandas' xlrd engine is deprecated).
            with open(os.devnull, "w") as quiet:
                book = xlrd.open_workbook(str(path), logfile=quiet, on_demand=True)
                sheet = book.sheet_by_name(SHEET)
                rows = [sheet.row_values(r) for r in range(sheet.nrows)]
                book.release_resources()
            return pd.DataFrame(rows, dtype=object)
        return pd.read_excel(path, sheet_name=SHEET, header=None, engine="openpyxl")
    except Exception as e:  # corrupt file, missing sheet, wrong format
        raise ParseError(f"cannot read sheet {SHEET} from {path.name}: {type(e).__name__}: {e}") from e


def _find(df: pd.DataFrame, pred) -> list[tuple[int, int]]:
    hits = []
    for r in range(df.shape[0]):
        for c in range(df.shape[1]):
            if pred(_text(df.iat[r, c])):
                hits.append((r, c))
    return hits


def locate_layout(df: pd.DataFrame) -> dict:
    """Find the reporting date and the Section C columns by label."""
    dor = _find(df, lambda s: s.lower().startswith("date of reporting"))
    if not dor:
        raise ParseError("'Date of Reporting' label not found")
    r, c = dor[0]
    value = next((df.iat[r, k] for k in range(c + 1, df.shape[1]) if _text(df.iat[r, k])), None)
    if value is None:
        raise ParseError("'Date of Reporting' has no value")

    sec = _find(df, lambda s: s.lower().startswith(SECTION_C))
    if not sec:
        raise ParseError("Section C 'Power Supply Position in States' not found")
    crow = sec[0][0]
    headers = {
        col: " ".join(_text(df.iat[crow + k, col]) for k in (1, 2) if crow + k < df.shape[0]).lower()
        for col in range(df.shape[1])
    }
    state_col = next((c for c, h in headers.items() if h.strip() == "states"), None)
    met_col = next((c for c, h in headers.items() if "energy met" in h and "(mu)" in h), None)
    short_col = next((c for c, h in headers.items() if "energy" in h and "shortage (mu)" in h), None)
    if None in (state_col, met_col, short_col):
        raise ParseError(f"Section C headers not recognised: {headers}")

    end = df.shape[0]
    for rr in range(crow + 3, df.shape[0]):
        if any(re.match(r"^[D-Z]\.\s", _text(df.iat[rr, cc])) for cc in range(df.shape[1])):
            end = rr
            break
    return {
        "published_at": _parse_report_date(value),
        "first_row": crow + 3,
        "end_row": end,
        "state_col": state_col,
        "met_col": met_col,
        "short_col": short_col,
    }


def parse(path: str | Path) -> ParsedFile:
    path = Path(path)
    event_date, is_simulated = parse_filename(path.name)
    df = read_sheet(path)
    lay = locate_layout(df)

    published_at = lay["published_at"]
    if published_at < event_date + timedelta(days=1):
        raise ParseError(
            f"published_at {published_at} is earlier than event_date + 1 day ({event_date + timedelta(days=1)})"
        )

    records = []
    for r in range(lay["first_row"], lay["end_row"]):
        label = _text(df.iat[r, lay["state_col"]])
        code = config.code_for(label) if label else None
        if not code:
            continue
        met = _num(df.iat[r, lay["met_col"]])
        short = _num(df.iat[r, lay["short_col"]])
        records.append(
            EnergyRecord(
                source=config.SOURCE_GRID_INDIA,
                state_code=code,
                state_label=label,
                period_type="day",
                period_start=event_date,
                report_version=published_at.isoformat(),
                published_at=published_at,
                energy_supplied_mu=met,
                energy_shortfall_mu=short,
                energy_required_mu=None if met is None or short is None else round(met + short, 6),
                required_is_derived=True,
                is_simulated=is_simulated,
                source_file=path.name,
            )
        )
    return ParsedFile(
        source=config.SOURCE_GRID_INDIA,
        source_file=path.name,
        period_start=event_date,
        published_at=published_at,
        report_version=published_at.isoformat(),
        is_simulated=is_simulated,
        records=records,
    )
