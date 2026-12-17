"""Accès réseau minimal (bibliothèque standard) pour les sources hors Yahoo : CBOE, FRED.

Une seule fonction de téléchargement, facile à remplacer dans les tests.
"""
from __future__ import annotations

import json
import ssl
import time
from urllib.request import Request, urlopen

UA = "Mozilla/5.0 (compatible; esf/1.1; +https://github.com)"


class NetError(RuntimeError):
    pass


def _context() -> ssl.SSLContext:
    try:  # les installations python.org sur Mac n'ont pas toujours les certificats système
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        return ssl.create_default_context()


BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Origin": "https://www.cboe.com",
    "Referer": "https://www.cboe.com/",
}


def fetch(url: str, timeout: float = 25.0, retries: int = 3, pause: float = 3.0,
          headers: dict | None = None) -> bytes:
    last: Exception | None = None
    ctx = _context()
    for k in range(retries):
        try:
            req = Request(url, headers=headers or {"User-Agent": UA, "Accept": "*/*"})
            with urlopen(req, timeout=timeout, context=ctx) as r:  # noqa: S310 - URL fixée par le code
                return r.read()
        except Exception as e:  # noqa: BLE001 - réseau, certificat, HTTP
            last = e
            if k < retries - 1:
                time.sleep(pause * (k + 1))
    raise NetError(f"{url} : {type(last).__name__}: {last}")


def fetch_json(url: str, **kw):
    raw = fetch(url, **kw)
    try:
        return json.loads(raw)
    except ValueError as e:
        raise NetError(f"{url} : réponse non JSON ({e})") from e


def fetch_text(url: str, **kw) -> str:
    return fetch(url, **kw).decode("utf-8", errors="replace")
