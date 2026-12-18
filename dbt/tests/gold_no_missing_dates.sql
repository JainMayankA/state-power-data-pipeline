{{ config(severity='warn') }}
-- warn: a (state, date) has no valid Grid-India file. Gold still publishes with an explicit missing row.
select state_code, date, 'no Grid-India data for this state/date' as detail
from {{ source('warehouse', 'gold_staging') }}
where is_missing
