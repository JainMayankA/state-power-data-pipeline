-- error: a daily state value above max_plausible_daily_mu is almost surely a MW column read as MU.
select state_code, date, source_file,
       'value above {{ var("max_plausible_daily_mu") }} MU (MW column?): supplied=' || energy_supplied_mu
       || ' required=' || energy_required_mu as detail
from {{ source('warehouse', 'gold_staging') }}
where energy_supplied_mu > {{ var('max_plausible_daily_mu') }}
   or energy_required_mu > {{ var('max_plausible_daily_mu') }}
