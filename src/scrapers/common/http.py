"""The one HTTPS download helper used by every scraper, the source agent and the connection check.

Corporate networks re-sign HTTPS with their own CA, which Python's certificate bundle does not trust. When that happens the
request is retried with the operating-system certificate store (truststore) - the same store Edge trusts.
Certificate verification is never switched off."""

import importlib.util
import ssl
import time

import requests
from requests.adapters import HTTPAdapter

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"


class _OSTrustAdapter(HTTPAdapter):
    def init_poolmanager(self, *a, **k):
        import truststore

        k["ssl_context"] = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        super().init_poolmanager(*a, **k)


# A bank site sometimes drops a connection at random ("ConnectionResetError 10054 - an existing connection was forcibly closed",
# Bank of Baroda does this now and then). That is not a time-out: waiting longer never helps, trying again on a NEW connection does.
RESET_WAITS_S = (1.5, 4.0, 9.0)  # pause before each further attempt: 4 attempts in all


def _transient(e: Exception) -> bool:
    """A dropped / reset connection or a time-out - worth another attempt. A certificate error is not (it has its own path)."""
    return isinstance(e, (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.ChunkedEncodingError)) and not isinstance(
        e, requests.exceptions.SSLError
    )


def fetch(url: str, timeout: float = 60, headers: dict[str, str] | None = None, stream: bool = False) -> requests.Response:
    """One GET (no status check). A reset or dropped connection is retried on a fresh connection (waits of 1.5, 4 and 9 s).
    On a certificate error, one retry through the operating-system certificate store."""
    hdr = {"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.9", **(headers or {})}
    for attempt in range(len(RESET_WAITS_S) + 1):
        try:
            with requests.Session() as session:  # a new connection every attempt, never a half-dead pooled one
                return session.get(url, headers=hdr, timeout=timeout, stream=stream)
        except requests.exceptions.SSLError:
            if importlib.util.find_spec("truststore") is None:
                raise RuntimeError(
                    "certificate problem behind the corporate proxy: run  pip install truststore  "
                    "(uses the Windows certificate store), or set REQUESTS_CA_BUNDLE to the bank's CA file"
                ) from None
            session = requests.Session()
            session.mount("https://", _OSTrustAdapter())
            return session.get(url, headers=hdr, timeout=timeout, stream=stream)
        except Exception as e:
            if not _transient(e) or attempt >= len(RESET_WAITS_S):
                raise
            time.sleep(RESET_WAITS_S[attempt])
    raise RuntimeError("unreachable")  # pragma: no cover


def get(url: str, timeout: float = 90, tries: int = 3, headers: dict[str, str] | None = None) -> requests.Response:
    """GET that must succeed: HTTP errors raise; a temporary problem (network, 429, 5xx) gets quiet retries (on top of fetch's connection retries)."""
    last = None
    for attempt in range(tries):
        try:
            r = fetch(url, timeout, headers)
            if r.status_code >= 500 or r.status_code == 429:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r
        except Exception as e:
            last = e
            if attempt + 1 < tries:
                time.sleep(3 * (attempt + 1))
    raise last
