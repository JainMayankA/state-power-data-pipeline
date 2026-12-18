-- Example analytical queries over the PUBLISHED gold layer.
-- Each block starts with "-- name: <id>"; src/analysis.py runs them and prints the
-- limitations for each result next to the numbers.

-- name: worst_shortfall
-- (a) Worst shortfall % by state and day: the 5 worst rows over the window.
SELECT state_code, date, energy_required_mu, energy_supplied_mu, energy_shortfall_mu,
       shortfall_pct, quality_status
FROM gold_state_daily_energy
WHERE NOT is_missing
ORDER BY shortfall_pct DESC, energy_shortfall_mu DESC, state_code, date
LIMIT 5;

-- name: daily_supplied
-- (b) Daily energy supplied (MU) per state: one column per state, one row per day.
PIVOT (SELECT date, state_code, energy_supplied_mu FROM gold_state_daily_energy)
ON state_code USING any_value(energy_supplied_mu)
ORDER BY date;

-- name: grid_vs_cea
-- (c) Grid-India window sum vs CEA monthly figure prorated by calendar days.
SELECT state_code, month_start, days_with_data, days_in_month,
       grid_sum_supplied_mu, cea_supplied_mu, prorated_cea_supplied_mu, dev_pct,
       grid_sum_required_mu, prorated_cea_required_mu, dev_pct_required,
       cea_report_version, status
FROM cea_month_check
ORDER BY state_code, month_start;

-- name: coverage
-- (d) Data coverage per state: present / derived / missing / flagged.
SELECT state_code,
       count(*)                                          AS days_in_window,
       count(*) FILTER (WHERE NOT is_missing)            AS days_present,
       count(*) FILTER (WHERE required_is_derived)       AS days_required_derived,
       count(*) FILTER (WHERE is_missing)                AS days_missing,
       count(*) FILTER (WHERE quality_status = 'warning') AS days_flagged,
       count(*) FILTER (WHERE is_simulated)              AS days_simulated
FROM gold_state_daily_energy
GROUP BY state_code
ORDER BY state_code;

-- name: version_history
-- (e) Every silver version of one state-day, ordered by published_at; marks the one gold uses.
SELECT s.state_code, s.period_start AS date, s.report_version, s.published_at,
       s.energy_supplied_mu, s.energy_shortfall_mu, s.energy_required_mu,
       s.source_file, s.ingested_at,
       (g.source_file_id = s.source_file_id AND g.report_version = s.report_version) AS used_in_gold
FROM silver_state_energy s
LEFT JOIN gold_state_daily_energy g ON g.state_code = s.state_code AND g.date = s.period_start
WHERE s.source = 'grid_india_psp' AND s.state_code = $state_code AND s.period_start = CAST($event_date AS DATE)
ORDER BY s.published_at;
