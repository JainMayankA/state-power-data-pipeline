{{ config(severity='warn') }}
-- warn (optional check): supplied within +/- plausible_range_pct of the state's median over the window.
with m as (
    select state_code, median(energy_supplied_mu) as med
    from {{ source('warehouse', 'gold_staging') }}
    where not is_missing
    group by state_code
)
select g.state_code, g.date, g.source_file,
       'supplied ' || g.energy_supplied_mu || ' is ' || round(100.0 * (g.energy_supplied_mu / m.med - 1), 1)
       || '% from window median ' || m.med || ' (limit {{ var("plausible_range_pct") }}%)' as detail
from {{ source('warehouse', 'gold_staging') }} g
join m using (state_code)
where not g.is_missing
  and abs(g.energy_supplied_mu / m.med - 1) * 100 > {{ var('plausible_range_pct') }}
