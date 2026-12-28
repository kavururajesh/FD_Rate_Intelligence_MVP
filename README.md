# Corporate FD Rate Intelligence - MVP (Sberbank India)

A focused, presentation-ready version of the Corporate FD Rate Analytics application: four screens, one Raw / Live switch,
GigaChat-powered answers. Every number comes from tested calculations on official bank rates; the AI explains, it never invents.

## The four screens
| Tab | What it gives you |
|---|---|
| **Overview** | Headline answer for the selected amount and deposit period (Sberbank rate, rank, gap to the market median, increase needed to be #1, position), key findings, Sberbank's competitive position, and the data in use |
| **Analytics** | 11 charts in 5 tabs - **Market position**: Sberbank vs the market by period, gap to the market median for every amount and period. **Bank comparison**: all banks by period (including 60/75/89/90/91/120 days), rates by bank, each bank's published rates across the range. **Sberbank pricing**: rate by deposit size, rate by period for each size (the reference workbook's Sheet1 charts). **Pricing what-if**: increase needed to be #1, rank and cost after a rate change (slider). **Compare dates**: any two stored days side by side |
| **Returns Calculator** | One deposit (exact amount and days) at Sberbank and at every bank that publishes a rate for it: maturity amount, interest, TDS, difference in rupees |
| **AI Assistant** | Plain-English questions, verified answers with charts, and suggested follow-up questions |

Every chart has hover tooltips with exact values, zoom in / out / reset, drill-down (click a period, heatmap cell, deposit size or bank), a **Download** menu (PNG, SVG, and an interactive HTML file that keeps hover and zoom and works offline), **Ask AI** (answers from that chart's own data and the current filters) and a **Help (?)** button explaining what it
shows, how it is calculated, which filters apply and how to read it. Everyone has the same access - there are no admin roles.

**Raw / Live switch (top right)** applies to every screen, chart, filter and AI answer:
- **Raw** - the reference workbook shared by the business (`samples/raw_standard.csv`).
- **Live** - the latest published refresh, read from the official bank websites and PDFs (see "Get Live data" below).

The two datasets are stored separately and never mixed. Every screen, chart and AI answer says which one it used.

**Filters** (shared by Overview and Analytics): deposit amount, deposit period, deposit type (callable / non-callable / best rate of each bank),
banks to compare (multi-select with Select all / Deselect all) and "Include rates from".

**Standard amount slabs** (`config/amount_buckets.yaml`): < 3, 3-5, 5-10, 10-12.5, 12.5-15, 15-20, 20-25, 25-30, 30-50, 50-75, 75-100 and 100+ Rs crore, each valued at a typical
deposit amount. A bank's value is its exact published rate for that deposit - never averaged, never the highest. Each bank keeps its own
original slabs. If a bank pays more than one rate inside a standard slab, every chart note, the bank table and the AI answers show the exact
sub-ranges (for example "₹20–24.75 Cr 5.5% · ₹24.75–25 Cr 4%"). The rate ladder shows every original slab. A specific amount
(for example 12 Cr asked in the AI Assistant) is matched exactly against each bank's own slabs.

## Run it (Windows)
```
cd C:\Users\<you>\OneDrive\FD_Rate_Analysis_MVP
pip install -r requirements.txt
copy .env.example .env          (add the GigaChat URL and certificate paths; keys stay in .env only)
run_ui.bat                      -> opens http://localhost:8000
```
Without GigaChat settings the app runs with built-in rules (answers built directly from the computed facts). Node.js is not needed: the
built front end is in `web/dist` (to change the UI: `cd web && npm install && npm run build`). Tests: `run_tests.bat`.

## Get Live data
```
run_refresh.bat                 one refresh by hand (about 2 minutes), shows each bank as it is read
run_refresh_silent.bat          the same, for Windows Task Scheduler (daily); log in logs\last_refresh.txt
```
Each refresh reads every bank page or PDF, checks the rates and puts them in one standard table. Then:
- **Clean run** - published automatically. Live screens show it at once.
- **Run with warnings** (for example a bank page that could not be read, or a big rate move) - also published automatically; the warnings stay on the run. To make such runs wait for a person instead, set `AUTO_PUBLISH_FLAGGED=false` in `.env` and approve them with `python -m src.main approve RUN_ID`.
- **Blocked run** - not published. This happens when Sberbank's own page cannot be read. The last published Live data stays.

Use the office network: some bank sites refuse connections from a VPN. "Check connection" on the Overview tab shows which pages open.

## Every day, and comparing two days
```
python -m src.main confirm-rates sber_corporate "Your name" "page checked today"   only if Sberbank's page cannot be opened from this PC
run_refresh.bat                                                                    reads every bank (about 5-10 minutes)
python -m src.main approve latest                                                  only if the run says pending_review; read its reasons first
```
- Each approved day is stored as that day's snapshot. A new day never overwrites or deletes an earlier one.
- **Overview > Rates as of** shows any stored day. **Analytics > Compare dates** puts two stored days side by side. The AI Assistant answers
  questions such as "Which rates changed between 16 Dec and 17 Dec at 23 crore for 1 year?".
- `python -m src.main import-history PATH\TO\fd_agent.db` adds the stored days of another copy of this application that are missing here.
  Days that already exist are left as they are.
- Sberbank's rates are read from its corporate FD page (two slabs: under Rs 3 Cr, and Rs 3 Cr and above). Before confirming by hand, compare
  `config/confirmed/sber_corporate.csv` with the page; if a rate changed, correct the file first.

## Returns Calculator
Enter the exact amount and number of days: the screen shows what Sberbank pays at maturity (simple interest, actual/365, after 10% TDS - the method of
the bank's own website example) and the same deposit at every bank with a published rate for it, with the difference in rupees. Each bank's own
slab is used. Where a bank pays more than one rate inside the standard slab, the lowest and highest are shown next to the exact rate. Banks without
a rate for the deposit are listed with the reason. It is an estimate, not a quotation.

## Raw data of every bank
Raw is the reference data set the app reads in Raw mode (`samples/raw_standard.csv`, our 13-column standard table). It holds **all banks**.
```
python -m src.main raw-update       copy every bank read fresh in the latest Live check into Raw (old file backed up in samplesrchive)
python -m src.main export-raw       Excel + CSV of Raw for checking by hand  ->  exportsaw_data_<date>```
- A bank that could not be read fresh (status `stale`) keeps its previous Raw rows, so Raw never loses a bank. **Sberbank** keeps its own Raw
  table (the two amount bands read from its official page: under Rs 3 Cr, and Rs 3 Cr and above) whenever Live cannot open its page.
- `raw-update --workbook-only` limits the update to the six banks of the original shared workbook.
- The Excel has a Summary sheet (status and effective date per table), a Sberbank sheet, an All rates sheet and one sheet per bank table.

## Banks and official sources (`config/banks.yaml`)
16 banks: Sberbank, AU SFB, Axis, Bank of Baroda, Bank of Maharashtra, Canara, HDFC, HSBC, ICICI, IDFC FIRST, IndusInd, Kotak Mahindra,
PNB, Punjab & Sind, RBL and SBI. Each bank has one reader in `src/scrapers/banks/`. Notes:
- **ICICI** - the Corporate FD page (business banking): callable and non-callable for every amount tab.
- **RBL** and **IDFC FIRST** - the bulk-deposit sheets for **non-financial customers** (corporates).
- **IDFC FIRST** - the newest sheet is found on its rate page at each refresh, because the file name has the date in it.

## Folder map
```
config/       banks.yaml (banks and sources), amount_buckets.yaml (dashboard buckets), semantic_layer.yaml (assistant queries)
src/api/      routes.py (server), web.py (app state + AI Assistant), market_api.py (every chart + Ask AI), security.py
src/domain/   market.py (comparisons), market_charts.py, buckets.py, analytics.py, charts.py, raw_workbook.py, validation.py
src/agent/    analyst (AI Assistant), market_qa (Ask AI), supervisor + collector (scheduled live refresh)
src/llm/      GigaChat client (mutual TLS) + offline rules      src/nl2sql/  checked, read-only queries used by the assistant
src/scrapers/ one scraper per bank (used by the scheduled refresh)
web/src/      App.jsx, pages/Overview.jsx, pages/Analytics.jsx, pages/Assistant.jsx, components/ (charts, filters, Help, Ask AI)
tests/        automated tests (python -m pytest)
docs/         FD_Rate_Intelligence_Technical_Guide.docx - setup, architecture, requirements review, deployment
```

Full technical documentation and the requirements review: `docs/FD_Rate_Intelligence_Technical_Guide.docx`.

## Daily market report
The daily HTML market report and e-mail draft are a separate project in `..\FD_Market_Report` (one command: `run_report.bat`).
It uses this MVP's data and Live refresh; no report code lives in this folder.

## What was removed from the full application
Admin screens (banks & users), duplicate charts, sign-in and roles, Data operations, Bank health, Standard data, Excel / CSV export, the separate
"Ask the data" page (the AI Assistant uses the same checked query engine) and the other pages. The Live refresh pipeline is the same
as in the full application.

## Optional add-on: check connection
"Check connection" (Overview, Data in this view) runs the connection check in `src/tools/preflight.py` (the same check the full application uses before a refresh). It opens every enabled bank page in config/banks.yaml once and reports it as OK (Reachable) or Blocked, with the reason. TLS verification stays on; behind a corporate proxy the check uses the Windows certificate store. Switch off with `LINK_CHECK=false` in .env; remove by deleting src/api/links_api.py and web/src/components/LinkCheck.jsx.
