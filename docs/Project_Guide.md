# FD Rate Intelligence – Project Guide

For the Sberbank India relationship-management team. It compares Sberbank's corporate fixed-deposit (FD) rates with 15 other banks, every day, and answers questions about them.
This guide explains what the system does, how it is built, how to run it, and what is still open before production.

---------------------------------------------------------------------------------------------------

## 1. What it does (in one minute)

1. **Collects** the published corporate FD rates of 16 banks (web pages and PDFs) every day.
2. **Checks** them (sane rates, ordered bands, no big unexplained jumps) and either publishes them automatically or holds them for a person to approve.
3. **Stores** one approved *snapshot* per day, never overwritten – so today and history use the same table.
4. **Shows** them in a web dashboard (Overview, Analytics, Sberbank pricing, AI Assistant, Ask the data).
5. **Answers questions** in plain English, including "what was HDFC's rate on 5 Dec?" and "what changed since last week?".
6. **E-mails** a daily HTML report.

Two data sets, one switch in the UI:

| | Raw | Live |
|---|---|---|
| Source | `samples/raw_standard.csv` (all 16 banks, validated by the business) | the latest approved refresh in `data/fd_agent.db` |
| Use | reference / what-if / demo; always available | the real daily data |
| History | none | one snapshot per day |

The **production folder** (`FD_Rate_Intelligence_Production`) holds Live only. The **MVP folder** (`FD_Rate_Analysis_MVP`) holds Raw and Live.

---------------------------------------------------------------------------------------------------

## 2. Architecture (straight-forward, five steps)

```
Bank sites / PDFs  ->  Scrapers  ->  Supervisor (checks)  ->  SQLite snapshots  ->  FastAPI  ->  React UI
                                                                                  \-> AI engine (reviewed SQL)
                                                                                  \-> Daily HTML report (e-mail)
```

| Step | Code | Job |
|---|---|---|
| Collect | `src/scrapers/` (`adapter.py`, `banks/*.py`), `src/agent/collector.py` | One small file per bank turns a page/PDF into the **standard 13-column table** |
| Check & decide | `src/agent/supervisor.py`, `src/domain/validation.py` | Validates, compares with the last snapshot, publishes / holds / blocks |
| Store | `src/memory/store.py` | SQLite; date-wise snapshots (section 4) |
| Serve | `src/api/` (`web.py`, `market_api.py`, `routes.py`) | REST API + the prebuilt UI in `web/dist` |
| Ask | `src/nl2sql/`, `src/agent/analyst.py`, `src/llm/` | Questions -> checked read-only SQL -> answer + chart |
| Report | `src/tools/daily_report.py` | HTML + text mail |

The standard table (`src/domain/schema.py`): `source_id, bank, product, series, status, effective, amt_label, tenor_label, amt_lo, amt_hi, d_lo, d_hi, rate`.
Amounts are Rs crore (`amt_lo` included, `amt_hi` excluded); tenors are days (both ends included); rates are % p.a.

---------------------------------------------------------------------------------------------------

## 3. The daily refresh and how failures are handled

`python -m src.main refresh` (or `run_refresh.bat`, or the scheduled task):

1. Every enabled bank is read **in parallel** (`SCRAPER_WORKERS`). Banks that refuse a hidden browser (HDFC, HTTP 403) open their own short-lived window (`SCRAPER_HEADED_BANKS=hdfc`).
2. Each bank result is validated. A bank that cannot be read **never disappears**. In this order the system uses:
   1. **Business-confirmed rates** – `config/confirmed/<source>.csv + .json`, valid for `CONFIRMED_MAX_AGE_DAYS` (1). Stamped with `python -m src.main confirm-rates sber_corporate "<your name>"`. A run that uses them **waits for approval**.
   2. The previous published rates, marked `stale`.
   3. The newest stored run within `CARRY_MAX_DAYS` (14), marked `stale`.
   4. Nothing is invented: otherwise the bank is reported as missing.
3. **Sberbank's own rates must be fresh** (or confirmed); otherwise the run is *blocked*.
4. Run status: `published` (all checks passed), `pending_review` (a person must approve), `blocked` (not usable).
5. The reasons are listed in plain English in the UI and in the daily report.

Why Punjab & Sind failed on 9 Dec: the bank changed the amount-band headings in its PDF from Hindi to English. The reader now understands both (`src/scrapers/banks/psb.py`, `band()` / `band_en()`).
**What no code can promise:** a bank can change its page at any time. What the system promises is that such a change is *detected, explained and never silent*, that the bank stays visible with an honest label, and that the fix is one small file.

Sberbank: its public page cannot be opened from the development laptop. Until the business confirms a working Live source, the confirmed table (checked against the official page) is used, and must be re-confirmed each day.

---------------------------------------------------------------------------------------------------

## 4. Database design (current + history in one structure)

One standard rate table plus a daily snapshot table – **not** a table per day and **not** separate "current" and "history" tables.
Plain SQL that SQLite and PostgreSQL both accept.

| Table | Purpose | Key rules |
|---|---|---|
| `runs` (refresh run) | one row per extraction: `run_id`, `created` (extraction time), `status`, review notes | index `(status, created)` |
| `rates` (fd_rates) | every standard rate row of every run, never updated | `CHECK rate 0..25`, `amt_lo < amt_hi`, `d_lo <= d_hi`, `NOT NULL` keys, index `(run_id, source_id)` |
| `daily_snapshots` | **one approved snapshot per calendar day** = the last published run of that day | `snapshot_id` primary key (`SNAP-YYYYMMDD`), `snapshot_date` unique, `status approved/withdrawn` |
| `source_results` | per run and bank: did the read work and how (source status) | index `(run_id, source_id)` |
| `source_documents` | page / PDF the rates came from, fetch time, content hash | index `(run_id, source_id)` |
| `validation_results` | every check message: error / warning / review reason | `level` constrained |

* **Current rates** = the latest approved snapshot. **Historical rates** = the snapshot of the chosen date (`Store.snapshot_on(day)`), exactly that day – never a neighbour.
* **Comparing days** uses the same columns: `Store.rate_history()` stacks snapshots with a `snapshot_date` column.
* **Retention** is configurable: `SNAPSHOT_RETENTION_DAYS` (default 30 days; 0 = keep for ever). The newest day is never removed. Working runs (blocked, rejected, same-day duplicates) are pruned by `KEEP_RUNS`; an approved snapshot is never pruned unless retention says so.
* **Upgrades:** an older database is upgraded automatically on start (rates are copied into the checked table; nothing is lost).
* **PostgreSQL later:** swap `sqlite3` for a PostgreSQL driver in `Store._conn()`; change `REAL/INTEGER/TEXT` to `NUMERIC/INTEGER/DATE-or-TEXT`; `_upgrade_rates` is SQLite-specific (it reads `sqlite_master`) and is replaced by a normal migration tool. No business-model change.

---------------------------------------------------------------------------------------------------

## 5. The AI engine (text to SQL) and history

Three tiers, always checked:

1. **Reviewed queries** (`config/semantic_layer.yaml`, `verified_queries`) chosen by key words; parameters (amount, tenor, bank, **dates**) read from the question by `src/nl2sql/params.py`. No language model needed.
2. **Language model** (GigaChat) may pick a reviewed query or, only if `NL2SQL_GENERATED_SQL=true`, write SQL.
3. **Refuse / ask** when unclear.

Safety (`validator.py`, `sandbox.py`): one SELECT only; only the approved views and columns; allow-listed functions; read-only throw-away DuckDB with no file or network access; row limit and timer. Every answer's numbers are checked against the returned rows.

**Approved views:** `scenarios`, `bank_rates`, `rates`, and for history `rate_history` (snapshot_date, bank, amount, tenor, rate, gap to Sberbank) and `snapshots` (which days exist).

**Date-wise questions** (reviewed queries): `rate_trend`, `bank_trend`, `sberbank_rank_history`, `rate_on_date`, `bank_on_date`, `rate_changes`, `bank_changes`, `stored_days`.
Dates understood: `2026-12-05`, `5 Dec`, `Dec 5 2026`, `yesterday`, `last week`, `3 days ago`, `since 3 Dec`, `between 1 and 8 Dec`.
Rules that keep it accurate:
* A day with no stored snapshot uses **the latest earlier snapshot, and the answer says so**; a day before the first snapshot is refused. Nothing is invented.
* With fewer than two stored days a trend is refused with a clear message (history builds up as days are approved).
* The same "pick one rate per bank" rule as the dashboard (callable product first; disagreeing records are left out, never averaged). Finished snapshots are cached because they never change.

The AI Assistant (`src/agent/analyst.py`) uses the same engine through its `query_data` tool, and also has charts (`plot`: rate curve, bank ranking, deposit size, lead share, heatmap, history).

---------------------------------------------------------------------------------------------------

## 6. Daily e-mail report

`python -m src.main daily-report [--send] [YYYY-MM-DD]` writes `exports/daily_report_<date>/FD_Rate_Daily_Report_<date>.html` and `.txt`.
Contents: headline numbers, where Sberbank stands (4 deposit sizes x 4 periods, with rank and position), every bank at one size/period, what changed since the previous snapshot, and data quality (which banks were read today, which carry older or business-confirmed rates).
Tables and inline styles only – it looks the same in Outlook, Gmail and a browser. `--send` needs `SMTP_HOST`, `REPORT_FROM`, `REPORT_TO` (and `SMTP_USER/PASSWORD` if the server asks) in `.env`; nothing is sent otherwise.
Schedule it after the refresh (Windows Task Scheduler: `run_refresh.bat`, then `python -m src.main daily-report --send`).

---------------------------------------------------------------------------------------------------

## 7. Running it

| Task | Command |
|---|---|
| Web app | `python -m src.main web` -> http://localhost:8000 |
| Refresh Live | `python -m src.main refresh` |
| Approve a held run | `python -m src.main approve RUN_ID` |
| Confirm Sberbank's table today | `python -m src.main confirm-rates sber_corporate "<name>"` |
| Refresh Raw from Live (MVP) | `python -m src.main raw-update` |
| Raw data to Excel (MVP) | `python -m src.main export-raw` |
| Daily report | `python -m src.main daily-report [--send]` |
| Test everything | `python -m pytest -q` (or `run_tests.bat`) |
| Add a bank | `python -m src.main new-bank ID "Name" URL html|pdf` (see `docs/Adding_A_Bank.md`) |

Important settings (`.env`, see `.env.example`): `SCRAPER_HEADED_BANKS`, `CARRY_MAX_DAYS`, `CONFIRMED_MAX_AGE_DAYS`, `SNAPSHOT_RETENTION_DAYS`, `KEEP_RUNS`, `NL2SQL_GENERATED_SQL`, `PRODUCTION_MODE`, SMTP settings.

---------------------------------------------------------------------------------------------------

## 8. Folder map

```
config/            banks.yaml (sources), amount_buckets.yaml, period_bands.yaml, semantic_layer.yaml, confirmed/
src/agent/         supervisor (refresh decisions), collector, analyst, guardrails
src/scrapers/      adapter + one file per bank
src/domain/        schema, validation, market (all dashboard maths), periods, buckets, confirmed_rates, raw_workbook (MVP)
src/memory/        store.py (SQLite, snapshots)
src/nl2sql/        engine, params, semantic, validator, sandbox, datasets, charting
src/api/           FastAPI routes
src/tools/         daily_report, export_raw (MVP), export_matrix, diagnose_sber, ...
web/               React UI (src) and its build (dist)
samples/           raw_standard.csv (MVP Raw data set) + archive of backups
tests/             pytest suites (offline; no bank site is opened)
docs/              this guide, Adding_A_Bank.md, Published_Bands_By_Bank.md
```

---------------------------------------------------------------------------------------------------

## 9. Testing

All tests run offline. Highlights: bank readers (saved page fixtures), failure handling (confirmed rates, carry-forward, expiry), Raw/Live behaviour, snapshots and history (`tests/test_history_snapshots.py`), text-to-SQL safety and routing, the API and the daily report.
Before each release: `python -m pytest -q`, then a real `refresh`, a look at the UI in both modes, and `daily-report`.

---------------------------------------------------------------------------------------------------

## 10. Before production (checklist for the release week)

- [ ] Run a real refresh from the office network; check every bank and approve.
- [ ] Confirm with the business a working **Sberbank Live source**; until then confirm its table daily.
- [ ] HDFC: decide whether the visible-window read is acceptable on the server (needs a desktop session) or an official alternative source is used.
- [ ] Set `SNAPSHOT_RETENTION_DAYS` once the business states the period.
- [ ] Fill the SMTP settings and schedule refresh + report.
- [ ] Put the app behind HTTPS / single sign-on (not built yet) and set `PRODUCTION_MODE=true`.
- [ ] Not built: the ">Rs 25 Cr subject to bank discretion" flag in the screens; PostgreSQL migration.
- [ ] Back up `data/fd_agent.db` daily.
