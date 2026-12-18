"""The accuracy check (src/tools/source_verify) and the new-bank scaffold (src/tools/scaffold): pure logic, no browser, no network."""

import importlib.util

import pandas as pd
import pytest

from src.config import settings as S
from src.tools import scaffold, source_verify as V


# ------------------------------------------------------------------ number matching
def test_numbers_repairs_split_decimals_and_ignores_text():
    assert V.numbers("60 to 89 days 3.25 4.95 4 .50 4.50") == [60.0, 89.0, 3.25, 4.95, 4.5, 4.5]
    assert V.numbers("XXX NA 7.25") == [7.25]


def test_contains_run_needs_an_unbroken_exact_run():
    assert V.contains_run([5.0, 7.4, 7.4, 6.0], [7.4, 7.4])
    assert not V.contains_run([7.4, 5.0, 7.4], [7.4, 7.4])  # broken by another value
    assert not V.contains_run([7.4, 7.41], [7.4, 7.4])  # 0.01 off is wrong, never close enough
    assert not V.contains_run([], [7.4])


def _grid(rates, label="121 days to 150 days"):
    return pd.DataFrame({"tenor_label": label, "amt_lo": range(len(rates)), "rate": rates})


def test_tenor_row_matches_whatever_the_wording_of_the_period():
    pdf = ["Tenor 3 Cr 5 Cr 10 Cr", "121 days 150 days 7.25 7.25 7.5"]  # the bank drops the word 'to'
    assert V.tenor_row_ok(_grid([7.25, 7.25, 7.5]), "121 days to 150 days", pdf)


def test_tenor_row_rejects_a_changed_rate_and_a_shifted_row():
    pdf = ["121 days 150 days 7.25 7.25 7.5", "151 days 180 days 7.9 7.9 7.9"]
    assert not V.tenor_row_ok(_grid([7.25, 7.25, 7.6]), "121 days to 150 days", pdf)  # one rate differs
    assert not V.tenor_row_ok(_grid([7.9, 7.9, 7.9]), "121 days to 150 days", pdf)  # another period's rates


def test_wide_table_split_over_two_pdf_pages_is_joined():
    lines = ["15 to 29 days 2.75 4.4 4.35", "15 to 29 days 4.7 4.85"]  # page 1 then page 2 of the same row
    assert V.tenor_row_ok(_grid([4.4, 4.35, 4.7, 4.85], "15 to 29 days"), "15 to 29 days", lines)


def test_page_row_needs_the_rate_and_the_period_or_amount_in_the_same_row():
    rows = [("1 year 7.20 7.35", {"1", "7.20", "7.35"}), ("2 years 6.00", {"2", "6.00"})]
    assert V.row_cell_ok(rows, 7.2, [{"1"}])
    assert not V.row_cell_ok(rows, 7.2, [{"2"}])  # the rate exists, but in another row
    assert not V.row_cell_ok(rows, 7.21, [{"1"}])


# ------------------------------------------------------------------ config-driven readers
def test_every_source_has_a_known_reader_and_pdf_readers_know_where_the_pdf_is():
    specs = V.specs_from_config()
    enabled = {s.id for b in S.load_bank_config() for s in b.sources if b.enabled and s.enabled} if hasattr(S, "load_bank_config") else set(specs)
    assert enabled <= set(specs)
    for sid, spec in specs.items():
        assert spec["reader"] in V.READER_NAMES, sid
        if spec["reader"] == "pdf" and not spec["url"].lower().split("?")[0].endswith(".pdf"):
            assert spec["link"], f"{sid}: a page that links its PDF needs verify.link"


def test_callable_and_noncallable_of_one_bank_are_separate_sources_in_the_check():
    specs = V.specs_from_config()
    for bank in ("axis", "icici", "sbi", "kotak", "rbl"):
        assert f"{bank}_callable" in specs and f"{bank}_noncallable" in specs


# ------------------------------------------------------------------ new-bank scaffold
@pytest.mark.parametrize("kind", ["html", "pdf"])
def test_new_bank_scaffold_creates_a_valid_module_and_a_switched_off_entry(tmp_path, kind):
    cfg = tmp_path / "banks.yaml"
    cfg.write_text("banks:\n- id: other\n  name: Other\n", encoding="utf-8")
    made = scaffold.new_bank("demobank", "Demo Bank", "https://www.demobank.example/rates", kind, scraper_dir=tmp_path, banks_file=cfg)
    spec = importlib.util.spec_from_file_location("demobank", made["scraper"])
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # the generated file imports and follows the contract
    assert (mod.NAME, mod.BANK) == ("demobank", "Demo Bank") and callable(mod.collect)

    class Ctx:
        problems: list = []

        def problem(self, text):
            self.problems.append(text)

        def get_text(self, *a):
            return "<html></html>"

        def get(self, *a):
            return b""

    ctx = Ctx()
    try:
        mod.collect(ctx)
    except Exception:
        pass  # an unreadable page may raise inside the helpers; what matters is that it can never save a rate
    assert not hasattr(ctx, "rows")
    import yaml

    entry = next(b for b in yaml.safe_load(cfg.read_text(encoding="utf-8"))["banks"] if b["id"] == "demobank")
    assert entry["enabled"] is False  # half-finished banks are never collected
    assert [s["product"] for s in entry["sources"]] == ["callable", "noncallable"]  # the two deposit types stay separate from day one


def test_scaffold_never_overwrites_and_rejects_bad_input(tmp_path):
    cfg = tmp_path / "banks.yaml"
    cfg.write_text("banks: []\n", encoding="utf-8")
    scaffold.new_bank("demobank", "Demo", "https://x.example/r", scraper_dir=tmp_path, banks_file=cfg)
    with pytest.raises(FileExistsError):
        scaffold.new_bank("demobank", "Demo", "https://x.example/r", scraper_dir=tmp_path, banks_file=cfg)
    for bad in ("Demo Bank", "1abc", "a"):
        with pytest.raises(ValueError):
            scaffold.new_bank(bad, "Demo", "https://x.example/r", scraper_dir=tmp_path, banks_file=cfg)
    with pytest.raises(ValueError):
        scaffold.new_bank("okbank", "Ok", "ftp://x", scraper_dir=tmp_path, banks_file=cfg)
