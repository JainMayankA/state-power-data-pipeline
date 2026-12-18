-- error: energy values cannot be negative.
select state_code, date, source_file,
       'negative value: required=' || coalesce(energy_required_mu::varchar, 'NULL')
       || ' supplied=' || coalesce(energy_supplied_mu::varchar, 'NULL')
       || ' shortfall=' || coalesce(energy_shortfall_mu::varchar, 'NULL') as detail
from {{ source('warehouse', 'gold_staging') }}
where energy_required_mu < 0 or energy_supplied_mu < 0 or energy_shortfall_mu < 0
