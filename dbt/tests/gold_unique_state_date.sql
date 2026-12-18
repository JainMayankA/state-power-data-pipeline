-- error: exactly one gold row per (state_code, date).
select state_code, date, 'rows for this state/date: ' || count(*) as detail
from {{ source('warehouse', 'gold_staging') }}
group by state_code, date
having count(*) > 1
