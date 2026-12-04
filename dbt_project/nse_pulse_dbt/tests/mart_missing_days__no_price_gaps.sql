{{ config(severity='warn') }}

select *
from {{ ref('mart_missing_days') }}
