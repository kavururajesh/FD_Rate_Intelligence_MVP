# Adding a bank

A bank is **one scraper file + one entry in `config/banks.yaml`**. Nothing else in the code changes: scrapers are found by file name, the
collector, the slab audit, the accuracy check and every screen read the same yaml and the same standard rate table.

## 1. Create the starting files (30 seconds)

```
python -m src.main new-bank yesbank "Yes Bank" https://www.yesbank.in/rates html      # or: pdf
```

This writes `src/scrapers/banks/yesbank.py` (template) and appends a **switched-off** entry to `config/banks.yaml` with two sources:
`yesbank_callable` and `yesbank_noncallable`. Callable and non-callable are separate sources from the first minute and are never mixed.

## 2. Write `collect(ctx)` (the only bank-specific code)

Use the shared helpers; the bank file only contains what is special about that bank.

| Need | Helper |
|---|---|
| download a page or PDF | `ctx.get_text(url)`, `ctx.get(url)`; `ctx.render(url)` when JavaScript builds the table |
| read HTML tables | `src.scrapers.common.html` (`tables`, `grid`, `find_row`) |
| read PDF tables | `src.scrapers.common.pdf_tables.read_grids` |
| turn a band label into ₹ crore limits | `src.scrapers.common.bands` (`parse_band`, `slab_in`) |
| turn a tenor label into days | `src.scrapers.common.tenor` |
| store the result | `ctx.add_grid(product, row_labels, column_labels, values, effective, url)` |
| report a problem | `ctx.problem("...")` - the run then keeps the last verified data and publishes nothing wrong |

Rules the shared code enforces (so a new bank cannot break them): a band is `amount_min <= amount < amount_max`; no rate is averaged or
guessed; `NA` / not offered writes no row; a table that breaks the contract in `src/scrapers/common/schema.py` is refused.
Look at `canara.py` (HTML), `axis.py` (PDF linked from a page) or `rbl.py` (one PDF) for finished examples.

Try it: `python -m src.main check yesbank_callable` shows the tables the page really contains.

## 3. Tell the accuracy check how the bank publishes (one line, only if not a plain page table)

In `config/banks.yaml`, on the bank: `verify: {reader: pdf}`. Readers: `rows` (default for a page table), `pdf` (a PDF, or a page that links
it: add `link: '<regex of the PDF link>'`), `pdf_viewer`, `tabs`, `sbi`. A bank spread over two pages adds `pages: [url, url]`.

## 4. Switch it on and prove it

1. Set `enabled: true` on the bank.
2. `python -m src.main refresh` then `python -m src.main verify-sources` - every stored rate must be found in the bank's own page / PDF.
3. `python -m src.main audit-slabs <RUN_ID>` - every published rate is read back exactly at every amount and period boundary.
4. `python -m pytest` - the config tests check that each source has a scraper, one deposit type and its own table.

A bank that has only one deposit type simply has one source; the other shows **Not Available** everywhere, automatically.
