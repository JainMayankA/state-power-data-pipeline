# GridPower: state-level power data pipeline

This pipeline loads the daily energy position of **Punjab, Maharashtra and Kerala** for **1–7 October 2026**. The daily figures come from real Grid-India daily PSP reports. CEA's October 2026 *Revised* monthly report is used as a cross-check. Data flows bronze → silver → gold in DuckDB, with quality gates at each boundary and Write-Audit-Publish via dbt tests.

- Design, data dictionary, decisions, limitations: [docs/design.md](docs/design.md)
- Sources, field mapping, file structure: [docs/source_catalog.md](docs/source_catalog.md)

## Setup
```bash
cd /path/to/GridPower            # all paths resolve from src/config.py's location
python3 -m venv .venv            # tested with Python 3.14
.venv/bin/pip install -r requirements.txt
```

## Run
```bash
.venv/bin/python -m src.run                 # ingest → silver → gold_staging → dbt test → publish
.venv/bin/pytest                            # 41 tests (parsers, silver, gold/WAP, analysis)
bash demo/run_demo.sh                       # 6 before/after scenarios in data/demo_work/
.venv/bin/python -m src.analysis --only version_history --state MH --date 2026-10-04
```

`src.run` prints a summary and then the example analyses:
- files new / skipped / errored
- silver rows written and quarantined
- gold rows
- checks failed by severity
- **PUBLISHED / BLOCKED**

It exits with code 1 if publishing was blocked.

Expected result on the bundled data:
- 8 files loaded, 24 silver rows, 21 gold rows, PUBLISHED.
- 1 warning: Punjab's 7-day sum is **+30.4%** above prorated CEA. This is a hypothesis to investigate, not a finding; see the design doc.

## Live config (top of `src/config.py`)
| Knob | Default | Effect |
|---|---|---|
| `TARGET_STATES` | PB, MH, KL | States kept; gold rows = states × days; bronze expects this many states per file |
| `DATE_WINDOW` | 2026-10-01 → 2026-10-07 | Gold spine; CEA proration uses the calendar's days in the month |
| `QUALITY_THRESHOLDS` | 5% CEA deviation, 0.5 MU balance, 2000 MU/day unit sanity, ±30% plausibility | Passed to dbt with `--vars` |

## Outputs (DuckDB `data/warehouse.duckdb`)
| Table | Grain |
|---|---|
| `gold_state_daily_energy` | One row per state per day: required, supplied, shortfall (MU), shortfall %, `quality_status`, `quality_notes`, `cea_month_check` and lineage (`source_file_id`, `report_version`, `published_at`) |
| `cea_month_check` | Grid-India window sum vs CEA monthly figure prorated by calendar days |
| `silver_state_energy` / `silver_quarantine` | All versions / rejected rows with reason |
| `bronze_file_manifest`, `quality_results` | File log (SHA-256, status) / check summaries and failures per run |

## Layout
```
data/bronze/{grid_india_psp,cea_psp}/   raw files (never edited) + manifest.csv
data/samples/                           committed copies used by tests and the demo
src/        config, ingest, parse_grid_india_psp, parse_cea_psp, silver, gold, quality, analysis, run
dbt/        dbt-duckdb project, tests only (sources + singular tests)
analysis/   example queries (printed with limitations)
tests/      pytest     demo/  run_demo.sh, make_variants.py, show.py     docs/
```

## Demo scenarios (`demo/run_demo.sh`)
1. Baseline load, then a rerun: identical row count and checksum, every file skipped by hash.
2. Late file: 04-Oct missing (explicit `missing` rows), then filled.
3. **SIMULATED REVISION** of MH 04-Oct (630.9 → 640.9, published 06-Oct). Then the late older version: the original arrives after the revision, and gold keeps 640.9.
4. Byte-identical renamed copy: skipped at bronze, silver unchanged.
5. Broken sample (SIMULATED, KL = −5): the row goes to `silver_quarantine`, and gold is unchanged.
6. Corrupt file: the error is logged, the batch completes, and the date shows `missing`.

The demo works only in `data/demo_work/` (git-ignored). Real bronze files are never modified.
