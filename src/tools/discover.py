"""Find the CURRENT rate PDF by starting from a bank's permanent rate page (dated PDF file names are never treated as permanent links).
Safety rules (this fetches URLs an administrator typed, so it is hardened):
  * https only; host must belong to an allow-listed bank domain (the registry's own domains, sub-domains allowed);
  * the host must resolve to a public address (no localhost, private, link-local or reserved ranges) - checked again after every redirect;
  * at most 3 redirects, each re-checked; TLS is always verified; timeouts and a size cap apply; only HTML/PDF content types;
  * more than one equally good PDF -> status 'ambiguous': a person decides, nothing is guessed.
It never solves CAPTCHAs or evades bot detection: when a site refuses, the result says so and a person opens the page."""

import ipaddress
import re
import socket
from collections.abc import Callable, Iterable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

MAX_BYTES = 8 * 1024 * 1024
TIMEOUT_S = 20
MAX_REDIRECTS = 3
UA = "Mozilla/5.0 (compatible; FDRateAnalytics/1.0; internal rate monitoring)"
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


class FetchRefused(Exception):
    pass


def host_allowed(url: str, allowed: Iterable[str]) -> bool:
    h = (urlparse(url).hostname or "").lower()
    return any(h == a or h.endswith("." + a) for a in (x.lower().lstrip(".") for x in allowed))


def _public_ip(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise FetchRefused(f"cannot resolve {host}") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


def check_url(url: str, allowed: Iterable[str], allow_private: bool = False) -> None:
    u = urlparse(url)
    if u.scheme != "https" and not allow_private:
        raise FetchRefused("only https:// addresses are allowed")
    if not u.hostname or u.username or u.password:
        raise FetchRefused("address must be a plain host name")
    if not host_allowed(url, allowed):
        raise FetchRefused(f"{u.hostname} is not an approved bank domain - add it to the registry first")
    if not allow_private and not _public_ip(u.hostname):
        raise FetchRefused(f"{u.hostname} resolves to a non-public address")


def safe_fetch(url: str, allowed: Iterable[str], allow_private: bool = False) -> dict:
    """-> dict(url, content_type, body: bytes). Raises FetchRefused with a reason a person can act on."""
    import requests

    cur = url
    for _ in range(MAX_REDIRECTS + 1):
        check_url(cur, allowed, allow_private)
        try:
            r = requests.get(cur, headers={"User-Agent": UA}, timeout=TIMEOUT_S, allow_redirects=False, stream=True)
        except requests.exceptions.SSLError as e:
            raise FetchRefused(f"TLS certificate problem (not bypassed): {str(e)[:120]}") from e
        except requests.RequestException as e:
            raise FetchRefused(f"could not reach the page: {str(e)[:120]}") from e
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
            cur = urljoin(cur, r.headers["location"])
            continue
        if r.status_code in (401, 403, 429):
            raise FetchRefused(f"the site refused automated access (HTTP {r.status_code}); open the page in a browser and upload the file instead")
        if r.status_code != 200:
            raise FetchRefused(f"HTTP {r.status_code}")
        ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype not in ("text/html", "application/pdf", "application/xhtml+xml"):
            raise FetchRefused(f"unexpected content type {ctype or 'unknown'}")
        body = b""
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > MAX_BYTES:
                raise FetchRefused("page is larger than the 8 MB limit")
        return dict(url=cur, content_type=ctype, body=body)
    raise FetchRefused("too many redirects")


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self._href, self._text = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._text = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join("".join(self._text).split())))
            self._href = None


def file_date(s: str) -> str | None:
    """ISO date hidden in a file name/link text: 12-november-2026, 01-nov-26, 20261107, 07112026 ..."""
    t = s.lower()
    m = re.search(r"(\d{1,2})[-_ ]?([a-z]{3})[a-z]*[-_ ]?(\d{2,4})", t)
    if m and m.group(2) in MONTHS:
        y = int(m.group(3))
        y += 2000 if y < 100 else 0
        return f"{y:04d}-{MONTHS[m.group(2)]:02d}-{int(m.group(1)):02d}"
    m = re.search(r"(20\d{2})(\d{2})(\d{2})", t)
    if m and 1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(3)) <= 31:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"(?<!\d)(\d{2})(\d{2})(20\d{2})(?!\d)", t)
    if m and 1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(1)) <= 31:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return None


def score(href: str, text: str, want: str = "") -> int:
    s = (href + " " + text).lower()
    pts = 3 if re.search(r"\.pdf(\?|#|$)", href.lower()) else 0
    pts += 3 * ("bulk" in s) + 2 * bool(re.search(r"crore|cr\b|\b3[- ]?cr", s)) + ("rate" in s or "interest" in s) + ("deposit" in s or "fd" in s)
    pts -= 3 * bool(re.search(r"senior|nri|nre|nro|recurring|tax[- ]?saver|forex|charges|schedule of|application|form\b|brochure", s))
    non = bool(re.search(r"non[- _]?callable", s))
    if want == "noncallable":
        pts += 4 if non else -2
    elif want == "callable":
        pts += 4 if (re.search(r"callable", s) and not non) else (-3 if non else 0)
    return pts


def candidates(html: str, base_url: str, allowed: Iterable[str], want: str = "") -> list[dict]:
    p = _Links()
    p.feed(html)
    seen, out = set(), []
    for href, text in p.links:
        url = urljoin(base_url, href.strip())
        if not url.startswith("http") or url in seen or not host_allowed(url, allowed):
            continue
        seen.add(url)
        if not re.search(r"\.pdf(\?|#|$)", url.lower()):
            continue
        out.append(dict(url=url, text=text[:120], score=score(url, text, want), date=file_date(url) or file_date(text)))
    return sorted(out, key=lambda c: (-c["score"], c["date"] or ""), reverse=False)


def resolve(
    page_url: str, allowed: Iterable[str], want: str = "", fetch: Callable = None, min_score: int = 5, margin: int = 2, allow_private: bool = False
) -> dict:
    """-> dict(status: found|ambiguous|none|refused, url, candidates, reason). 'found' only when one PDF is clearly the best (or clearly the latest of equals)."""
    try:
        page = (fetch or (lambda u: safe_fetch(u, allowed, allow_private)))(page_url)
    except FetchRefused as e:
        return dict(status="refused", url=None, candidates=[], reason=str(e))
    if page["content_type"] == "application/pdf":
        return dict(status="found", url=page["url"], candidates=[], reason="the address is itself a PDF")
    cands = candidates(page["body"].decode("utf-8", "ignore"), page["url"], allowed, want)
    cands = sorted(cands, key=lambda c: (-c["score"]))
    good = [c for c in cands if c["score"] >= min_score]
    if not good:
        return dict(status="none", url=None, candidates=cands[:6], reason="no PDF link on the page looks like a bulk/corporate rate sheet")
    top = [c for c in good if c["score"] >= good[0]["score"] - margin]
    if len(top) == 1:
        return dict(status="found", url=top[0]["url"], candidates=good[:6], reason=f"best match (score {top[0]['score']})")
    dated = [c for c in top if c["date"]]
    if len(dated) == len(top) and len({c["date"] for c in dated}) == len(dated):
        latest = max(dated, key=lambda c: c["date"])
        return dict(
            status="found", url=latest["url"], candidates=good[:6], reason=f"latest of {len(top)} similar PDFs by the date in the file name ({latest['date']})"
        )
    return dict(status="ambiguous", url=None, candidates=top[:6], reason=f"{len(top)} PDFs look equally right - a person must choose")
