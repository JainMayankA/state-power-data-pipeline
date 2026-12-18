from src import analysis


def test_all_outputs_have_rows_and_limitations(baseline):
    res = analysis.results(baseline["warehouse"])
    assert set(res) == {"worst_shortfall", "daily_supplied", "grid_vs_cea", "coverage", "version_history"}
    for name, df in res.items():
        assert len(df) > 0, name
        text = analysis.render(name, df)
        assert "Limitations:" in text and analysis.LIMITATIONS[name][0] in text


def test_worst_shortfall_is_punjab_6_oct(baseline):
    top = analysis.results(baseline["warehouse"])["worst_shortfall"].iloc[0]
    assert top["state_code"] == "PB" and str(top["date"])[:10] == "2026-10-06"
    assert abs(top["shortfall_pct"] - 3.915) < 0.001


def test_cea_hypothesis_language():
    assert any("Hypothesis, not a finding" in line for line in analysis.LIMITATIONS["grid_vs_cea"])
