with prices as (
    select ticker_symbol, asset_class, trade_date
    from {{ ref('stg_raw_nse__daily_prices') }}
),

recent_prices as (
    select *
    from prices
    where trade_date >= (select max(trade_date) from prices) - interval 30 day
),

class_dates as (
    select distinct asset_class, trade_date
    from recent_prices
),

tickers as (
    select distinct ticker_symbol, asset_class
    from prices
)

select tickers.ticker_symbol as ticker_symbol, class_dates.trade_date as missing_date
from tickers
inner join class_dates on tickers.asset_class = class_dates.asset_class
left anti join recent_prices as actual
    on tickers.ticker_symbol = actual.ticker_symbol
    and tickers.asset_class = actual.asset_class
    and class_dates.trade_date = actual.trade_date
