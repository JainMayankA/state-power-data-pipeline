-- error: only configured TARGET_STATES may appear (var state_codes from src/config.py).
select state_code, date, 'unexpected state_code ' || coalesce(state_code, 'NULL') as detail
from {{ source('warehouse', 'gold_staging') }}
where state_code is null
   or state_code not in ({% for s in var('state_codes') %}'{{ s }}'{% if not loop.last %}, {% endif %}{% endfor %})
