from datetime import date

from src import parse_cea_psp as c
from tests.conftest import CEA_FILE, SAMPLES


def test_month_values_for_target_states():
    f = c.parse(SAMPLES / CEA_FILE)
    got = {r.state_code: (r.energy_required_mu, r.energy_supplied_mu, r.energy_shortfall_mu) for r in f.records}
    assert got == {"PB": (6404, 6373, 31), "MH": (20272, 20245, 27), "KL": (2888, 2884, 4)}
    assert all(r.period_type == "month" and r.period_start == date(2026, 10, 1) for r in f.records)


def test_keralam_alias():
    f = c.parse(SAMPLES / CEA_FILE)
    assert {r.state_code: r.state_label for r in f.records}["KL"] == "Keralam"


def test_version_read_from_title():
    assert c.parse(SAMPLES / CEA_FILE).report_version == "revised"
    text = ("Energy Power Supply Position Report (Provisional)\n/ November,2026 x\n"
            "पर्ं ाब / Punjab 5,000 4,990 10 0.2 63,234 62,862 372 0.6")
    f = c.parse_text(text, "synthetic.pdf")
    assert f.report_version == "provisional" and f.period_start == date(2026, 11, 1)
    assert f.records[0].energy_required_mu == 5000


def test_number_cleaning():
    assert c.to_number("1,60,532") == 160532
    assert c.to_number("1,62,220") == 162220
    assert c.to_number("-") is None
    assert c.to_number("") is None
    assert c.to_number(None) is None


def test_dash_becomes_null_in_row():
    text = "Energy Power Supply Position Report (Revised)\n/ October,2026\n/ Kerala 2,888 2,884 - - 20,017 19,927 90 0.4"
    r = c.parse_text(text, "synthetic.pdf").records[0]
    assert r.energy_shortfall_mu is None and r.energy_supplied_mu == 2884
