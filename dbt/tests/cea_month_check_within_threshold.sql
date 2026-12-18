{{ config(severity='warn') }}
-- warn: Grid-India sum differs from prorated CEA monthly supplied by more than cea_month_dev_pct.
select state_code, cast(null as date) as date,
       'grid ' || grid_sum_supplied_mu || ' MU over ' || days_with_data || ' days vs prorated CEA '
       || prorated_cea_supplied_mu || ' MU (' || days_with_data || '/' || days_in_month || ' x ' || cea_supplied_mu
       || ', ' || cea_report_version || '): ' || dev_pct || '% > {{ var("cea_month_dev_pct") }}%' as detail
from {{ source('warehouse', 'cea_month_check') }}
where abs(dev_pct) > {{ var('cea_month_dev_pct') }}
