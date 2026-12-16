# NSE Pulse

NSE Pulse is an Airflow-orchestrated market data pipeline for NIFTY 50 equities, commodity futures, and crypto. It stores daily prices as Parquet in MinIO, loads ClickHouse, builds 22 dbt marts, and serves three Metabase dashboards for market performance, risk, and data quality. A separate Bluesky workflow adds ticker-level sentiment.

[Architecture](#system-architecture) · [Dashboards](#dashboards) · [Run locally](#run-locally) · [dbt lineage](https://krish007code.github.io/NSE_pulse/)

## System architecture

```mermaid
flowchart LR
    subgraph Daily["Daily Airflow DAG · nse_pipeline"]
        direction TB
        Upload["upload · fetch prices and write Parquet"] -->|"MinIO object name"| Load["load · ingest that object"]
        Load --> Run["dbt_run · staging, intermediate and marts"]
        Run --> Test["dbt_test · data quality checks"]
    end

    Prices["yfinance · daily OHLCV"] --> Upload
    Upload --> Objects[("MinIO · Parquet")]
    Objects --> Load
    Load --> Raw[("ClickHouse · raw tables")]
    Raw --> Run
    Run --> Marts[("ClickHouse · 22 dbt marts")]
    Marts --> BI["Metabase · market, risk and health"]

    subgraph Social["Separate Bluesky workflow"]
        direction TB
        Bluesky["Bluesky · ticker mentions"] --> Posts["Archive raw posts in MinIO"]
        Posts --> Vader["VADER · score posts"]
        Vader --> Scored["Store scored Parquet in MinIO"]
    end
    Scored -->|"Separate sentiment load"| Raw
```

The daily DAG runs `upload → load → dbt_run → dbt_test`. Each task allows two retries with five minutes between attempts. The upload task passes the exact Parquet object name to the loader. Postgres stores Airflow metadata.

[Editable dashboard plan in Excalidraw](assets/metabase-dashboard-plan.excalidraw) · [Airflow DAG source](dags/nse_pipeline.py)

## Dashboards

These are static Metabase exports from December 4, 2026. Each export includes the KPI cards, chart filters, and detail views captured in that session.

### Pipeline Health

**Can I trust the data I’m about to use?** See how fresh prices are, how far back each ticker's history goes, which dates are missing, and which observations reported zero volume. The ticker filter helps trace a coverage issue to individual dates.

In the captured run, all four Airflow tasks succeeded. dbt recorded **153 passes, one warning, and zero errors**. The warning surfaced five missing price observations across the 83-ticker universe.

[![Pipeline Health dashboard preview with freshness, missing dates, ticker coverage, and detail tables](assets/dashboard-previews/pipeline-health.webp)](assets/Metabase%20-%20Pipeline%20Health.pdf)

[Full Pipeline Health export](assets/Metabase%20-%20Pipeline%20Health.pdf) · [Missing-date model](dbt_project/nse_pulse_dbt/models/marts/data_quality/mart_missing_days.sql)

### Market Overview

**Which asset classes gained, and how broad were the gains?** Compare the growth of one unit across asset classes, track the share of tickers rising each day, and see which tickers led or lagged year to date. The date filter applies to trend charts. Monthly bars average the available daily returns, so the latest month can be partial.

[![Market Overview dashboard preview with two KPI cards and indexed asset-class performance](assets/dashboard-previews/market-overview.webp)](assets/Metabase%20-%20Market%20Overview-2.pdf)

[Full Market Overview export](assets/Metabase%20-%20Market%20Overview-2.pdf) · [Asset-class index model](dbt_project/nse_pulse_dbt/models/marts/portfolio/mart_asset_class_index.sql)

### Risk and Signals

**Which tickers earned more for the risk they took, and what changed recently?** Compare average daily return against volatility, rank drawdowns, then select a ticker to inspect rolling 30-day volatility, its moving averages, and recent crossovers.

[![Risk and Signals dashboard preview with risk KPIs and an asset-class-colored return-versus-volatility scatter plot](assets/dashboard-previews/risk-and-signals.webp)](assets/Metabase%20-%20Risk%20and%20Signals.pdf)

[Full Risk and Signals export](assets/Metabase%20-%20Risk%20and%20Signals.pdf) · [Return-to-risk model](dbt_project/nse_pulse_dbt/models/marts/volatility/mart_return_to_risk_ratio.sql)

## Engineering highlights

- **Replayable ingestion.** MinIO retains Parquet objects independently of ClickHouse. The historical loader can re-read an archived price file, and the daily loader receives the object produced by its own Airflow run.
- **Deduplication before background merges.** ClickHouse raw tables use `ReplacingMergeTree`. The staging models read those tables with `FINAL` so duplicate sort keys are resolved even when background merges have yet to finish.
- **Coverage checks adapted to the asset class.** The missing-day mart compares each ticker with dates observed for its own asset class in the latest 30-day window. A warning-level test surfaces the gaps while letting the pipeline finish. A date missing across an entire asset class requires a separate calendar check.
- **Independent sentiment processing.** The Bluesky workflow archives raw posts, applies VADER, and produces a daily mart with sentiment, post counts, and engagement per ticker. It runs separately from the scheduled price pipeline.
- **Business-rule checks in dbt.** Tests cover model grain, valid ranges, and consistency between marts. The portfolio tests check that a pair cannot appear in both the correlated and inverse outputs.

The dbt project has **30 models** (2 staging, 6 intermediate, and 22 marts) and **28 standalone analyses**. The marts cover returns, risk, technical signals, portfolio comparisons, sentiment, and data quality. Browse the [model SQL](dbt_project/nse_pulse_dbt/models), [analyses](dbt_project/nse_pulse_dbt/analyses), and [published lineage](https://krish007code.github.io/NSE_pulse/).

## Run locally

Requires Docker with Compose. The containers use Python 3.12 and Airflow 2.9.2.

### 1. Configure and start the stack

```bash
git clone https://github.com/krish007code/NSE_pulse.git
cd NSE_pulse
cp .env.example .env
python3 -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
```

Set `FERNET_KEY` to the generated value, fill in your own credentials, and set `CLICKHOUSE_DB=nse_pulse_db` to match the default dbt source and loader configuration. The full dbt project expects both price and sentiment source tables, so configure the Bluesky credentials for the initial sentiment load.

```bash
docker compose up -d --build
docker compose ps
```

| Service | Default address |
| --- | --- |
| Airflow | [localhost:8080](http://localhost:8080) |
| Metabase | [localhost:3000](http://localhost:3000) |
| MinIO console | [localhost:9001](http://localhost:9001) |
| ClickHouse HTTP | `localhost:8123` |

### 2. Seed both sources and run the pipeline

Run the initial price backfill so return, risk, and moving-average models have enough history. The historical fetch requests five years from yfinance.

```bash
docker compose exec -w /opt/airflow/scripts scheduler python -c 'from upload_minio import one_time; one_time()'
docker compose exec -w /opt/airflow/scripts scheduler python -c 'from load_clickhouse import once; once()'
```

Initialize the sentiment source with the historical Bluesky upload, scorer, and loader. Run them together on the same UTC day because they use date-stamped object names.

```bash
docker compose exec -w /opt/airflow/scripts scheduler python -c 'from upload_minio import bluesky_one_time; from sentiment_score import once; from load_clickhouse import bluesky_once; bluesky_one_time(); once(); bluesky_once()'
```

Trigger the daily price pipeline and follow it in Airflow.

```bash
docker compose exec scheduler airflow dags unpause nse_pipeline
docker compose exec scheduler airflow dags trigger nse_pipeline
```

Use the standalone dbt container to rebuild or test independently.

```bash
docker compose exec -w /dbt/nse_pulse_dbt dbt dbt run --profiles-dir .
docker compose exec -w /dbt/nse_pulse_dbt dbt dbt test --profiles-dir .
```

### 3. Connect Metabase

Finish Metabase setup and add the ClickHouse database using host `clickhouse`, HTTP port `8123`, and the credentials from `.env`. The dbt profile writes models under `nse_pulse` and its custom schemas. Use the dashboard exports and the [editable dashboard plan](assets/metabase-dashboard-plan.excalidraw) to recreate the cards in your local Metabase instance.

### Troubleshoot host ports

The optional host port checker uses `psutil`, `rich`, and `python-dotenv`.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install psutil rich python-dotenv
.venv/bin/python scripts/check_ports.py
```

If a port is in use, identify the process before stopping it or choose another published port in `.env`. For MinIO's API and ClickHouse HTTP, the scripts also expect the internal Compose ports shown in the service configuration.

## Repository map

| Path | Contents |
| --- | --- |
| [`dags/`](dags) | Airflow orchestration |
| [`scripts/`](scripts) | Market and Bluesky ingestion, VADER scoring, and warehouse loaders |
| [`dbt_project/nse_pulse_dbt/`](dbt_project/nse_pulse_dbt) | Models, tests, and standalone SQL analyses |
| [`assets/`](assets) | Dashboard exports, previews, and the editable Excalidraw plan |
| [`docs/`](docs) | Generated dbt documentation for GitHub Pages |
| [`config.ini`](config.ini) | Ticker universe and storage settings |

Built by **Kavyansh** as part of work supervised by [Dr. Ankit Dwivedi](https://www.linkedin.com/in/ankit-dwivedi-a61312132/) at BML Munjal University. [GitHub profile](https://github.com/krish007code)
