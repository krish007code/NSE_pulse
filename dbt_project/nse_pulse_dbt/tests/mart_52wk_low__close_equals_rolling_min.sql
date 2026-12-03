-- Recompute each reported low against the prior 251 observations and the current close.
with recomputed as (
    select
        ticker_symbol,
        trade_date,
        close_price,
        min(close_price) over (
            partition by ticker_symbol
            order by trade_date
            rows between 251 preceding and current row
        ) as expected_52wk_low
    from {{ ref('stg_raw_nse__daily_prices') }}
)
select
    m.ticker_symbol,
    m.trade_date,
    m.close_price,
    r.expected_52wk_low
from {{ ref('mart_52wk_low') }} m
join recomputed r
    on r.ticker_symbol = m.ticker_symbol
    and r.trade_date = m.trade_date
where m.close_price != r.expected_52wk_low
