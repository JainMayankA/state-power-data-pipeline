"""Small read-only views used by demo/run_demo.sh to print BEFORE / AFTER states.

    python -m demo.show <view> <warehouse> [args]
views: gold [WHERE]  | checksum | versions STATE DATE | quarantine | bronze | errors | silver_count
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import pandas as pd


def _df(con, sql, params=None) -> str:
    try:
        df = con.execute(sql, params or []).df()
    except duckdb.CatalogException:
        return "(table not created yet)"
    with pd.option_context("display.width", 220, "display.max_columns", 20, "display.max_colwidth", 90):
        return df.to_string(index=False) if len(df) else "(no rows)"


def main() -> None:
    view, wh, *args = sys.argv[1:]
    if not Path(wh).exists():
        print("(warehouse does not exist yet)")
        return
    con = duckdb.connect(wh, read_only=True)
    try:
        if view == "gold":
            where = args[0] if args else "1=1"
            print(_df(con, f"""SELECT state_code, date::VARCHAR AS date, energy_supplied_mu AS met_mu,
                    energy_shortfall_mu AS short_mu, report_version, quality_status, source_file,
                    left(quality_notes, 80) AS quality_notes
                FROM gold_state_daily_energy WHERE {where} ORDER BY date, state_code"""))
        elif view == "checksum":
            print(_df(con, """SELECT count(*) AS gold_rows,
                    md5(string_agg(state_code || date || coalesce(energy_supplied_mu::VARCHAR, 'NULL')
                        || coalesce(energy_shortfall_mu::VARCHAR, 'NULL') || quality_status || coalesce(quality_notes, '')
                        || coalesce(source_file_id, ''), '|' ORDER BY state_code, date)) AS gold_checksum,
                    sum(energy_supplied_mu) AS total_met_mu
                FROM gold_state_daily_energy"""))
        elif view == "versions":
            print(_df(con, """SELECT s.state_code, s.period_start::VARCHAR AS date, s.report_version AS published_at,
                    s.energy_supplied_mu AS met_mu, s.source_file,
                    (g.report_version = s.report_version) AS used_in_gold
                FROM silver_state_energy s
                LEFT JOIN gold_state_daily_energy g ON g.state_code = s.state_code AND g.date = s.period_start
                WHERE s.source = 'grid_india_psp' AND s.state_code = ? AND s.period_start = CAST(? AS DATE)
                ORDER BY s.published_at""", args[:2]))
        elif view == "quarantine":
            print(_df(con, """SELECT check_name, state_code, period_start::VARCHAR AS date, energy_supplied_mu AS met_mu,
                    source_file, left(source_file_id, 12) AS source_file_id, reason FROM silver_quarantine"""))
        elif view == "bronze":
            print(_df(con, """SELECT file_name, status, left(source_file_id, 12) AS sha256, left(error_detail, 70) AS error
                FROM bronze_file_manifest
                WHERE run_id = (SELECT max(run_id) FROM bronze_file_manifest) ORDER BY file_name"""))
        elif view == "errors":
            print(_df(con, """SELECT boundary, check_name, severity, status, source_file, left(detail, 90) AS detail
                FROM quality_results
                WHERE run_id = (SELECT max(run_id) FROM quality_results) AND record_type = 'failure'
                ORDER BY boundary, check_name"""))
        elif view == "silver_count":
            print(_df(con, "SELECT source, count(*) AS silver_rows FROM silver_state_energy GROUP BY 1 ORDER BY 1"))
        else:
            raise SystemExit(f"unknown view {view}")
    finally:
        con.close()


if __name__ == "__main__":
    main()
