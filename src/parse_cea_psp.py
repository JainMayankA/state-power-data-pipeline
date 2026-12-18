"""Parser for CEA monthly "Energy Power Supply Position Report" PDFs.

Verified layout (Oct-2026 Revised, 1 page): bilingual Hindi/English rows such as
    "पर्ं ाब / Punjab 6,404 6,373 31 0.5 58,234 57,872 362 0.6"
= state, then the month block (Requirement, Supplied, Not Supplied MU, Not Supplied %)
and the April-to-month YTD block, which is ignored. Numbers use Indian grouping
("1,60,532"). Kerala is printed as "Keralam".

report_version comes from the title ("(Revised)" / "(Provisional)"), so a provisional
file can be dropped into data/bronze/cea_psp/ later without code changes.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import pdfplumber

from src import config
from src.models import EnergyRecord, ParsedFile, ParseError

NUM = r"(-|[\d,]+(?:\.\d+)?)"
PCT = r"(?:-|[\d.]+)"
# "/ <English name> [(#)] req sup ens pct  ytd_req ytd_sup ytd_ens ytd_pct"
ROW_RE = re.compile(
    rf"/\s*(?P<name>[A-Za-z][A-Za-z&.\- ]*?)\s*(?:\([#*]+\))?\s+{NUM}\s+{NUM}\s+{NUM}\s+{PCT}"
    rf"\s+{NUM}\s+{NUM}\s+{NUM}\s+{PCT}\s*$"
)
VERSION_RE = re.compile(r"\((Revised|Provisional)\)", re.IGNORECASE)
MONTH_RE = re.compile(r"/\s*([A-Z][a-z]+),\s*(\d{4})")


def to_number(s: str | None) -> float | None:
    """'1,60,532' -> 160532.0 ; '-' or blank -> None."""
    if s is None:
        return None
    s = s.strip()
    if s in ("", "-"):
        return None
    return float(s.replace(",", ""))


def extract_text(path: Path) -> str:
    try:
        with pdfplumber.open(path) as pdf:
            return "\n".join(p.extract_text() or "" for p in pdf.pages)
    except Exception as e:
        raise ParseError(f"cannot read PDF {path.name}: {type(e).__name__}: {e}") from e


def parse_text(text: str, source_file: str) -> ParsedFile:
    vm = VERSION_RE.search(text)
    if not vm:
        raise ParseError("report version (Revised/Provisional) not found in title")
    version = vm.group(1).lower()

    mm = MONTH_RE.search(text)
    if not mm:
        raise ParseError("report month not found")
    period_start = datetime.strptime(f"{mm.group(1)} {mm.group(2)}", "%B %Y").date().replace(day=1)

    records = []
    for line in text.splitlines():
        m = ROW_RE.search(line)
        if not m:
            continue
        code = config.code_for(m["name"])
        if not code:
            continue
        req, sup, ens = (to_number(m.group(i)) for i in (2, 3, 4))
        records.append(
            EnergyRecord(
                source=config.SOURCE_CEA,
                state_code=code,
                state_label=m["name"].strip(),
                period_type="month",
                period_start=period_start,
                report_version=version,
                published_at=None,
                energy_required_mu=req,
                energy_supplied_mu=sup,
                energy_shortfall_mu=ens,
                required_is_derived=False,
                source_file=source_file,
            )
        )
    return ParsedFile(
        source=config.SOURCE_CEA,
        source_file=source_file,
        period_start=period_start,
        report_version=version,
        records=records,
    )


def parse(path: str | Path) -> ParsedFile:
    path = Path(path)
    return parse_text(extract_text(path), path.name)


def month_of(d: date) -> date:
    return d.replace(day=1)
