-- error: quality_status vocabulary is fixed.
select state_code, date, 'quality_status=' || coalesce(quality_status, 'NULL') as detail
from {{ source('warehouse', 'gold_staging') }}
where quality_status is null or quality_status not in ('ok', 'warning', 'missing')
