"""Shared fixtures: isolated bronze folders + warehouses built from data/samples/."""
from __future__ import annotations

import shutil
from pathlib import Path

import duckdb
import pytest

from src import config, run as pipeline

SAMPLES = config.SAMPLES_DIR
GRID_FILES = sorted(p.name for p in SAMPLES.glob("*.xls"))
CEA_FILE = "Power_Supply_Position_-_Energy_13018.pdf"


def make_bronze(root: Path, grid_files=None, extra: list[Path] = ()) -> Path:
    """Create root/grid_india_psp + root/cea_psp from samples (never touches real bronze)."""
    (root / "grid_india_psp").mkdir(parents=True, exist_ok=True)
    (root / "cea_psp").mkdir(parents=True, exist_ok=True)
    for name in GRID_FILES if grid_files is None else grid_files:
        shutil.copyfile(SAMPLES / name, root / "grid_india_psp" / name)
    shutil.copyfile(SAMPLES / CEA_FILE, root / "cea_psp" / CEA_FILE)
    for p in extra:
        shutil.copyfile(p, root / "grid_india_psp" / p.name)
    return root


def run_pipeline(bronze: Path, warehouse: Path) -> dict:
    return pipeline.run(bronze, warehouse, analysis=False, verbose=False)


def query(warehouse: Path, sql: str, params=None):
    con = duckdb.connect(str(warehouse), read_only=True)
    try:
        return con.execute(sql, params or []).fetchall()
    finally:
        con.close()


@pytest.fixture(scope="session")
def baseline(tmp_path_factory):
    """One full pipeline run over the 7 real dailies + CEA (shared, read-only)."""
    root = tmp_path_factory.mktemp("baseline")
    bronze = make_bronze(root / "bronze")
    wh = root / "warehouse.duckdb"
    summary = run_pipeline(bronze, wh)
    return {"bronze": bronze, "warehouse": wh, "summary": summary}
