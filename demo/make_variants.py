"""Generate demo/test variants of real Grid-India files. Raw bronze files are never edited.

    python -m demo.make_variants <out_dir>

Produces (all clearly labelled in the file name):
  04.10.26_NLDC_PSP_696_SIMULATED_REVISION.xlsx  MH Energy Met 630.9 -> 640.9, Date of Reporting 06-Oct-2026
  05.10.26_NLDC_PSP_931_SIMULATED_BROKEN.xlsx    KL Energy Met -> -5 (negative), Date of Reporting 07-Oct-2026
  01.10.26_NLDC_PSP_834_COPY.xls                 byte-identical renamed copy
  06.10.26_NLDC_PSP_293_CORRUPT.xls              truncated to 4 KB (unreadable)
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pandas as pd
from openpyxl import Workbook

from src import config
from src.parse_grid_india_psp import SHEET, _text, locate_layout, read_sheet

SRC = config.SAMPLES_DIR


def write_variant(src: Path, dst: Path, *, state_name: str | None = None, new_met: float | None = None,
                  report_date: str | None = None) -> Path:
    """Copy MOP_E of `src` into a new .xlsx, optionally changing one state's Energy Met and the reporting date."""
    df = read_sheet(src)
    lay = locate_layout(df)
    if state_name is not None:
        rows = [r for r in range(lay["first_row"], lay["end_row"]) if _text(df.iat[r, lay["state_col"]]) == state_name]
        if len(rows) != 1:
            raise ValueError(f"{state_name} found {len(rows)}x in {src.name}")
        df.iat[rows[0], lay["met_col"]] = new_met
    if report_date is not None:
        r, c = next((r, c) for r in range(df.shape[0]) for c in range(df.shape[1])
                    if _text(df.iat[r, c]).lower().startswith("date of reporting"))
        k = next(k for k in range(c + 1, df.shape[1]) if _text(df.iat[r, k]))
        df.iat[r, k] = report_date
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET
    for r in range(df.shape[0]):
        for c in range(df.shape[1]):
            v = df.iat[r, c]
            if v is not None and not (isinstance(v, float) and pd.isna(v)):
                ws.cell(row=r + 1, column=c + 1, value=v.item() if hasattr(v, "item") else v)
    dst.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dst)
    return dst


def simulated_revision(out_dir: Path, new_met: float = 640.9) -> Path:
    return write_variant(SRC / "04.10.26_NLDC_PSP_696.xls", out_dir / "04.10.26_NLDC_PSP_696_SIMULATED_REVISION.xlsx",
                         state_name="Maharashtra", new_met=new_met, report_date="06-Oct-2026")


def broken_sample(out_dir: Path) -> Path:
    return write_variant(SRC / "05.10.26_NLDC_PSP_931.xls", out_dir / "05.10.26_NLDC_PSP_931_SIMULATED_BROKEN.xlsx",
                         state_name="Kerala", new_met=-5.0, report_date="07-Oct-2026")


def byte_copy(out_dir: Path) -> Path:
    dst = out_dir / "01.10.26_NLDC_PSP_834_COPY.xls"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SRC / "01.10.26_NLDC_PSP_834.xls", dst)
    return dst


def corrupt(out_dir: Path) -> Path:
    dst = out_dir / "06.10.26_NLDC_PSP_293_CORRUPT.xls"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes((SRC / "06.10.26_NLDC_PSP_293.xls").read_bytes()[:4096])
    return dst


def make_all(out_dir: Path) -> list[Path]:
    return [simulated_revision(out_dir), broken_sample(out_dir), byte_copy(out_dir), corrupt(out_dir)]


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else config.DATA_DIR / "demo_work" / "variants"
    for p in make_all(out):
        print(p)
