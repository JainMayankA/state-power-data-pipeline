"""Bronze boundary: discover raw files, hash them, keep an append-only manifest.

Raw files are never edited. A file whose SHA-256 has already been loaded is skipped
(idempotent reruns, byte-identical re-downloads or renamed copies).
"""
from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from src import config

SOURCE_DIRS = {config.SOURCE_GRID_INDIA: "grid_india_psp", config.SOURCE_CEA: "cea_psp"}
SUFFIXES = {config.SOURCE_GRID_INDIA: (".xls", ".xlsx"), config.SOURCE_CEA: (".pdf",)}

DDL = """
CREATE TABLE IF NOT EXISTS bronze_file_manifest (
    run_id          VARCHAR,
    file_name       VARCHAR,
    source          VARCHAR,
    source_file_id  VARCHAR,   -- SHA-256 of the raw bytes
    size_bytes      BIGINT,
    url             VARCHAR,
    url_verified    BOOLEAN,
    report_date     DATE,      -- event date (daily) or month start (CEA); NULL if unparseable
    ingested_at     TIMESTAMP,
    status          VARCHAR,   -- loaded | skipped_duplicate_hash | error
    error_detail    VARCHAR
)
"""


@dataclass
class BronzeFile:
    path: Path
    source: str
    sha256: str
    size_bytes: int


def ensure(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(DDL)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def discover(bronze_dir: Path) -> list[BronzeFile]:
    files = []
    for source, sub in SOURCE_DIRS.items():
        folder = bronze_dir / sub
        if not folder.exists():
            continue
        for p in sorted(folder.iterdir()):
            if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in SUFFIXES[source]:
                files.append(BronzeFile(p, source, sha256(p), p.stat().st_size))
    return files


def url_for(source: str, report_date) -> tuple[str, bool]:
    urls = config.SOURCE_URLS.get(source, {})
    if report_date is not None:
        key = report_date.strftime("%Y-%m")
        if key in urls:
            return urls[key], False  # listed link, bytes not hash-verified against it
    return urls.get("default", ""), False


def already_loaded(con: duckdb.DuckDBPyConnection, sha: str) -> bool:
    return bool(
        con.execute(
            "SELECT count(*) FROM bronze_file_manifest WHERE source_file_id = ? AND status = 'loaded'", [sha]
        ).fetchone()[0]
    )


def record(con, run_id: str, bf: BronzeFile, status: str, report_date=None, error: str | None = None) -> None:
    url, verified = url_for(bf.source, report_date)
    con.execute(
        "INSERT INTO bronze_file_manifest VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [run_id, bf.path.name, bf.source, bf.sha256, bf.size_bytes, url, verified, report_date,
         datetime.now(timezone.utc).replace(tzinfo=None), status, error],
    )


def write_manifest_csv(bronze_dir: Path, files: list[BronzeFile], con) -> Path:
    """data/bronze/manifest.csv: one line per raw file currently in bronze."""
    out = bronze_dir / "manifest.csv"
    dates = dict(
        con.execute(
            "SELECT source_file_id, max(report_date) FROM bronze_file_manifest GROUP BY source_file_id"
        ).fetchall()
    )
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file_name", "source", "sha256", "size_bytes", "report_date", "url", "url_verified",
                    "acquisition_method", "downloaded_at"])
        for bf in files:
            rd = dates.get(bf.sha256)
            url, verified = url_for(bf.source, rd)
            mtime = datetime.fromtimestamp(bf.path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
            w.writerow([bf.path.name, bf.source, bf.sha256, bf.size_bytes, rd or "", url,
                        str(verified).lower(), "manual_download", mtime])
    return out
