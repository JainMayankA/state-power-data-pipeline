-- error: the silver version key (source, state_code, period_start, report_version) must be unique.
select state_code, period_start as date, any_value(source_file) as source_file,
       'duplicate version key: ' || source || '/' || report_version || ' x' || count(*) as detail
from {{ source('warehouse', 'silver_state_energy') }}
group by source, state_code, period_start, report_version
having count(*) > 1
