import shutil

from demo import make_variants
from src import config, quality
from tests.conftest import SAMPLES, make_bronze, query, run_pipeline

GOLD_COLS = {"state_code", "date", "energy_required_mu", "energy_supplied_mu", "energy_shortfall_mu",
             "shortfall_pct", "source", "report_version", "source_file_id", "quality_status", "quality_notes",
             "cea_month_check", "updated_at", "required_is_derived", "published_at", "is_missing"}


def gold_rows(wh, where="1=1"):
    return query(wh, f"SELECT state_code, date::VARCHAR, energy_supplied_mu, quality_status "
                     f"FROM gold_state_daily_energy WHERE {where} ORDER BY 1, 2")


def test_baseline_publishes_21_rows_with_all_columns(baseline):
    s, wh = baseline["summary"], baseline["warehouse"]
    assert s["publish"] == "PUBLISHED" and s["files_new"] == 8 and s["files_errored"] == 0
    assert s["silver_written"] == 24 and s["quarantined"] == 0 and s["gold_rows"] == 21
    cols = {r[0] for r in query(wh, "SELECT column_name FROM information_schema.columns "
                                    "WHERE table_name = 'gold_state_daily_energy'")}
    assert GOLD_COLS <= cols
    assert query(wh, "SELECT count(*) FROM gold_state_daily_energy")[0][0] == 21


def test_cea_month_check_uses_calendar_denominator(baseline):
    rows = dict((r[0], r[1:]) for r in query(baseline["warehouse"],
                "SELECT state_code, days_in_month, days_with_data, dev_pct, status FROM cea_month_check"))
    assert rows["PB"] == (31, 7, 30.35, "warn")
    assert rows["MH"][3] == "pass" and rows["KL"][3] == "pass"
    assert abs(rows["MH"][2] - (-0.58)) < 0.01


def test_quality_annotation(baseline):
    wh = baseline["warehouse"]
    pb = query(wh, "SELECT DISTINCT quality_status, cea_month_check FROM gold_state_daily_energy WHERE state_code='PB'")
    assert pb == [("warning", "warn:+30.4%")]
    notes = query(wh, "SELECT quality_notes FROM gold_state_daily_energy WHERE state_code='PB' LIMIT 1")[0][0]
    assert "required derived as met + shortage" in notes and "cea_month_check warn: +30.4%" in notes
    assert {r[0] for r in query(wh, "SELECT quality_status FROM gold_state_daily_energy "
                                     "WHERE state_code IN ('MH','KL')")} == {"ok"}


def test_quality_results_summary_and_failure_rows(baseline):
    wh = baseline["warehouse"]
    summary = query(wh, "SELECT boundary, count(*) FROM quality_results WHERE record_type='summary' GROUP BY 1")
    assert {b for b, _ in summary} == {"bronze", "silver", "gold"}
    fails = query(wh, "SELECT check_name, state_code FROM quality_results WHERE record_type='failure'")
    assert ("cea_month_check_within_threshold", "PB") in fails


def test_missing_date_is_explicit_row(tmp_path):
    files = [f for f in sorted(p.name for p in SAMPLES.glob("*.xls")) if not f.startswith("04.10")]
    wh = tmp_path / "wh.duckdb"
    s = run_pipeline(make_bronze(tmp_path / "bronze", files), wh)
    assert s["publish"] == "PUBLISHED" and s["gold_rows"] == 21
    assert gold_rows(wh, "is_missing") == [(st, "2026-10-04", None, "missing") for st in ("KL", "MH", "PB")]
    assert query(wh, "SELECT DISTINCT days_with_data FROM cea_month_check") == [(6,)]


def test_idempotent_rerun(baseline, tmp_path):
    wh = tmp_path / "wh.duckdb"
    shutil.copyfile(baseline["warehouse"], wh)
    before = query(wh, "SELECT * FROM gold_state_daily_energy ORDER BY state_code, date")
    s = run_pipeline(baseline["bronze"], wh)
    assert s["files_skipped"] == 8 and s["files_new"] == 0 and s["silver_written"] == 0
    assert query(wh, "SELECT * FROM gold_state_daily_energy ORDER BY state_code, date") == before


def test_unit_sanity_error_blocks_publish_and_keeps_old_gold(baseline, tmp_path):
    wh = tmp_path / "wh.duckdb"
    shutil.copyfile(baseline["warehouse"], wh)
    before = gold_rows(wh)
    # A MW figure (30230) landing in the MU column, published later than the original.
    v = make_variants.write_variant(SAMPLES / "01.10.26_NLDC_PSP_834.xls",
                                    tmp_path / "v" / "01.10.26_NLDC_PSP_834_SIMULATED_MW.xlsx",
                                    state_name="Maharashtra", new_met=30230.0, report_date="03-Oct-2026")
    bronze = make_bronze(tmp_path / "bronze", extra=[v])
    s = run_pipeline(bronze, wh)
    assert s["publish"].startswith("BLOCKED")
    assert gold_rows(wh) == before
    assert query(wh, "SELECT count(*) FROM gold_staging WHERE energy_supplied_mu = 30230")[0][0] == 1


def test_fail_closed_when_dbt_missing(baseline, tmp_path, monkeypatch):
    wh = tmp_path / "wh.duckdb"
    shutil.copyfile(baseline["warehouse"], wh)
    before = gold_rows(wh)
    monkeypatch.setattr(config, "DBT_EXECUTABLE", str(tmp_path / "no-such-dbt"))
    s = run_pipeline(baseline["bronze"], wh)
    assert s["publish"].startswith("BLOCKED")
    assert gold_rows(wh) == before
    assert query(wh, "SELECT count(*) FROM quality_results WHERE check_name='dbt_test_execution'")[0][0] == 1


def test_simulated_revision_and_late_older_version(tmp_path):
    rev = make_variants.simulated_revision(tmp_path / "v")
    # Revision first, original afterwards: gold must keep the revision (latest published_at).
    wh = tmp_path / "wh.duckdb"
    files_wo_04 = [f for f in sorted(p.name for p in SAMPLES.glob("*.xls")) if not f.startswith("04.10")]
    s1 = run_pipeline(make_bronze(tmp_path / "b1", files_wo_04, extra=[rev]), wh)
    assert s1["files_errored"] == 0
    s2 = run_pipeline(make_bronze(tmp_path / "b2"), wh)
    assert s2["publish"] == "PUBLISHED"
    assert gold_rows(wh, "state_code='MH' AND date='2026-10-04'") == [("MH", "2026-10-04", 640.9, "ok")]
    assert query(wh, "SELECT count(*) FROM silver_state_energy WHERE state_code='MH' "
                     "AND period_start='2026-10-04'")[0][0] == 2
    notes = query(wh, "SELECT quality_notes FROM gold_state_daily_energy WHERE state_code='MH' AND date='2026-10-04'")
    assert "SIMULATED REVISION" in notes[0][0]


def test_broken_sample_quarantined_gold_unchanged(baseline, tmp_path):
    wh = tmp_path / "wh.duckdb"
    shutil.copyfile(baseline["warehouse"], wh)
    before = gold_rows(wh)
    bad = make_variants.broken_sample(tmp_path / "v")
    s = run_pipeline(make_bronze(tmp_path / "bronze", extra=[bad]), wh)
    assert s["quarantined"] == 1 and s["silver_no_new_version"] == 2 and s["publish"] == "PUBLISHED"
    assert query(wh, "SELECT check_name, state_code, source_file FROM silver_quarantine") == [
        ("negative_value", "KL", bad.name)]
    assert gold_rows(wh) == before


def test_quality_module_check_lists():
    assert set(quality.SILVER_CHECKS) >= {"negative_value", "duplicate_state_in_file", "balance_mismatch"}
