# Source catalog

The pipeline uses two public sources. Grid-India supplies the daily facts. CEA supplies one monthly reference figure, used only for a sanity check.

| | Grid-India daily PSP | CEA monthly Energy PSP |
|---|---|---|
| Role | Gold daily values (the single daily source) | `cea_month_check` only (monthly macro check) |
| Bronze folder | `data/bronze/grid_india_psp/` | `data/bronze/cea_psp/` |
| Parser | `src/parse_grid_india_psp.py` | `src/parse_cea_psp.py` |
| Files in scope | `01.10.26_NLDC_PSP_834.xls` … `07.10.26_NLDC_PSP_721.xls` (7 files) | `Power_Supply_Position_-_Energy_13018.pdf` (Oct-2026, **Revised**) |

---

## 1. Grid-India: daily Power Supply Position (PSP) report

| Attribute | Detail |
|---|---|
| **Publisher** | Grid Controller of India Ltd (Grid-India, formerly POSOCO), National Load Despatch Centre (NLDC) |
| **Where** | Landing page `https://grid-india.in/en/reports/daily-psp-report`. The list is rendered client-side, so no per-file URL could be confirmed; `manifest.csv` records the landing page with `url_verified=false`. |
| **Why chosen** | It is the only public source with **daily, state-level** energy met and energy shortage for every state in one consistent file. It is the national operator's own operational record. |
| **Grain** | One file per day. Section C has one row per state; we keep PB, MH and KL. |
| **Fields used** | `States`, `Energy Met (MU)`, `Energy Shortage (MU)`, `Date of Reporting`. All MW columns (max demand, shortage at peak, OD/UD, max OD) are ignored. |
| **Timing** | Each file covers the previous day ("Report for previous day"). In all 7 files, Date of Reporting = event date + 1. The OLE metadata shows the files were last saved on D+1, between early morning and midday. The exact publish time is not in the file. |
| **Revisions** | No re-issue was observed for these 7 dates. The pipeline still supports one: a later file for the same event date with a later Date of Reporting becomes a new silver version, and gold uses the latest `published_at`. The demo exercises this with a clearly labelled **SIMULATED REVISION**. |
| **Licence / terms** | No terms-of-use page could be retrieved (the site is a client-side shell). Treated as public government operational data, used here with attribution for analysis. **Unverified.** Confirm before any redistribution. |
| **Limitations** | Next-day operational figures. There is no energy *requirement* column: we derive it as met + shortage. The layout moves between files. Legacy `.xls` format. Unreported load shedding is invisible. |

### File format: answer to the playbook's "Still to verify: Excel version"
All 7 files are **legacy BIFF8 `.xls`** (OLE2 / CDFV2 compound documents, Excel 97-2003), not `.xlsx` and not PDF. They are read with **xlrd 2.x** called directly. pandas 3.x deprecates its own xlrd engine. `.xlsx` files with the same layout are also accepted through openpyxl (the demo variants use this).

### Structure map (sheet `MOP_E`, verified in all 7 files)
| Element | How it is found | Example |
|---|---|---|
| Sheets | `MOP_E, MOP_E1, IR-Line, CrossBorder, TimeSeries`; only `MOP_E` is read | |
| Published date | label `Date of Reporting:` → next non-empty cell to the right | `02-Oct-2026` |
| Section C | title `C. Power Supply Position in States` | row 17 in 01.10 and 05.10; row 18 in the other five |
| Column headers | 2 rows under the title, matched by text | `States` (col 1), `Energy Met` + `(MU)` (col 4), `Energy` + `Shortage (MU)` (col 8) |
| End of section | first row starting `D.` | |

The block **moves by one row** between files. The parser therefore finds every element **by label, never by fixed position**. If a label is missing, the file fails with a clear `ParseError`, is isolated at bronze, and the date surfaces as `missing` in gold.

### Verified values (raw cell precision)
| event date | published | PB met / short | MH met / short | KL met / short |
|---|---|---|---|---|
| 2026-10-01 | 2026-10-02 | 268.43 / 0 | 634.6 / 0 | 98.86 / 0 |
| 2026-10-02 | 2026-10-03 | 266.08 / 0 | 634.9 / 0 | 92.54 / 0 |
| 2026-10-03 | 2026-10-04 | 273.01 / 4.40 | 647.3 / 2.09 | 96.76 / 0 |
| 2026-10-04 | 2026-10-05 | 270.65 / 1.58 | 630.9 / 0 | 86.44 / 0 |
| 2026-10-05 | 2026-10-06 | 271.28 / 4.89 | 662.0 / 0.29 | 91.80 / 0 |
| 2026-10-06 | 2026-10-07 | 267.75 / 10.91 | 662.3 / 1.65 | 92.06 / 0 |
| 2026-10-07 | 2026-10-08 | 258.67 / 5.42 | 673.0 / 2.35 | 94.50 / 0.07 |

**Precision note:** Excel's number format *displays* PB 268.4 and KL 98.9 for 01-Oct, but the cells hold **268.43** and **98.86**. Silver stores the raw cell value, and the unit test asserts it.

---

## 2. CEA: monthly Energy Power Supply Position report

| Attribute | Detail |
|---|---|
| **Publisher** | Central Electricity Authority (CEA), Ministry of Power, Government of India |
| **Where** | Listing: CEA *Reports → Monthly Reports → Power Supply Position – Energy* (`https://cea.nic.in/reports/dashboardView?headingId=107&subHeadingId=1003&subSubHeadingId=10010&title=Power%20Supply%20Position%20-%20Energy&lang=en`). The 2026-10 entry links to `https://cea.nic.in/api/dashboardReports/download-pdf/en/348debff-7960-40eb-9cc6-d074ac279e1d`. That link is recorded in `manifest.csv` with `url_verified=false`, because the downloaded bytes were not hash-checked against it. |
| **Why chosen** | It is the official monthly state-level energy balance, compiled from state utilities. As an independent reference it can catch gross errors in the daily feed. |
| **Grain** | One PDF per month and version. One row per state, region and all-India. |
| **Fields used** | **Month block only:** Energy Requirement (MU), Energy Supplied (MU), Energy not Supplied (MU). The `%` column and the April-to-month (year-to-date) block are ignored. |
| **Timing** | Monthly. A *Provisional* report comes first, and a *Revised* report follows later. |
| **Revisions** | Provisional → Revised. **Only the Oct-2026 Revised report is in scope.** No Provisional file was available. The CEA listing shows one entry per month and does not separate the two versions. The parser reads the version from the title, `(Revised)` / `(Provisional)`, so a Provisional file could be added without code changes. The real provisional→revised correction is **out of scope**: the correction demo uses a simulated *daily* revision instead. |
| **Licence / terms** | `https://cea.nic.in/termsAndConditions?lang=en` is a hosting disclaimer. The footer reads "Copyright © Central Electricity Authority. All Rights Reserved." No explicit reuse licence was found. Used here with attribution for analysis. **Confirm before redistribution.** |
| **Limitations** | Monthly only. Figures are whole MU ("rounded off to nearest unit place"), "Figures in MU net". Per note 3, "Energy Supplied has been matched with Energy Requirement where Energy Requirement is less than Energy Supplied." Bilingual text extraction is fragile. |

### Structure and parsing
- One page. pdfplumber `extract_text()` yields lines such as `पर्ं ाब / Punjab 6,404 6,373 31 0.5 58,234 57,872 362 0.6`.
- The regex anchors on the English name after `/` and requires the full 8-value row, so the first 3 numbers are always the month block.
- Indian digit grouping is stripped (`1,60,532` → 160532). `-` and blank become NULL.
- **Kerala is printed as "Keralam"**, mapped to `KL` through `STATE_ALIASES` in `src/config.py`.
- Verified Oct-2026 Revised (requirement / supplied / not supplied, MU): **PB 6,404 / 6,373 / 31 · MH 20,272 / 20,245 / 27 · KL 2,888 / 2,884 / 4**.

---

## 3. Field mapping

| Target field (silver / gold) | Grid-India daily | CEA monthly | Rule |
|---|---|---|---|
| `state_code` | Section C `States` label (`Punjab`, `Maharashtra`, `Kerala`) | English name after `/` (`Punjab`, `Maharashtra`, `Keralam`) | `STATE_ALIASES` → code; only `TARGET_STATES` kept |
| `period_type` | `day` | `month` | |
| `period_start` (gold `date`) | filename prefix `DD.MM.YY` (event date) | report month from title (`October,2026` → 2026-10-01) | Event date, never the publish date |
| `energy_supplied_mu` | `Energy Met (MU)` | `Energy Supplied (MU)`, month block | Raw precision; `-` / blank → NULL (Grid-India NULL is quarantined) |
| `energy_shortfall_mu` | `Energy Shortage (MU)` | `Energy not Supplied (MU)`, month block | Same |
| `energy_required_mu` | **derived** = met + shortage | `Energy Requirement (MU)` | `required_is_derived = true` for Grid-India |
| `shortfall_pct` (gold) | 100 × shortfall / required | n/a | NULL when required is 0 or NULL |
| `published_at` | `Date of Reporting:` cell | not printed (NULL) | Grid-India rule: `published_at >= event_date + 1 day` |
| `report_version` | `published_at` as an ISO date | `revised` / `provisional` from the title | Part of the silver key; versions ordered by `published_at` |
| `source_file_id` | SHA-256 of raw bytes | SHA-256 of raw bytes | Bronze dedup key; lineage in silver and gold |
| `is_simulated` | `SIMULATED` in the file name | false | Demo files only |
