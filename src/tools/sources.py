"""Bank and source configuration, read from ONE file: config/banks.yaml (see the header of that file).
Each bank lists its sources; a source inherits the bank's scraper, timeout and enabled switch. Administrator changes made in the app
(data/source_overrides.json) are layered on top. The development file samples/sources.local.yaml (saved bank pages) uses the older flat
`sources:` list and is read the same way."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from src.config import settings as S


@dataclass
class SourceConfig:
    id: str
    bank: str
    product: str
    status: str  # current | proxy | default_table | stale
    kind: str  # html | browser | pdf (generic reader); sources with a scraper default to 'browser'
    url: str
    effective: str = ""
    actions: list[dict[str, Any]] = field(default_factory=list)  # browser steps for the generic reader, e.g. [{"click": "text=Show rates"}]
    layout: dict[str, Any] | None = None  # known layout spec for the generic reader (None = calibrate)
    expect: dict[str, Any] = field(default_factory=dict)  # min_rows, slabs, rate_range
    note: str = ""
    scraper: str = ""  # module in src/scrapers/banks; empty = generic reader
    scrape_filter: dict[str, Any] = field(default_factory=dict)  # which rows of the scraper output belong to this source, e.g. {product: callable}
    enabled: bool = True  # false = listed but never collected
    discover_from: str = ""  # permanent rate page; the current PDF is found from it on every refresh
    want: str = ""  # callable | noncallable - steers which PDF link is picked
    pinned_url: str = ""  # an administrator chose this PDF (resolves an ambiguous discovery)
    bank_id: str = ""
    timeout_s: int = 0  # one scraper run (0 = collection default)

    def meta(self, effective=None):
        return dict(id=self.id, bank=self.bank, product=self.product, status=self.status, effective=effective or self.effective)


OVERRIDES_FILE = S.DATA_DIR / "source_overrides.json"
FIELDS = SourceConfig.__dataclass_fields__
EDITABLE = {"enabled", "url", "discover_from", "want", "pinned_url", "status", "product", "note"}  # what an administrator may change without code
BANK_FIELDS = ("id", "name", "enabled", "wave", "base_url", "rate_page", "domains", "scraper", "timeout_s", "separate_institution", "note")


def read_overrides() -> dict[str, Any]:
    try:
        return json.loads(OVERRIDES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _yaml(path) -> dict:
    text = Path(path).read_text(encoding="utf-8").replace("{FIXTURE_BASE}", f"http://127.0.0.1:{S.FIXTURE_PORT}")
    return yaml.safe_load(text) or {}


def load_banks(path=None) -> list[dict]:
    """Banks of the configuration file (without their source lists)."""
    doc = _yaml(path or S.BANKS_FILE)
    return [{k: b.get(k) for k in BANK_FIELDS if k in b} for b in doc.get("banks", [])]


def _flatten(doc: dict) -> list[dict]:
    """banks -> one dict per source with the bank's defaults applied; a flat `sources:` list (development file) is returned as is."""
    if "banks" not in doc:
        return [dict(d) for d in doc.get("sources", [])]
    out = []
    for b in doc["banks"]:
        for s in b.get("sources", []):
            d = dict(s)
            d.setdefault("bank", b["name"])
            d["bank_id"] = b["id"]
            if "scraper" not in d:
                d["scraper"] = b.get("scraper", "") or ""
            d.setdefault("kind", "browser")
            d.setdefault("url", "")
            d.setdefault("timeout_s", b.get("timeout_s", 0) or 0)
            if "filter" in d:
                d["scrape_filter"] = d.pop("filter") or {}
            d["enabled"] = bool(b.get("enabled", True)) and bool(d.get("enabled", True))  # a bank switched off switches off all its sources
            d["_wave"] = b.get("wave", 1)
            out.append(d)
    return out


def load_sources(path=None, include_disabled: bool = False) -> list[SourceConfig]:
    """Every source of the configuration (+ administrator changes). An explicit `path` loads that file only, without overrides."""
    if path:
        data, ov = _flatten(_yaml(path)), {}
    else:
        data = _flatten(_yaml(S.SOURCES_FILE))
        if Path(S.SOURCES_FILE).resolve() != Path(S.BANKS_FILE).resolve():  # local/dev mode: saved pages for wave 1, registered banks from the config
            have = {d["id"] for d in data}
            data += [
                dict(d, enabled=False)
                for d in _flatten(_yaml(S.BANKS_FILE))  # listed (admin pages), never collected in dev mode
                if d.get("_wave", 1) >= 2 and d["id"] not in have
            ]
        ov = read_overrides()
        data += [dict(d) for d in ov.get("added", [])]
    out = []
    for d in data:
        d = {**d, **{k: v for k, v in (ov.get("changed", {}).get(d["id"], {})).items() if k in EDITABLE}}
        out.append(SourceConfig(**{k: v for k, v in d.items() if k in FIELDS}))
    return out if include_disabled else [x for x in out if x.enabled]
