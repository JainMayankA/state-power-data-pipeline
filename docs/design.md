# GridPower design: state-level daily energy pipeline

**Scope:** daily energy required / supplied / shortfall (MU) for **Punjab (PB), Maharashtra (MH) and Kerala (KL)**, **2026-10-01 to 2026-10-07**. The daily values come from Grid-India's daily PSP reports. CEA's Oct-2026 *Revised* monthly report is used as a macro cross-check.
Sources are described in [source_catalog.md](source_catalog.md).

## 1. Architecture

```
data/bronze/ (raw, never edited)
   │  ingest.py: SHA-256, skip known hashes, bronze_file_manifest, manifest.csv
   │  parse_grid_india_psp.py / parse_cea_psp.py → typed records (pydantic)
   │  BRONZE GATE: unreadable file or ≠ len(TARGET_STATES) states → error logged, file skipped, batch continues
   ▼
silver_state_energy           silver.py: row checks → silver_quarantine; content dedup; upsert on
   │                          (source, state_code, period_start, report_version)
   ▼
gold_staging + cea_month_check   gold.py: spine(states × window) ⟕ latest version by published_at
   │  AUDIT: quality.py → dbt test --store-failures (silver + gold) → quality_results
   │  ANNOTATE: quality_status / quality_notes from this run's warn failures
   ▼  PUBLISH only if 0 error-severity failures (fail-closed if dbt cannot run)
gold_state_daily_energy        CREATE OR REPLACE TABLE … AS SELECT * FROM gold_staging
   ▼
analysis/queries.sql → src/analysis.py (each result printed with its limitations)
```

Orchestration is `python -m src.run` (`src/run.py`), with DuckDB as the store (`data/warehouse.duckdb`). dbt-duckdb is used **for tests only**: the Python code creates the tables, and `dbt/models/schema.yml` declares them as sources.

### Three quality boundaries
| Boundary | What is checked | On failure |
|---|---|---|
| **Bronze (arrives)** | SHA-256 already loaded? File readable, sheet/labels found, filename date valid, `published_at >= event + 1 day`, exactly `len(TARGET_STATES)` distinct target states | Duplicate hash → `skipped_duplicate_hash`. Any other failure → `error` in `bronze_file_manifest` + `quality_results`, file skipped, batch continues. The date then appears as an explicit `missing` row in gold. |
| **Silver (transformed)** | Duplicate state in one file, blank met, negative values, CEA balance (\|req − sup − not_sup\| ≤ 0.5 MU), content hash vs latest version | Bad rows → `silver_quarantine` (check_name, reason, source_file_id) and a `quality_results` failure. Identical content → no new version. |
| **Gold (published, WAP)** | dbt tests on `gold_staging`, `cea_month_check`, `silver_*` (table below) | Any **error** → **PUBLISH BLOCKED**, previous `gold_state_daily_energy` kept. **Warn** → published; the affected rows get `quality_status = 'warning'` + a note. |

dbt tests (`dbt/tests/*.sql`, thresholds passed with `--vars` from `src/config.py`):

| Test | Severity |
|---|---|
| silver not_null keys, `silver_unique_version_key`, quarantine not_null | error |
| `gold_unique_state_date`, `gold_accepted_state_codes`, `gold_row_count` (= states × days) | error |
| `gold_non_negative`, `gold_unit_sanity_mu_not_mw` (> 2000 MU/day ⇒ a MW column read as MU) | error |
| `gold_required_equals_supplied_plus_shortfall` (derived rows) | error |
| `gold_quality_status_accepted` (ok / warning / missing) | error |
| `gold_no_missing_dates` | warn |
| `cea_month_check_within_threshold` (5%) | warn |
| `gold_plausible_range` (±30% of the state's window median; the optional check, built) | warn |

### Versioning model
- The silver key is `(source, state_code, period_start, report_version)`. For Grid-India `report_version = published_at` (the file's *Date of Reporting*). For CEA it is `revised` / `provisional`.
- **Versions are ordered by `published_at`, never by arrival order.** Gold takes `row_number() OVER (PARTITION BY state, date ORDER BY published_at DESC) = 1`. A late-arriving *older* file is stored as history but never overrides a newer one (demo scenario 3).
- **Content dedup:** `content_hash` covers the numbers only. If it equals the latest version's hash (or the hash already stored under the same key), nothing is inserted. A re-issued file with identical numbers therefore creates no new version (demo scenario 5: PB/MH rows).
- **Byte dedup** happens earlier, at bronze, by SHA-256 (demo scenario 4).
- **Idempotency:** a rerun skips every known hash, writes no silver rows and rebuilds identical gold. `updated_at` is the silver `ingested_at` of the chosen version, not "now", so the gold checksum is stable (demo scenario 1).

### CEA monthly check (never prorated into daily rows)
For each state and month, `cea_month_check` compares Σ Grid-India *met* over the days we have with `CEA supplied × days_with_data / days_in_month`. The denominator comes from the calendar (`calendar.monthrange`, 31 for October). It warns if |dev| > `cea_month_dev_pct` (5%). The same comparison is also stored for *required*. The result is joined to every gold row as `cea_month_check` (e.g. `warn:+30.4%`).

**Current result:** PB **+30.4% (warn)**, MH −0.6%, KL +0.3%.
**Hypothesis, not a finding:** Punjab's early-October load (the paddy-season irrigation tail) may run well above its October average, so a flat 7/31 proration understates the first week. Possible contributors include Grid-India "energy met" vs CEA "MU net" accounting. Testing the hypothesis needs the full month of dailies.

## 2. Data dictionary

| Table | Grain | Key | Columns |
|---|---|---|---|
| `bronze_file_manifest` | one row per file per run (append-only log) | (run_id, file_name) | run_id, file_name, source, source_file_id (SHA-256), size_bytes, url (publisher page), report_date, ingested_at, status (`loaded` / `skipped_duplicate_hash` / `error`), error_detail |
| `silver_state_energy` | one row per source × state × period × version | (source, state_code, period_start, report_version) | state_label, period_type (`day`/`month`), published_at, energy_required_mu, energy_supplied_mu, energy_shortfall_mu, required_is_derived, is_simulated, content_hash, source_file, source_file_id, ingested_at |
| `silver_quarantine` | one row per rejected record | none (append-only) | run_id, check_name, reason, source, source_file, source_file_id, state_code, period_start, report_version, the three energy values, quarantined_at |
| `gold_staging` | one row per target state × window day | (state_code, date) | Same columns as published gold; rebuilt every run; the audit target |
| `gold_state_daily_energy` | one row per target state × window day (21) | (state_code, date) | state_code, state_name, date, energy_required_mu, energy_supplied_mu, energy_shortfall_mu, shortfall_pct, source, report_version, source_file_id, source_file, quality_status (`ok`/`warning`/`missing`), quality_notes, cea_month_check, required_is_derived, published_at, n_versions, is_missing, is_simulated, updated_at |
| `cea_month_check` | one row per state × month in the window | (state_code, month_start) | days_in_window, days_with_data, days_in_month, grid_sum_supplied_mu, grid_sum_required_mu, cea_report_version, cea_supplied_mu, cea_required_mu, prorated_cea_supplied_mu, prorated_cea_required_mu, dev_pct, dev_pct_required, threshold_pct, status (`pass`/`warn`/`no_cea_data`/`no_grid_data`) |
| `quality_results` | one **summary** row per check per run, plus one **failure** row per failing record | (run_id, check_name, record_type, …) | run_id, checked_at, boundary, check_name, severity, record_type, status, failures_count, state_code, date, source_file, detail |
| `gold_spine` | helper: states × window days | (state_code, date) | state_name, month_start, days_in_month |

dbt's `--store-failures` tables (schema `main_dbt_test__audit`) are read by `quality.py` and copied into `quality_results`.

## 3. Automation plan (production; not built)
1. **Schedule:** cron or an Airflow DAG daily at **~10:00 IST**. File metadata shows the D+1 report is saved between early morning and midday.
2. **Locate:** build the expected name from the date pattern `DD.MM.YY_NLDC_PSP_*.xls`. The numeric suffix (`_834`, `_491`, …) **cannot be derived from the date**, so the job resolves the exact file from the publisher's report listing for that date. The same applies to CEA, whose links are opaque IDs on the monthly listing.
3. **Download** with retry and exponential backoff (e.g. 5 tries: 1, 2, 4, 8, 16 min). **Skip if the SHA-256 is already in the manifest.**
4. **Run** `python -m src.run`. Exit code 1 means publish was blocked, which pages the on-call.
5. **Alert** if the day's file is **still missing at 12:00 IST**, if a bronze error occurs, or if an error-severity check fails. Warnings go to a daily digest.
6. **CEA:** a monthly job polls the listing and loads Provisional, then Revised (the parser already reads the version).

## 4. Assumptions
- Files were downloaded manually from the publishers' report pages (allowed for this assignment). Provenance is the publisher page plus download time and SHA-256 in `data/bronze/manifest.csv`. Automated download is the production step in §3.
- The filename `DD.MM.YY` is the event date ("Report for previous day"). *Date of Reporting* is the publication date, at date granularity.
- Grid-India "Energy Met" equals energy supplied, and "Energy Shortage" equals energy not supplied. Required = met + shortage.
- State names in Section C are stable. Each target state appears once per file (verified for all 7).
- A later *Date of Reporting* for the same event date is a correction and supersedes earlier versions.
- CEA's monthly figures are comparable in scale to Grid-India's state energy met, close enough for a ±5% sanity check rather than reconciliation.
- Thresholds (5%, 0.5 MU, 2000 MU/day, 30%) are initial engineering judgements, editable in `src/config.py`.

## 5. Limitations
- **One daily source.** There is no independent daily cross-check of Grid-India's numbers.
- **Required is derived** (met + shortage). Grid-India does not publish requirement, and unreported load shedding is invisible.
- **The CEA check is monthly only.** Flat proration ignores within-month seasonality, so it can flag a real seasonal pattern (see the PB hypothesis).
- **Excel/PDF parsing is fragile when layouts change.** Label-based lookup tolerates row shifts. A renamed label or a new column layout fails loudly at bronze and never silently.
- **The correction demo uses a SIMULATED REVISION**, labelled in the file name, the gold `quality_notes`, the demo output and here. It is not a real Grid-India re-issue.
- **CEA is Revised-only.** The provisional→revised path is supported by the parser but untested on real data.
- Published dates have day precision. Two different files with the same event date and the same Date of Reporting resolve by upsert (last write wins); see production additions.

## 6. Documented gaps
- **No RLDC daily cross-check.** Regional (NRLDC/WRLDC/SRLDC) daily reports were not ingested.
- **No real Grid-India re-issue found** for 01–07 Oct 2026, so corrections are demonstrated with a simulated file.
- **No CEA Provisional report** for Oct-2026 in bronze, so the real provisional→revised correction is not demonstrated.

## 7. Decision log

| Decision | How reached | Alternative rejected | Trade-off |
|---|---|---|---|
| **Window moved from July to October 2026** | The October 2026 Grid-India dailies and the CEA Oct-2026 Revised report are the files actually downloaded and verified cell by cell. Building on them keeps every number checkable. | Keep the playbook's July 2026 window | The playbook's July examples no longer apply verbatim. October's early-month seasonality makes the CEA proration noisier (PB warn). |
| Grid-India `.xls` read with **xlrd** (BIFF8), not PDF | Inspection: all 7 files are OLE2/BIFF8 workbooks | PDF parsing of the same report | Adds a dependency on a legacy-format library. Exact cell values beat text extraction. |
| **Raw precision** stored (268.43, not 268.4) | The cells hold more precision than Excel displays | Round to 1 dp at parse time | Tests assert raw values. The brief's 1-dp figures are documented as display rounding. |
| Locate cells **by label** | Section C sits on row 17 in some files and row 18 in others | Fixed row/column offsets | Slightly more code; robust to row shifts. A missing label fails loudly. |
| **dbt-duckdb for tests only** | Tests are declarative and reviewable; transformations stay in testable Python | dbt models for silver/gold | Two tools, but each does one job. A DuckDB file lock means Python must close before dbt runs. |
| **Version by `published_at`**, not arrival | Late or replayed files must not override newer data | Last-loaded wins | Needs a trustworthy published date. Day precision only. |
| Rule `published_at >= event_date + 1` (not `==`) | A re-issue legitimately carries a later report date. The strict rule rejected the revision file. | Exactly event + 1 | A wildly late date is accepted. It is visible in the `published_at` and `n_versions` lineage. |
| **CEA never prorated into daily rows**; a monthly check only | Monthly totals carry no daily shape | Fill daily rows with CEA/31 | Fewer "complete" numbers, but no fabricated daily data. |
| Proration denominator from the **calendar** | Correct for any month | Hard-coded 31 | None. |
| Prorate by **days_with_data**, not window length | A missing day must not inflate the deviation | Always 7/31 | The deviation is computed over fewer days when data is missing. |
| **Single audit pass**, annotation in Python | Annotation uses a fixed vocabulary (ok/warning/missing). Lean scope. | A second dbt pass after annotation | The post-annotation state is not re-tested by dbt (it is covered by pytest). |
| **Simulated revision** for the correction demo | No real re-issue exists for the window | Wait for, or fabricate, a "real" re-issue | Clearly labelled as simulated everywhere. |
| Missing dates are **explicit rows**; `no_missing_dates` is a warning | Consumers should see gaps rather than silent absence. One bad file should not block the other 20 rows. | Block publish on any gap | Gold can publish with `missing` rows. They are flagged in `quality_status`. |
| `updated_at` = the chosen version's `ingested_at` | Reruns must be byte-identical | `now()` at publish | It does not record "last publish time" (that is in `quality_results.checked_at`). |

## 8. Production additions (dropped for scope)
- A `supplied ≤ required` test. It holds by construction today (required is derived, and CEA note 3 matches supplied to requirement).
- A `conflicting_same_published_at` quarantine rule: two files with the same event and report date but different numbers. Today this is last-write-wins via upsert.
- A per-row **pass** record for each check in `quality_results` (today: summary + failures only).
- A **second audit pass** after quality annotation.
- Timestamp-precision `published_at` (from HTTP `Last-Modified` or the listing) instead of a date.
- **A PDF daily would be parsed with pdfplumber** (same label-based approach as the CEA parser). No Grid-India PDF daily exists in scope.

## 9. Out of scope → production equivalent
| Out of scope here | Production equivalent |
|---|---|
| Web scrapers | A downloader job per source against the publisher listings, with retry, backoff and hash-skip (§3) |
| Airflow / scheduling | An Airflow DAG (or cron + alerting) running ingest → run → alert, with SLA at 12:00 IST |
| Docker | A container image pinned from `requirements.txt`, run by the scheduler |
| Dashboards | A BI tool on `gold_state_daily_energy` + `quality_results` (read-only role) |
| SCD2 history tables | `silver_state_energy` already keeps every version. In production, add valid_from/valid_to or a snapshot table. |
| Data catalog | Publish the data dictionary and source catalog into the org catalog (e.g. DataHub / Unity Catalog) with lineage from `source_file_id` |

## 10. Security (production, one line)
Consumers get a **read-only role** on gold. Only the pipeline's service identity has the **write role** on bronze, silver and gold. Any future source credentials live in a **secrets vault**, never in the repo or config.
