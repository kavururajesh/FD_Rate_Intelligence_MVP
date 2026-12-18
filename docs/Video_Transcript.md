# FD Rate Intelligence – video recording script (about 16 minutes)

**Purpose of the call:** ask the technical and infrastructure teams to support putting this tool into use for all stakeholders.
**How to read:** **SAY** = words you speak (about 135 words a minute). **DO** = what to show or click, not spoken.
No credentials, keys or certificate contents are shown anywhere in the video.

| Part | Time |
|---|---|
| 1. What the tool does (slides 1–4) | 0:00 – 3:00 |
| 2. Technology and backend workflow (slide 5 and architecture) | 3:00 – 6:15 |
| 3. Network access, data storage and history | 6:15 – 7:30 |
| 4. Live screen demonstration | 7:30 – 14:30 |
| 5. Infrastructure we need, code handover, close | 14:30 – 16:15 |

---

## BEFORE YOU RECORD – please confirm these five things

1. **Sberbank rates above ₹3 Cr.** Your 3 Dec photo of the official tariffs page shows two columns (below ₹3 Cr, and ₹3 Cr and above). Both match our data exactly. The four higher bands in our data (up to 8.50%, effective 21 Oct) are not in the photo because the table scrolls sideways. On the Sber network, scroll the table right and confirm them, then run `run_refresh.bat`. The script quotes no Sberbank rate above ₹3 Cr until then. Slide 4's line "7.7% → 8.25% at ₹75 Cr" depends on this.
2. **Slides.** The deck has 6 slides (slide 5 is the technology and deployment slide). Slide 3 says "326 automated tests"; the suite has 337 and passes. Update the slide or say 337.
3. **GigaChat.** This laptop has no `.env` file, so GigaChat does not run here. Record the Assistant and Ask AI parts on the Sber laptop and read the model name from `GIGACHAT_MODEL` there (the code default is `GigaChat`).
4. **Run a fresh Live refresh on the Sber network first.** Today's runs on my side were "blocked" only because Sberbank's own site cannot be reached from this laptop, so no daily snapshot was saved for them. On the Sber network all banks read and the run publishes.
5. **Dates.** Punjab & Sind and IDFC FIRST show 2 Dec as their latest rate date and ICICI shows 3 Dec. Do not say "all rates are today's".

---

## PART 1 – What the tool does (0:00 – 3:00)

**[Slide 1]**
SAY: Hi everyone. Thank you for joining. This call is to ask for your support to take the FD Rate Intelligence tool into regular use for all our stakeholders. I will show what it does, how it is built, what we need from you, and then a full demo of every screen.
The tool compares Sberbank India's corporate fixed deposit rates with fifteen other banks. It reads the official rates automatically, compares them slab by slab, and explains the result with GigaChat.

**[Slide 2]**
SAY: Today a relationship manager checks more than fifteen websites and PDFs by hand. Every bank cuts its amount slabs differently, so it is slow, and the rate may already be old.
With the tool, the manager enters the client's amount and period, and sees all banks at that exact amount. They can also test a new Sberbank rate and see the new rank and what it costs. The slide shows sixteen banks, about four and a half thousand rates in one refresh, twelve standard slabs, and periods from seven days to ten years.

**[Slide 3]**
SAY: This is the working flow, and today it all runs on one Windows machine. There are two data sources. Live comes from the bank websites and PDFs. Raw is the Excel reference workbook from the business. Both go through the same checks and the same standard table, and they are stored separately, so Raw and Live are never mixed. Then come the analytics and GigaChat, and a web dashboard with one Raw and Live switch. The project has 337 automated tests, and they pass.

**[Slide 4]**
SAY: Slide four shows our most important rule. Every bank keeps its own slabs, but to compare fairly we use twelve standard slabs, from below three crore to above one hundred crore. For each slab we take the bank's exact published rate at a typical amount inside it. We never average, never pick the highest, and never estimate a missing value. The edges are exact, so twenty-five crore always falls in the correct slab. If a bank pays two rates inside one slab, both are shown as sub-ranges. For example, ICICI between five and ten crore pays 3.75 percent up to five point one crore, and 4.5 percent above that.

## PART 2 – Technology and the backend workflow (3:00 – 6:15)

**[Slide 5]**
SAY: Now the technology, which I checked against the code. The backend is Python 3.11 with FastAPI, run by Uvicorn. Bank pages are read with Playwright using the installed Edge browser. PDFs are read with pdfplumber, and tables with pandas and lxml. The front end is React 18 built with Vite, and the charts use Plotly. Data is stored in a SQLite database plus CSV and JSON files. For the assistant, questions run through a read-only DuckDB sandbox, and every query is checked first with sqlglot. GigaChat is the only language model.

SAY: Let me walk through the backend workflow in order.
One. Collection. There is one scraper file per bank. The list of banks, their pages and settings is in one file, `config/banks.yaml`. A refresh reads banks in parallel, four at a time by default, one request at a time per website, with a retry for network problems and an overall time limit of fifteen minutes, so one slow bank cannot block the run.
Two. Validation. Each bank's table is checked: rates must be in a sensible range, no slab or period can be reversed, no duplicate cells, and the number of rates must match what we expect. A big drop in the number of rows is treated as a partial read and is blocked. A rate that moves by more than one percentage point against the last published data needs a person to approve it. Sberbank's own rates are mandatory: if they cannot be read, the whole run is blocked and the last good data stays.
Three. Standardisation. Every bank, whatever its layout, is converted into one table with the same columns: bank, deposit type, amount from and to, days from and to, rate, and effective date. Callable and non-callable are always separate sources and are never mixed.
Four. Storage. Each run is stored in SQLite. If a bank site is down, its last good read is kept in a local cache, and is reused for up to seventy-two hours only if it was verified.
Five. Analytics. Ranks, gaps to the market median, and the cost to lead are all calculated in tested code. The twelve standard slabs are in `config/amount_buckets.yaml`.

SAY: GigaChat is connected over HTTPS with mutual TLS. That means a client certificate and key prove who we are, and a chain file checks the server. The locations are set in environment variables, and I will not show their contents. A key design rule: GigaChat never calculates. All numbers come from our code. GigaChat only writes the explanation, and every figure in an answer is checked against the computed facts. If a figure cannot be verified, the screen flags it.

SAY: Locally, `run_ui.bat` starts the app at localhost port 8000. `run_refresh.bat` does one Live refresh, and `run_refresh_silent.bat` is the version for Windows Task Scheduler, which writes a log file. Settings are in `.env` for GigaChat and switches, `banks.yaml` for banks, and `amount_buckets.yaml` for slabs. The `data` folder holds the database, the current dataset, a staging area, and the bank cache. The `samples` folder holds the Raw data: the original workbook is kept untouched, and every Raw update keeps a backup of the previous file.

## PART 3 – Network access, storage and history (6:15 – 7:30)

SAY: Two important points for your planning. First, network. When I connect through the Sber guest network from Bangalore and use a VPN, I cannot read most of the banks. Many bank sites refuse traffic from a VPN exit. When I use the Sber network without VPN, I can read all the banks. So the production server must sit on the Sber network, with direct outbound access to the bank sites and no VPN in the path. The tool has a Check connection button that shows which pages open and why a page is blocked.

SAY: Second, history. We need rates stored every day, so that we can compare today with past days and do past analysis. This is already built. For each day, the last validated run is saved as that day's snapshot. Snapshots are never overwritten and never deleted, and the date filter lets you view any stored day. Only temporary working runs, for example blocked runs, are cleaned up; the default keeps the latest sixty. What is not decided is how many days of history we must keep for the business. We will check with the team and confirm how many days are required, and then size the storage and set the rule. Today the data is small, so this is a business decision, not a technical limit.

## PART 4 – Live demonstration (7:30 – 14:30)

**[Switch to the browser at http://localhost:8000]**

### 4.1 Overview and filters (7:30 – 9:30)
DO: Show the left menu (Overview, Analytics, AI Assistant) and the Raw / Live switch. Click **Live**.
SAY: The app has three screens: Overview, Analytics and AI Assistant. At the top right is the Raw and Live switch. It controls every screen, chart and answer. The header shows when the data was updated and how many rate tables are loaded.

DO: Open **Filters**. Point to each one.
SAY: Here are the filters. Rates as of is today by default, or the latest verified day if today's run is not published. The list also shows earlier days that have a saved snapshot. Deposit amount is one of the twelve slabs, and the bracket shows the typical amount used. Deposit period runs from seven days to ten years.

DO: Open **Deposit type**. Select **Callable**, **Non-callable**, then **Best rate of each bank**.
SAY: Deposit type keeps callable, where early withdrawal is allowed, apart from non-callable. If a bank does not publish one type, the screen shows Not Available. It never uses the other type instead. Sberbank publishes one corporate table today, so non-callable is Not Available for Sberbank.

DO: Open **Banks to compare**. Click **Deselect all**, tick two banks, click **Select all**, then **Reset filters**.
SAY: You choose which banks to compare, and one click resets everything.

DO: Select **₹3–5 Cr**, **90 days**, **Callable**.
SAY: Now the Overview. The headline gives Sberbank's rate, its rank among the banks compared, and the gap to the market median. The cards show the rank, the gap in basis points, where a hundred basis points is one percent, and the increase needed to be number one, with the best other bank named. Below are the key findings and the data in use.
(Read the numbers from the screen at recording time.)

### 4.2 Analytics (9:30 – 12:30)
DO: Click **Analytics**, then **Market position**.
SAY: Analytics has ten charts in four tabs, and one filter bar drives all of them. Market position shows Sberbank against the market by period, the competitive heatmap, and the gap to the median for every amount and period.

DO: Hover a heatmap cell, then click it, then close the table.
SAY: The heatmap shows where Sberbank is above, near or below the market. Hover shows the exact value, and a click opens every bank behind that cell.

DO: Click **Bank comparison**. Hover a line, click a bank.
SAY: Bank comparison shows all banks by period, the rate by bank, and each bank's rate ladder with every original slab as published. Clicking a bank shows all its periods.

DO: Click **Sberbank pricing**. Select **90 days**.
SAY: Sberbank pricing shows our rate by deposit size and by period. On the official tariffs page dated third December, Sberbank pays 0.75 percent for ninety days below three crore, and 6 percent for three crore and above. If a slab holds more than one rate, the note under the chart lists the exact sub-ranges.

DO: Click **Pricing what-if**. Move the slider.
SAY: The pricing simulator asks: if Sberbank changed its rate, what would its rank be, and what would it cost? Move the slider and the rank and cost charts update. It is calculation only. Nothing is sent anywhere.

### 4.3 Chart tools (12:30 – 13:30)
DO: Click **?** on a chart.
SAY: Every chart has a Help button that explains what it shows, how it is calculated, which filters apply, and how to read it.

DO: Click **Download**. Show PNG, SVG and Interactive HTML. Download the HTML and open it.
SAY: Download gives a PNG for slides, an SVG that stays sharp at any size, and an interactive HTML file that keeps hover, zoom and drill-down and works offline.

DO: Click **Ask AI** on the chart. Type: *Why is Sberbank behind at this period?*
SAY: Ask AI answers from that chart's own data and your current filters.

### 4.4 AI Assistant (13:30 – 14:30) – record on the Sber laptop with GigaChat
DO: Click **AI Assistant**. Type: *What is the best rate for 12 crore for one year?* Then click one **Ask next** suggestion.
SAY: The assistant answers in plain English with a supporting chart. An exact amount such as twelve crore is matched against each bank's own slabs. The suggested follow-up questions let you go deeper. Every figure is checked, and any unverified figure is flagged.

## PART 5 – What we need, handover and close (14:30 – 16:15)

SAY: Now, what we ask from you. A server inside the Sber network with direct outbound access to about thirty bank addresses and to GigaChat, and no VPN in the path. A suggested starting size is four vCPU, sixteen GB of RAM and fifty GB of disk. These are my estimates, so please validate them in a pilot. Keep SQLite for now because there is one writer, and move to PostgreSQL only if you need several instances. We also need daily backups of the data folder, a secret store for the GigaChat certificate and key, central logs, an alert when a refresh is blocked or fails, a daily scheduled refresh, and sign-in with roles and HTTPS, which are not built yet. Later we can add the daily e-mail report through an approved relay.

SAY: For the code handover. In `src`: `api` is the server, `domain` has the comparisons and checks, `agent` is the assistant and refresh logic, `llm` is the GigaChat client, `nl2sql` is the checked query engine, and `scrapers/banks` has one file per bank. `web/src` is the React app, and `tests` has the automated tests. To install: Python 3.11, then `pip install -r requirements.txt`, the Edge browser, and copy `.env.example` to `.env` and add the GigaChat paths from your secret store. Run the tests, start with `run_ui.bat`, and run `run_refresh.bat` for the first Live data.
Two commands prove the data. `verify-sources` checks every stored rate against the bank's own page or PDF. `audit-slabs` proves every rate is read back correctly at every amount and period boundary. To add a bank, run `new-bank`, write one collect function, and switch it on. The guide is `docs/Adding_A_Bank.md`.

SAY: To be clear on status. Built and tested: Live and Raw, the date filter and daily snapshots, callable and non-callable, all charts, downloads, Ask AI and the Assistant. Pending: confirming the higher Sberbank bands, HDFC non-callable, how many days of history to keep, and updating the guide and slides. Proposed, not built: the internal server, sign-in and roles, HTTPS, the production schedule and the e-mail relay. With your support we can move to a pilot. Thank you.
