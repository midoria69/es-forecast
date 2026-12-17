"""Sources de données secondaires avec chaîne de repli : Yahoo -> CBOE -> FRED.

Chaque fonction est tolérante : une source en échec est notée dans le journal de santé et le
pipeline continue avec ce qui reste. Rien ici ne doit pouvoir empêcher une publication.
"""
from __future__ import annotations

import io
from typing import Callable

import numpy as np
import pandas as pd

from . import net
from . import optionsdata as od
from .health import Health

CBOE_CSV = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{name}_History.csv"
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}"

# clé -> (ticker Yahoo, fichier CBOE, série FRED)
TERM_SERIES = {
    "vix1d": ("^VIX1D", "VIX1D", None),      # volatilité implicite à 1 jour (existe depuis avril 2023)
    "vix9d": ("^VIX9D", "VIX9D", None),
    "vix3m": ("^VIX3M", "VIX3M", None),
    "vix6m": ("^VIX6M", "VIX6M", None),
    "vvix": ("^VVIX", "VVIX", None),
    "skew": ("^SKEW", "SKEW", None),
}


def parse_series_csv(text: str, prefer=("close",)) -> pd.Series:
    d = pd.read_csv(io.StringIO(text))
    dates = pd.to_datetime(d.iloc[:, 0], errors="coerce")
    col = next((c for c in d.columns[1:] if c.lower() in prefer), d.columns[-1])
    s = pd.to_numeric(d[col], errors="coerce")
    s.index = pd.DatetimeIndex(dates).normalize()
    s = s[~s.index.isna()].dropna()
    s = s[~s.index.duplicated(keep="last")].sort_index()
    if s.empty:
        raise ValueError("série vide")
    return s


def cboe_series(name: str, fetch_text: Callable[[str], str] | None = None) -> pd.Series:
    f = fetch_text or net.fetch_text
    return parse_series_csv(f(CBOE_CSV.format(name=name)))


def fred_series(sid: str, fetch_text: Callable[[str], str] | None = None) -> pd.Series:
    f = fetch_text or net.fetch_text
    return parse_series_csv(f(FRED_CSV.format(sid=sid)), prefer=(sid.lower(),))


def daily_close(yahoo: str, cboe: str | None, fred: str | None, dl: Callable,
                fetch_text: Callable[[str], str] | None = None) -> tuple[pd.Series | None, str, list[str]]:
    """Série quotidienne de clôtures. Retourne (série, source utilisée, erreurs rencontrées)."""
    errors: list[str] = []
    try:
        s = dl(yahoo, "1d", "3y")["close"].dropna()
        s.index = pd.DatetimeIndex(s.index).tz_localize(None).normalize()
        if len(s):
            return s[~s.index.duplicated(keep="last")], "Yahoo", errors
    except Exception as e:  # noqa: BLE001
        errors.append(f"Yahoo {yahoo}: {type(e).__name__}")
    if cboe:
        try:
            return cboe_series(cboe, fetch_text), "CBOE", errors
        except Exception as e:  # noqa: BLE001
            errors.append(f"CBOE {cboe}: {type(e).__name__}")
    if fred:
        try:
            return fred_series(fred, fetch_text), "FRED", errors
        except Exception as e:  # noqa: BLE001
            errors.append(f"FRED {fred}: {type(e).__name__}")
    return None, "aucune", errors


def fetch_term_structure(dl: Callable, health: Health,
                         fetch_text: Callable[[str], str] | None = None) -> pd.DataFrame:
    """VIX 1 jour / 9 jours / 3 mois / 6 mois, VVIX et SKEW. Colonnes absentes si la source manque."""
    cols, used, missing = {}, set(), []
    for key, (ytk, cb, fr) in TERM_SERIES.items():
        s, src, _ = daily_close(ytk, cb, fr, dl, fetch_text)
        if s is None:
            missing.append(key)
        else:
            cols[key] = s
            used.add(src)
    if not cols:
        health.fail("term", "Structure par terme du VIX", "aucune série disponible (Yahoo, CBOE)")
        return pd.DataFrame()
    df = pd.DataFrame(cols)
    asof = df.index.max().strftime("%d/%m/%Y")
    if missing:
        health.warn("term", "Structure par terme du VIX",
                    f"séries manquantes : {', '.join(missing)} ; sources : {', '.join(sorted(used))}",
                    rows=int(len(df)), asof=asof)
    else:
        health.ok("term", "Structure par terme du VIX", f"sources : {', '.join(sorted(used))}",
                  rows=int(len(df)), asof=asof)
    return df


def fetch_options(now: pd.Timestamp, es_price: float | None, hist_path, health: Health,
                  fetch_json: Callable[[str], dict] | None = None, yahoo: Callable[[], dict] | None = None) -> dict | None:
    """Chaîne SPX de CBOE -> exposition gamma, grecques agrégées, murs ; enregistre l'instantané."""
    try:
        summary = od.fetch_summary(now, fetch_json, yahoo)
    except Exception as e:  # noqa: BLE001
        health.fail("options", "Options SPX (gamma, murs)", f"indisponible : {type(e).__name__}: {e}"[:160])
        return None
    basis = float(es_price - summary["spot"]) if es_price else 0.0
    summary["basis"] = basis
    for k in ("flip", "call_wall", "put_wall"):
        summary[k + "_es"] = summary[k] + basis if summary.get(k) is not None else None
    try:
        od.append_snapshot(hist_path, summary, now)
    except Exception as e:  # noqa: BLE001
        health.warn("options", "Options SPX (gamma, murs)", f"calculé mais instantané non enregistré ({e})"[:160])
        return summary
    chk = summary.get("check") or {}
    msg = f"{summary['n_options']} contrats ({summary.get('source', 'CBOE')}, différé) ; grecques : {summary.get('greeks_source', '?')}"
    if chk.get("gex_gap_pct") is not None:
        msg += f" ; contrôle Black-76 : {chk['verdict']} (écart GEX {chk['gex_gap_pct']:.1f} %)"
    if summary.get("source") == "Yahoo" and summary.get("fallback_errors"):
        health.warn("options", "Options SPX (gamma, murs)", ("repli Yahoo après " + summary["fallback_errors"][0] + " ; " + msg)[:220],
                    rows=summary["n_options"], asof=now.strftime("%d/%m %H:%M"))
    else:
        health.ok("options", "Options SPX (gamma, murs)", msg[:220], rows=summary["n_options"], asof=now.strftime("%d/%m %H:%M"))
    return summary


_ = np
