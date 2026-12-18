from datetime import date

import pytest

from demo import make_variants
from src import parse_grid_india_psp as g
from src.models import ParseError
from tests.conftest import GRID_FILES, SAMPLES

# Raw cell values (not Excel's 1-dp display): PB 268.43, MH 634.6, KL 98.86.
GROUND_TRUTH_0110 = {"PB": (268.43, 0.0), "MH": (634.6, 0.0), "KL": (98.86, 0.0)}

EXPECTED_MET = {
    date(2026, 10, 1): {"PB": 268.43, "MH": 634.6, "KL": 98.86},
    date(2026, 10, 2): {"PB": 266.08, "MH": 634.9, "KL": 92.54},
    date(2026, 10, 3): {"PB": 273.01, "MH": 647.3, "KL": 96.76},
    date(2026, 10, 4): {"PB": 270.65, "MH": 630.9, "KL": 86.44},
    date(2026, 10, 5): {"PB": 271.28, "MH": 662.0, "KL": 91.80},
    date(2026, 10, 6): {"PB": 267.75, "MH": 662.3, "KL": 92.06},
    date(2026, 10, 7): {"PB": 258.67, "MH": 673.0, "KL": 94.50},
}


def test_ground_truth_01_oct():
    f = g.parse(SAMPLES / "01.10.26_NLDC_PSP_834.xls")
    assert f.period_start == date(2026, 10, 1)
    assert f.published_at == date(2026, 10, 2)
    got = {r.state_code: (r.energy_supplied_mu, r.energy_shortfall_mu) for r in f.records}
    assert got == GROUND_TRUTH_0110
    for r in f.records:
        assert r.required_is_derived
        assert r.energy_required_mu == pytest.approx(r.energy_supplied_mu + r.energy_shortfall_mu)


@pytest.mark.parametrize("name", GRID_FILES)
def test_all_seven_days(name):
    f = g.parse(SAMPLES / name)
    assert {r.state_code for r in f.records} == {"PB", "MH", "KL"}
    assert len(f.records) == 3
    assert {r.state_code: r.energy_supplied_mu for r in f.records} == EXPECTED_MET[f.period_start]
    assert (f.published_at - f.period_start).days == 1


def test_section_c_found_by_label_despite_row_shift():
    rows = {}
    for name in ("01.10.26_NLDC_PSP_834.xls", "02.10.26_NLDC_PSP_491.xls"):
        lay = g.locate_layout(g.read_sheet(SAMPLES / name))
        rows[name] = lay["first_row"]
        assert (lay["state_col"], lay["met_col"], lay["short_col"]) == (1, 4, 8)
    assert len(set(rows.values())) == 2, "the two files place Section C on different rows"


def test_published_at_rule_accepts_later_reissue(tmp_path):
    # SIMULATED REVISION: event 04-Oct, Date of Reporting 06-Oct (+2 days) must pass.
    p = make_variants.simulated_revision(tmp_path)
    f = g.parse(p)
    assert f.published_at == date(2026, 10, 6) and f.is_simulated
    assert {r.state_code: r.energy_supplied_mu for r in f.records}["MH"] == 640.9


def test_published_at_rule_rejects_same_day(tmp_path):
    p = make_variants.write_variant(SAMPLES / "04.10.26_NLDC_PSP_696.xls", tmp_path / "04.10.26_NLDC_PSP_696_X.xlsx",
                                    report_date="04-Oct-2026")
    with pytest.raises(ParseError, match="earlier than event_date"):
        g.parse(p)


@pytest.mark.parametrize("name,expected", [
    ("04.10.26_NLDC_PSP_696.xls", (date(2026, 10, 4), False)),
    ("04.10.26_NLDC_PSP_696_SIMULATED_REVISION.xlsx", (date(2026, 10, 4), True)),
    ("01.10.26_NLDC_PSP_834_COPY.xls", (date(2026, 10, 1), False)),
])
def test_filename_regex(name, expected):
    assert g.parse_filename(name) == expected


def test_filename_regex_rejects_other_names():
    with pytest.raises(ParseError):
        g.parse_filename("PSP_report.xls")


def test_corrupt_file_raises_parse_error(tmp_path):
    with pytest.raises(ParseError):
        g.parse(make_variants.corrupt(tmp_path))
