from datetime import date

import duckdb
import pytest

from src import config, silver
from src.models import EnergyRecord, ParsedFile


def rec(state="MH", met=630.9, short=0.0, published=date(2026, 10, 5), event=date(2026, 10, 4),
        source=config.SOURCE_GRID_INDIA, required=None, file="f.xls"):
    if source == config.SOURCE_CEA:
        return EnergyRecord(source=source, state_code=state, state_label=state, period_type="month",
                            period_start=event.replace(day=1), report_version="revised", energy_required_mu=required,
                            energy_supplied_mu=met, energy_shortfall_mu=short, source_file=file)
    return EnergyRecord(source=source, state_code=state, state_label=state, period_type="day", period_start=event,
                        report_version=published.isoformat(), published_at=published, energy_supplied_mu=met,
                        energy_shortfall_mu=short, energy_required_mu=None if met is None else met + short,
                        required_is_derived=True, source_file=file)


def pf(records, file="f.xls"):
    r0 = records[0]
    return ParsedFile(source=r0.source, source_file=file, period_start=r0.period_start, published_at=r0.published_at,
                      report_version=r0.report_version, records=records)


@pytest.fixture
def con():
    c = duckdb.connect()
    silver.ensure(c)
    yield c
    c.close()


def versions(con, state="MH", event=date(2026, 10, 4)):
    return con.execute("SELECT report_version, energy_supplied_mu FROM silver_state_energy "
                       "WHERE state_code=? AND period_start=? ORDER BY published_at", [state, event]).fetchall()


def quarantine(con):
    return con.execute("SELECT check_name, state_code, source_file_id FROM silver_quarantine").fetchall()


def test_duplicate_state_in_file_goes_to_quarantine(con):
    st = silver.load(con, pf([rec("PB"), rec("MH"), rec("MH", met=631.0)]), "sha-dup", "run1")
    assert st.quarantined == 2 and st.written == 1
    assert quarantine(con) == [("duplicate_state_in_file", "MH", "sha-dup")] * 2
    assert versions(con) == []


def test_negative_value_goes_to_quarantine(con):
    st = silver.load(con, pf([rec("KL", met=-5.0)]), "sha-neg", "run1")
    assert st.quarantined == 1
    assert quarantine(con) == [("negative_value", "KL", "sha-neg")]
    assert versions(con, "KL") == []


def test_cea_balance_mismatch_goes_to_quarantine(con):
    good = rec("PB", met=6373, short=31, required=6404, source=config.SOURCE_CEA)
    bad = rec("MH", met=20245, short=27, required=20300, source=config.SOURCE_CEA)
    st = silver.load(con, pf([good, bad]), "sha-cea", "run1")
    assert st.written == 1 and quarantine(con) == [("balance_mismatch", "MH", "sha-cea")]


def test_content_dedup_same_numbers_no_new_version(con):
    silver.load(con, pf([rec()]), "sha-a", "run1")
    # Same numbers re-issued later (different bytes, later published_at): no new version.
    st = silver.load(con, pf([rec(published=date(2026, 10, 7))]), "sha-b", "run2")
    assert st.no_new_version == 1 and st.written == 0
    assert versions(con) == [("2026-10-05", 630.9)]


def test_versions_ordered_by_published_at(con):
    silver.load(con, pf([rec(met=630.9, published=date(2026, 10, 5))]), "sha-a", "run1")
    silver.load(con, pf([rec(met=640.9, published=date(2026, 10, 6))]), "sha-b", "run2")
    assert versions(con) == [("2026-10-05", 630.9), ("2026-10-06", 640.9)]


def test_late_older_version_is_kept_but_not_latest(con):
    # Revision arrives first, the original (older published_at) arrives later.
    silver.load(con, pf([rec(met=640.9, published=date(2026, 10, 6))]), "sha-rev", "run1")
    st = silver.load(con, pf([rec(met=630.9, published=date(2026, 10, 5))]), "sha-orig", "run2")
    assert st.written == 1
    latest = con.execute("SELECT energy_supplied_mu FROM silver_state_energy WHERE state_code='MH' "
                         "ORDER BY published_at DESC LIMIT 1").fetchone()[0]
    assert latest == 640.9
