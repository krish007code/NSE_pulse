# NSE Pulse

> A multi-asset market intelligence pipeline — NIFTY 50 equities, gold/silver, and crypto —
> with Bluesky sentiment and 22 dbt marts for market analytics and data quality.

[![Python](https://img.shields.io/badge/Python-3.12-blue)]()
[![Airflow](https://img.shields.io/badge/Airflow-2.9.2-red)]()
[![dbt](https://img.shields.io/badge/dbt-30%20models-orange)]()
[![ClickHouse](https://img.shields.io/badge/ClickHouse-warehouse-yellow)]()


---

## What this does

- Ingests daily price data via **yfinance** across multiple asset classes — NIFTY 50 equities, gold/silver, and crypto.
- Pulls posts from **Bluesky** (chosen after X/Twitter and Reddit API access proved gated) mentioning tracked tickers.
- Scores each post with **VADER** sentiment analysis and lands it in a bronze layer on **MinIO**.
- Loads bronze data into **ClickHouse**, then builds a **30-model dbt project** — staging → intermediate → marts — covering technicals, volatility, returns, portfolio/relative-value analytics, and data-quality checks, plus a daily sentiment index per ticker.
- The daily Airflow DAG fetches market prices, uploads them to MinIO, loads ClickHouse, and runs dbt models and tests. Bluesky ingestion runs separately.

---

## Why this stack

Each piece was picked for a reason, not just to pad a resume:

- **Airflow** schedules the daily price upload and starts the ClickHouse load after the upload succeeds.
- **yfinance** — free, reliable OHLC source across equities, commodities, and crypto, no paid API key needed to get the project running.
- **Bluesky** — the only major microblogging platform with an open, unrestricted API left after X and Reddit gated theirs; the sentiment layer needed *some* live social feed.
- **VADER** — a lightweight, rule-based sentiment scorer built specifically for short, informal social text. No GPU, no training data, no model drift to manage — appropriate for a data-engineering pipeline where sentiment scoring is one stage, not the focus of the project.
- **MinIO** — S3-compatible object storage for the bronze (raw) layer, so ingestion is decoupled from the warehouse and replayable if downstream models change.
- **ClickHouse** — columnar OLAP store built for fast time-series aggregation; also used here via `ReplacingMergeTree` for engine-level deduplication (see the dbt section below for a real bug this surfaced).
- **dbt** — turns raw bronze data into 30 tested, documented staging/intermediate/mart models instead of ad-hoc SQL scripts.
- **uv** — fast, reproducible Python dependency management for the ingestion/scoring scripts.

---

## Architecture

```
yfinance (multi-asset OHLC) ─────┐
                                  ▼
Bluesky posts ──► VADER scoring ──► MinIO (bronze)
                                  │
                                  ▼
                    ClickHouse (ReplacingMergeTree)
                                  │
                                  ▼
        dbt: staging → intermediate → marts (22 marts, 30 models total)
                                  │
                                  ▼
                         Metabase dashboards
```

The `nse_pipeline` DAG runs `upload → load → dbt_run → dbt_test`. Each task retries twice with five minutes between attempts.

---

## dbt Model Layer

The project builds 30 models: 2 staging views, 6 intermediate models, and 22 marts. Another 28 SQL queries live in `analyses/`.

| Theme | Marts | Business question |
|---|---:|---|
| Returns | 4 | How have tickers and asset classes performed over time? |
| Risk | 4 | How volatile are returns, and how large are the drawdowns? |
| Technical | 5 | Which tickers crossed their moving averages or reached a 52-week extreme? |
| Portfolio | 4 | How broad is a market move, and which tickers tend to move together or in opposite directions? |
| Sentiment | 1 | How does daily Bluesky sentiment vary by ticker? |
| Data quality | 4 | Which tickers have stale prices, missing observations, or zero volume? |

[Live dbt docs and lineage graph](https://krish007code.github.io/NSE_pulse/)

### The test suite caught real bugs

Writing the test suite wasn't a formality — it surfaced production bugs that had been shipping silently:

- **`mart_52wk_low`** was using `MAX(close_price)` in its rolling window instead of `MIN`, so it was silently producing 52-week-*high* events under a 52-week-*low* name.
- **`mart_daily_sentiment`** was grouping by the raw source column `ticker` instead of the renamed CTE column `ticker_symbol` — a silent column resolution that would have broken without warning on any upstream schema change.
- **`mart_drawdown_recovery`** and **`mart_worst_day_recovery`** were returning `1970-01-01` instead of NULL for tickers that had never recovered, because ClickHouse's `minIf()` emits its type default rather than NULL when no row matches.
- **106,067 duplicate rows** in the `ohlcv` source table (and 305 duplicate Bluesky posts) were traced to ClickHouse's `ReplacingMergeTree` engine not yet having compacted its background parts — the tables were already designed correctly with the right `ORDER BY` keys, but dbt was reading unmerged parts between Airflow runs. Fixed with `OPTIMIZE TABLE ... FINAL` plus `FINAL` on both staging source reads, so future loads stay correct regardless of merge timing.

Generic schema tests and singular SQL tests are defined in `models/**/*.yml` and `tests/`.

---

## Tech Stack

| Layer           | Tool                          |
| --------------- | ----------------------------- |
| Orchestration   | Apache Airflow 2.9.2          |
| Price ingestion | yfinance                      |
| Social ingestion| Bluesky API                   |
| Sentiment       | VADER                         |
| Package mgmt    | uv                            |
| Storage         | MinIO (bronze), ClickHouse    |
| Modeling        | dbt Core (22 marts, 30 models total)|
| Infra           | Docker / Docker Compose       |

---

## Project Structure

```
├── Assets/          # Excalidraw architecture and design diagrams
├── dags/            # Airflow DAGs
├── dbt_project/     # dbt staging + intermediate + mart models (22 marts, 30 models total)
├── scripts/         # Ingestion / sentiment scoring scripts (run via uv)
├── utility/         # Shared helpers
├── docker-compose.yaml
├── dockerfile.airflow
├── dockerfile.dbt
└── .env.example     # Copy to .env and fill in your own credentials
```

---

## Setup

### 1. Clone and configure environment

```bash
git clone https://github.com/krish007code/NSE_pulse.git
cd NSE_pulse
cp .env.example .env   # fill in your own credentials — never commit .env
```

### 2. Generate an Airflow Fernet key

Airflow needs this to encrypt connection secrets in its metadata DB. Generate one and paste it into `.env` as `FERNET_KEY`:

```bash
python3 -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

### 3. Check host ports and bring up the stack

The host-side port checker uses `psutil`, `rich`, and `python-dotenv`. It reads the repository's `.env` from any working directory.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install psutil rich python-dotenv
.venv/bin/python scripts/check_ports.py
```

```bash
docker compose up -d --build
```

This starts Postgres, Airflow 2.9.2, the dbt runner, ClickHouse, MinIO, and Metabase. Airflow and dbt both run on Python 3.12. Use Python 3.12 for local scripts as well.

| Service             | URL                              |
| ------------------- | -------------------------------- |
| Airflow webserver   | http://localhost:8080            |
| ClickHouse HTTP     | http://localhost:8123            |
| MinIO console       | http://localhost:9001            |
| Metabase            | http://localhost:3000            |

### 4. Install `uv`

The ingestion/scoring scripts can be run outside the Airflow containers via `uv` (useful for one-time historical loads):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### 5. Run the ingestion scripts

> **For daily runs, skip this step** — the `nse_pipeline` DAG loads prices and runs dbt every day. Trigger it from the Airflow UI at http://localhost:8080 or wait for the `@daily` schedule.

For a **one-time historical load**, run manually:

```bash
uv run scripts/upload_minio.py    # pulls price + Bluesky data, scores sentiment, writes to MinIO bronze
uv run scripts/load_clickhouse.py # loads bronze data from MinIO into ClickHouse
```

### 6. Run dbt manually when needed

Airflow runs dbt after the daily price load. To rebuild or test independently, use the separate dbt container. Load historical prices before running the full test suite. The return and risk marts need more than one price observation per ticker.

```bash
docker compose exec -w /dbt/nse_pulse_dbt dbt dbt run --profiles-dir .
docker compose exec -w /dbt/nse_pulse_dbt dbt dbt test --profiles-dir .
```

---

## Troubleshooting host ports

If the checker reports **IN USE**, identify the listener before stopping it. You can also choose a different host port in `.env`. These examples use port 9000.

| System | Find the process | Stop the identified process |
| --- | --- | --- |
| Linux | `sudo lsof -nP -iTCP:9000 -sTCP:LISTEN` | `sudo kill <PID>` |
| Windows Command Prompt | `netstat -ano \| findstr :9000` | `taskkill /PID <PID>` |
| Windows PowerShell | `Get-NetTCPConnection -LocalPort 9000 -State Listen` | `Stop-Process -Id <PID>` |

If a process will not exit normally, the force options are `kill -9 <PID>`, `taskkill /PID <PID> /F`, and `Stop-Process -Id <PID> -Force`, respectively.

---

## What's intentionally excluded from version control

The following are gitignored and must never be committed — they're either secrets, local state, or regenerable artifacts:

- `.env` — real credentials (use `.env.example` as the template)
- `__pycache__/`, `*.pyc` — Python bytecode
- `.venv/` — local virtual environment
- Airflow's local `logs/` and `airflow.db` (if running outside Docker)
- Any local data dumps or exported CSVs from MinIO/ClickHouse
- `.DS_Store`, `.idea/`, `.vscode/` — OS/editor cruft
- dbt local state (`.local/`, `.cache/`, `.user.yml`), IDE/tool state (`.copilot/`, `.dotnet/`), and machine-specific files (`.bash_history`, `.ssh/known_hosts`, `.gitconfig`)

---

## Charts / Visualization

[FILL IN — Metabase is running (see Setup table) but its role isn't documented yet. If dashboards are built there against ClickHouse, describe them here — ticker/asset-class views, sentiment overlays, etc. If it's not yet wired up for that, note it as planned and keep the earlier suggested set: price vs. sentiment overlay, sentiment distribution, correlation heatmap.]

---

## Status

Actively being extended — sentiment pipeline (Bluesky → MinIO → ClickHouse) is live and loading data;
staging and mart dbt models for the daily sentiment index are the current focus, as part of ongoing
work supervised by Dr. Sandeep Kumar at BML Munjal University.

---

## Author

**Kavyansh (krish007code)**
Focus: Data Engineering · Analytical Engineering
Contact: kavyanshkumarbaghel@gmail.com
