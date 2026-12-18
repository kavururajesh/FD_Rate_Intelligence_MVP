"""Bank scrapers.
  banks/    one module per bank (hdfc, icici, sbi, sber, rbl, idfc, ...). Each is a stand-alone program that reads the bank's page or PDF and writes
            <name>_fd_rates_<date>.xlsx in the standard schema. Adding a bank = a new file here + an entry in config/banks.yaml.
  common/   shared pieces: schema.py (the output contract and its checks), pdf_grid.py (PDF rate grids by word position).
  adapter.py  runs a scraper in its own process, checks its output against the schema, keeps the last verified copy, and turns the rows
            into the app's standard rate table.
Run one by hand:   python -m src.scrapers.banks.icici --channel msedge --headed --out-dir output/manual
"""
