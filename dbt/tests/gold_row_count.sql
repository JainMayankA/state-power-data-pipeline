-- error: gold must hold exactly len(TARGET_STATES) x days(DATE_WINDOW) rows (missing dates are explicit rows).
select cast(null as varchar) as state_code, cast(null as date) as date,
       'rows=' || count(*) || ' expected={{ var("expected_rows") }}' as detail
from {{ source('warehouse', 'gold_staging') }}
having count(*) != {{ var('expected_rows') }}
