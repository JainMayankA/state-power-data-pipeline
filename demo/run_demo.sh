#!/usr/bin/env bash
# GridPower correction / robustness demo. Six scenarios, each printing BEFORE and AFTER.
#
# Isolation: everything happens under data/demo_work/ (git-ignored). The real
# data/bronze/ files and data/warehouse.duckdb are never touched; inputs are copied
# from data/samples/. Simulated files carry "SIMULATED" in their name.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
WORK="$ROOT/data/demo_work"
SAMPLES="$ROOT/data/samples"
CEA="Power_Supply_Position_-_Energy_13018.pdf"

rm -rf "$WORK"
mkdir -p "$WORK"

banner() { printf '\n\n%s\n%s\n%s\n' "########################################################################" "# $1" "########################################################################"; }
step()   { printf '\n>>> %s\n' "$1"; }
show()   { "$PY" -m demo.show "$@"; }
# Run the pipeline quietly except for its summary block.
pipeline() { "$PY" -m src.run --bronze-dir "$1" --warehouse "$2" --no-analysis | sed -n '/^Bronze/,/^Publish/p' || true; }
# fresh_bronze DIR [exclude-prefix]: copy the 7 real dailies (minus an optional date prefix) + CEA.
fresh_bronze() {
  mkdir -p "$1/grid_india_psp" "$1/cea_psp"
  for f in "$SAMPLES"/*.xls; do
    b="$(basename "$f")"
    if [[ -n "${2:-}" && "$b" == "$2"* ]]; then continue; fi
    cp "$f" "$1/grid_india_psp/"
  done
  cp "$SAMPLES/$CEA" "$1/cea_psp/"
}
clone() { mkdir -p "$2"; cp -R "$1/bronze" "$2/bronze"; cp "$1/warehouse.duckdb" "$2/warehouse.duckdb"; }

step "Generating demo variants (SIMULATED REVISION, SIMULATED BROKEN sample, byte copy, corrupt file)"
"$PY" -m demo.make_variants "$WORK/variants"

# ---------------------------------------------------------------------------------------------
banner "SCENARIO 1: Baseline load, then RERUN (idempotency)"
S1="$WORK/s1"; fresh_bronze "$S1/bronze"
step "BEFORE: empty warehouse"; show checksum "$S1/warehouse.duckdb"
step "Run 1"; pipeline "$S1/bronze" "$S1/warehouse.duckdb"
step "AFTER run 1"; show checksum "$S1/warehouse.duckdb"
step "Run 2 (same inputs)"; pipeline "$S1/bronze" "$S1/warehouse.duckdb"
step "AFTER run 2: same row count and checksum; every file skipped by hash"
show checksum "$S1/warehouse.duckdb"; show bronze "$S1/warehouse.duckdb"

# ---------------------------------------------------------------------------------------------
banner "SCENARIO 2: LATE FILE (04-Oct daily arrives a run late)"
S2="$WORK/s2"; fresh_bronze "$S2/bronze" "04.10.26"
step "Run without 04.10.26_NLDC_PSP_696.xls"; pipeline "$S2/bronze" "$S2/warehouse.duckdb"
step "BEFORE: 2026-10-04 is an explicit 'missing' row (gold still published)"
show gold "$S2/warehouse.duckdb" "date = '2026-10-04'"
cp "$SAMPLES/04.10.26_NLDC_PSP_696.xls" "$S2/bronze/grid_india_psp/"
step "File arrives; rerun"; pipeline "$S2/bronze" "$S2/warehouse.duckdb"
step "AFTER: 2026-10-04 filled"
show gold "$S2/warehouse.duckdb" "date = '2026-10-04'"

# ---------------------------------------------------------------------------------------------
banner "SCENARIO 3: SIMULATED REVISION (MH 04-Oct 630.9 -> 640.9, published 06-Oct), then LATE OLDER VERSION"
echo "NOTE: the revision is SIMULATED for the demo. No real Grid-India re-issue was found."
S3="$WORK/s3"; clone "$S1" "$S3"
step "BEFORE: MH 2026-10-04"; show gold "$S3/warehouse.duckdb" "state_code = 'MH' AND date = '2026-10-04'"
cp "$WORK/variants/04.10.26_NLDC_PSP_696_SIMULATED_REVISION.xlsx" "$S3/bronze/grid_india_psp/"
step "Load SIMULATED REVISION (published_at 06-Oct >= event + 1 day, so it passes bronze)"
pipeline "$S3/bronze" "$S3/warehouse.duckdb"
step "AFTER: gold uses the later published_at"
show gold "$S3/warehouse.duckdb" "state_code = 'MH' AND date = '2026-10-04'"
show versions "$S3/warehouse.duckdb" MH 2026-10-04

step "Late older version: fresh warehouse, load the SIMULATED REVISION first, then the original"
S3B="$WORK/s3b"; fresh_bronze "$S3B/bronze" "04.10.26"
cp "$WORK/variants/04.10.26_NLDC_PSP_696_SIMULATED_REVISION.xlsx" "$S3B/bronze/grid_india_psp/"
pipeline "$S3B/bronze" "$S3B/warehouse.duckdb"
step "BEFORE original arrives"; show gold "$S3B/warehouse.duckdb" "state_code = 'MH' AND date = '2026-10-04'"
cp "$SAMPLES/04.10.26_NLDC_PSP_696.xls" "$S3B/bronze/grid_india_psp/"
pipeline "$S3B/bronze" "$S3B/warehouse.duckdb"
step "AFTER original (older published_at) arrives late: gold still 640.9 (ordered by published_at, not arrival)"
show gold "$S3B/warehouse.duckdb" "state_code = 'MH' AND date = '2026-10-04'"
show versions "$S3B/warehouse.duckdb" MH 2026-10-04

# ---------------------------------------------------------------------------------------------
banner "SCENARIO 4: DUPLICATE (byte-identical renamed copy of 01-Oct)"
S4="$WORK/s4"; clone "$S1" "$S4"
step "BEFORE"; show silver_count "$S4/warehouse.duckdb"
cp "$WORK/variants/01.10.26_NLDC_PSP_834_COPY.xls" "$S4/bronze/grid_india_psp/"
pipeline "$S4/bronze" "$S4/warehouse.duckdb"
step "AFTER: the copy is skipped by SHA-256 at bronze, so silver is unchanged"
show silver_count "$S4/warehouse.duckdb"; show bronze "$S4/warehouse.duckdb"

# ---------------------------------------------------------------------------------------------
banner "SCENARIO 5: BROKEN SAMPLE (SIMULATED: KL 05-Oct Energy Met = -5)"
S5="$WORK/s5"; clone "$S1" "$S5"
step "BEFORE: gold 2026-10-05, quarantine"
show gold "$S5/warehouse.duckdb" "date = '2026-10-05'"; show quarantine "$S5/warehouse.duckdb"
cp "$WORK/variants/05.10.26_NLDC_PSP_931_SIMULATED_BROKEN.xlsx" "$S5/bronze/grid_india_psp/"
pipeline "$S5/bronze" "$S5/warehouse.duckdb"
step "AFTER: KL row quarantined (negative_value); PB/MH identical numbers so no new version; gold unchanged"
show quarantine "$S5/warehouse.duckdb"
show gold "$S5/warehouse.duckdb" "date = '2026-10-05'"

# ---------------------------------------------------------------------------------------------
banner "SCENARIO 6: CORRUPT FILE (06-Oct daily truncated to 4 KB)"
S6="$WORK/s6"; fresh_bronze "$S6/bronze" "06.10.26"
cp "$WORK/variants/06.10.26_NLDC_PSP_293_CORRUPT.xls" "$S6/bronze/grid_india_psp/"
step "BEFORE: bronze holds 6 good dailies + 1 corrupt file"; ls "$S6/bronze/grid_india_psp/"
pipeline "$S6/bronze" "$S6/warehouse.duckdb"
step "AFTER: error logged, batch completed, 2026-10-06 is an explicit missing row, gold published"
show bronze "$S6/warehouse.duckdb"; show errors "$S6/warehouse.duckdb"
show gold "$S6/warehouse.duckdb" "date = '2026-10-06'"

printf '\n\nDemo complete. Workspace: %s (git-ignored; real bronze untouched)\n' "$WORK"
