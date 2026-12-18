-- error: for derived rows, required must equal supplied + shortfall.
select state_code, date, source_file,
       'required ' || energy_required_mu || ' != supplied + shortfall ' || (energy_supplied_mu + energy_shortfall_mu) as detail
from {{ source('warehouse', 'gold_staging') }}
where required_is_derived
  and abs(energy_required_mu - (energy_supplied_mu + energy_shortfall_mu)) > 0.001
