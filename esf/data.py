"""Chargement et validation des données (yfinance, CSV, extras optionnels)."""
from __future__ import annotations

import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import events as ev_mod
from . import sources
from .config import TZ
from .health import Health


class DataError(RuntimeError):
    pass


@dataclass
class Bundle:
    """Toutes les données d'entrée du modèle.

    es      : barres horaires ES (index tz Europe/Paris, colonnes open high low close volume)
    ctx     : contexte quotidien connu à l'ouverture de la date (vix, vix_chg, dxy_chg, tnx_chg)
    nq      : clôtures horaires du Nasdaq future
    macro   : horodatages des publications macro (tz Europe/Paris)
    extras  : variables quotidiennes optionnelles (gamma des dealers, CAPE...), déjà décalées d'un jour
    events  : calendrier (time, name, impact, source) ; macro_hi : publications à fort impact
    bars5   : barres de 5 minutes récentes (microstructure estimée) ; last_quote : dernière cotation
    options : résumé de la chaîne SPX du jour (gamma, murs, grecques) ; health : état des sources
    """
    es: pd.DataFrame
    ctx: pd.DataFrame
    nq: pd.Series
    macro: pd.DatetimeIndex
    extras: pd.DataFrame | None
    source: str
    events: pd.DataFrame | None = None
    macro_hi: pd.DatetimeIndex | None = None
    bars5: pd.DataFrame | None = None
    last_quote: dict | None = None
    options: dict | None = None
    health: list = field(default_factory=list)


# ------------------------------------------------------------------ validation
def validate_es(es: pd.DataFrame) -> list[str]:
    """Retourne la liste des problèmes bloquants (liste vide = données saines)."""
    issues = []
    need = {"open", "high", "low", "close", "volume"}
    if not need.issubset(es.columns):
        return [f"colonnes manquantes : {sorted(need - set(es.columns))}"]
    for c in sorted(need):
        if not pd.api.types.is_numeric_dtype(es[c]):
            issues.append(f"colonne {c} non numérique")
    if issues:
        return issues
    if (es["volume"].fillna(0) < 0).any():
        issues.append("volumes négatifs")
    if len(es) < 500:
        issues.append(f"historique trop court ({len(es)} barres)")
    if not es.index.is_monotonic_increasing:
        issues.append("index non trié")
    if es.index.has_duplicates:
        issues.append("horodatages dupliqués")
    if es.index.tz is None:
        issues.append("index sans fuseau horaire")
    if es[["open", "high", "low", "close"]].isna().any().any():
        issues.append("valeurs manquantes dans les prix")
    if (es[["open", "high", "low", "close"]] <= 0).any().any():
        issues.append("prix négatifs ou nuls")
    if (es["high"] < es["low"]).any():
        issues.append("barres avec high < low")
    return issues


def data_warnings(es: pd.DataFrame, jump: float = 0.06) -> list[str]:
    """Anomalies non bloquantes : sauts de prix douteux entre deux barres consécutives (mauvais tick
    ou roulement mal raccordé) et barres sans volume. Elles faussent la volatilité apprise."""
    out = []
    c = es["close"]
    gap_ok = es.index.to_series().diff() <= pd.Timedelta(hours=4)
    r = np.log(c).diff().abs()
    n = int(((r > jump) & gap_ok).sum())
    if n:
        out.append(f"{n} saut(s) de prix supérieur(s) à {jump:.0%} entre barres consécutives : mauvais tick ou roulement ?")
    z = int((es["volume"].fillna(0) == 0).sum())
    if z > 0.05 * len(es):
        out.append(f"{z} barres sans volume ({z / len(es):.0%}) : source incomplète ?")
    return out


# ------------------------------------------------------------------ yfinance
def _dl(ticker: str, interval: str, period: str, retries: int = 3, pause: float = 4.0) -> pd.DataFrame:
    """Télécharge un historique Yahoo Finance, avec réessais (limitation de débit, coupures)."""
    try:
        import yfinance as yf
    except ImportError as e:  # pragma: no cover
        raise DataError("yfinance n'est pas installé : pip install yfinance") from e
    d, why = None, "réponse vide"
    for k in range(retries):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                d = yf.download(ticker, interval=interval, period=period,
                                auto_adjust=False, progress=False)
            if d is not None and not d.empty:
                break
            d = None
        except Exception as e:  # noqa: BLE001 - réseau, limitation de débit, format
            why = f"{type(e).__name__}: {e}"
            d = None
        if k < retries - 1:
            time.sleep(pause * (k + 1))
    if d is None:
        raise DataError(f"aucune donnée reçue pour {ticker} ({interval}, {period}) : {why}")
    if isinstance(d.columns, pd.MultiIndex):
        d.columns = d.columns.get_level_values(0)
    d.columns = [str(c).lower() for c in d.columns]
    return d


# ------------------------------------------------------------------ qualité des barres
def _third_friday(year: int, month: int) -> pd.Timestamp:
    d = pd.Timestamp(year=year, month=month, day=1)
    return d + pd.Timedelta(days=(4 - d.dayofweek) % 7 + 14)


def fix_roll_gaps(es: pd.DataFrame, min_gap: float = 0.0025, window_days: int = 12,
                  mult: float = 8.0) -> tuple[pd.DataFrame, list[dict]]:
    """Corrige les sauts de roulement du contrat continu (ES=F n'est pas ajusté).

    Autour de chaque échéance trimestrielle (3e vendredi de mars, juin, septembre,
    décembre), on cherche l'écart ouverture / clôture précédente le plus grand entre
    deux barres consécutives. S'il dépasse `min_gap` et `mult` fois l'écart médian,
    on le traite comme un roulement et on ajuste toutes les barres antérieures de
    façon multiplicative. Sans cela, le saut (souvent 0,5 à 1 %) fausse la volatilité
    et les rendements calculés sur la fenêtre de variables.
    Retourne les barres corrigées et la liste des ajustements (pour le journal).
    """
    es = es.copy()
    one_hour = pd.Timedelta(hours=1)
    consecutive = es.index.to_series().diff() == one_hour
    prev_close = es["close"].shift(1)
    gap = (es["open"] / prev_close - 1).where(consecutive.to_numpy())
    med = float(gap.abs().median()) if gap.notna().any() else 0.0
    found = []
    for y in range(es.index[0].year, es.index[-1].year + 1):
        for m in (3, 6, 9, 12):
            exp = _third_friday(y, m)
            lo = (exp - pd.Timedelta(days=window_days)).tz_localize(TZ)
            hi = (exp + pd.Timedelta(days=1)).tz_localize(TZ)
            g = gap[(gap.index >= lo) & (gap.index < hi)].dropna()
            if g.empty:
                continue
            t = g.abs().idxmax()
            if abs(g[t]) > max(min_gap, mult * med):
                found.append((t, float(es.at[t, "open"] / prev_close.at[t])))
    cols = ["open", "high", "low", "close"]
    for t, ratio in found:
        es.loc[es.index < t, cols] = es.loc[es.index < t, cols] * ratio
    return es, [{"at": t.isoformat(), "ratio": r} for t, r in found]


def merge_history(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    """Fusionne l'historique en cache et le téléchargement récent (le récent l'emporte).
    Permet de dépasser la limite de 730 jours des barres horaires de Yahoo avec le temps."""
    if old is None or old.empty:
        return new.sort_index()
    both = pd.concat([old, new])
    both = both[~both.index.duplicated(keep="last")]
    return both.sort_index()


def _read_cache(path: str | Path | None) -> pd.DataFrame | None:
    if path is None or not Path(path).exists():
        return None
    try:
        d = pd.read_csv(path)
        ts = pd.to_datetime(d.pop("datetime"), utc=True)
        d.index = pd.DatetimeIndex(ts).tz_convert(TZ)
        return d[["open", "high", "low", "close", "volume"]].astype(float)
    except Exception:  # noqa: BLE001 - un cache abîmé ne doit pas bloquer le pipeline
        return None


def _write_cache(path: str | Path | None, es: pd.DataFrame) -> None:
    if path is None:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    es.to_csv(p, index_label="datetime")


TERM_COLS = ["ts_9d", "ts_3m", "ts_6m", "vvix", "skew_idx", "vix1d"]


def _ctx_from_daily(vix, dxy, tnx, term: pd.DataFrame | None) -> pd.DataFrame:
    """Contexte quotidien connu à l'ouverture (valeurs de la veille : aucune fuite)."""
    ctx = pd.DataFrame({
        "vix": vix, "vix_chg": vix.diff(),
        "dxy_chg": dxy.pct_change() if dxy is not None else 0.0,
        "tnx_chg": tnx.diff() if tnx is not None else 0.0,
    })
    if term is not None and len(term):
        t = term.reindex(ctx.index)
        for k, col in (("vix9d", "ts_9d"), ("vix3m", "ts_3m"), ("vix6m", "ts_6m")):
            if k in t:
                ctx[col] = t[k] / vix - 1
        if "vix1d" in t:
            ctx["vix1d"] = t["vix1d"]
        if "vvix" in t:
            ctx["vvix"] = t["vvix"]
        if "skew" in t:
            ctx["skew_idx"] = t["skew"]
    return ctx.shift(1)


def load_live(cache_path: str | Path | None = "data/cache/es_1h.csv.gz",
              cache5_path: str | Path | None = "data/cache/es_5m.csv.gz",
              fix_rolls: bool = True, now: pd.Timestamp | None = None,
              snapshot_path: str | Path | None = "data/options_history.csv",
              with_options: bool = True) -> Bundle:
    """Données réelles : ES 1 h (730 jours max, prolongés par le cache), ES 5 min (60 jours,
    cache), VIX et sa structure par terme, dollar, taux, Nasdaq, calendrier, options SPX.
    Tout ce qui est optionnel est tolérant aux pannes ; seuls l'ES et le VIX sont indispensables."""
    health = Health()
    now = now if now is not None else pd.Timestamp.now(tz=TZ)

    # --- ES 1 h (indispensable) : Yahoo + cache, repli sur le cache seul
    cached = _read_cache(cache_path)
    try:
        es = _dl("ES=F", "1h", "730d")
        es.index = pd.DatetimeIndex(es.index).tz_convert(TZ)
        es = es[["open", "high", "low", "close", "volume"]].dropna()
        es = es[~es.index.duplicated(keep="last")].sort_index()
        es = merge_history(cached, es)   # barres brutes, avant correction
        _write_cache(cache_path, es)
        health.ok("es", "ES (barres 1 h)", "Yahoo Finance + cache", rows=int(len(es)),
                  asof=es.index[-1].strftime("%d/%m %H:%M"))
    except DataError as e:
        if cached is None or len(cached) < 500:
            raise
        es = cached
        health.warn("es", "ES (barres 1 h)", f"Yahoo indisponible, cache utilisé : {e}"[:160],
                    rows=int(len(es)), asof=es.index[-1].strftime("%d/%m %H:%M"), fallback="cache")
    rolls = []
    if fix_rolls:
        es, rolls = fix_roll_gaps(es)
    health.ok("roll", "Roulement du contrat continu",
              f"{len(rolls)} saut(s) corrigé(s) sur l'historique" if rolls else "aucun saut détecté",
              rows=len(rolls))

    # --- ES 5 min (optionnel) : microstructure estimée et prix de référence frais
    b5c = _read_cache(cache5_path)
    bars5 = b5c
    try:
        b5 = _dl("ES=F", "5m", "60d")
        b5.index = pd.DatetimeIndex(b5.index).tz_convert(TZ)
        b5 = b5[["open", "high", "low", "close", "volume"]].dropna()
        b5 = b5[~b5.index.duplicated(keep="last")].sort_index()
        bars5 = merge_history(b5c, b5)
        bars5 = bars5[bars5.index >= bars5.index[-1] - pd.Timedelta(days=120)]
        _write_cache(cache5_path, bars5)
        health.ok("bars5", "ES (barres 5 min)", "Yahoo Finance + cache (60 jours par appel)",
                  rows=int(len(bars5)), asof=bars5.index[-1].strftime("%d/%m %H:%M"))
    except DataError as e:
        health.warn("bars5", "ES (barres 5 min)", f"indisponible : {e}"[:160],
                    rows=0 if bars5 is None else int(len(bars5)),
                    fallback="cache" if bars5 is not None else "aucun")
    last_quote = None
    if bars5 is not None and len(bars5):
        last_quote = {"price": float(bars5["close"].iloc[-1]),
                      "time": (bars5.index[-1] + pd.Timedelta(minutes=5)).isoformat(),
                      "source": "dernière barre 5 min"}

    # --- VIX (indispensable), dollar, taux : Yahoo -> CBOE -> FRED
    vix, src, errs = sources.daily_close("^VIX", "VIX", "VIXCLS", _dl)
    if vix is None:
        raise DataError("VIX introuvable (Yahoo, CBOE, FRED) : " + " ; ".join(errs))
    dxy, s2, _ = sources.daily_close("DX-Y.NYB", None, "DTWEXBGS", _dl)
    tnx, s3, _ = sources.daily_close("^TNX", None, "DGS10", _dl)
    miss = [n for n, v in (("dollar", dxy), ("taux 10 ans", tnx)) if v is None]
    if miss:
        health.warn("macro_daily", "VIX, dollar, taux", f"manquants (neutralisés) : {', '.join(miss)}",
                    asof=vix.index[-1].strftime("%d/%m/%Y"), fallback="valeur neutre")
    else:
        health.ok("macro_daily", "VIX, dollar, taux", f"VIX : {src} ; dollar : {s2} ; taux : {s3}",
                  rows=int(len(vix)), asof=vix.index[-1].strftime("%d/%m/%Y"))
    term = sources.fetch_term_structure(_dl, health)
    ctx = _ctx_from_daily(vix, dxy, tnx, term)

    # --- Nasdaq (optionnel : sans lui, rendement relatif neutre)
    try:
        nq = _dl("NQ=F", "1h", "730d")["close"]
        nq.index = pd.DatetimeIndex(nq.index).tz_convert(TZ)
        nq = nq[~nq.index.duplicated(keep="last")].sort_index()
    except DataError as e:
        nq = es["close"].copy()
        health.warn("nq", "Nasdaq (NQ)", f"indisponible, rendement relatif neutralisé : {e}"[:140],
                    fallback="neutre")

    # --- calendrier, options
    events = ev_mod.build_events(es.index[0], now + pd.Timedelta(days=30), health=health)
    macro, macro_hi = ev_mod.to_indexes(events)
    ref_px = last_quote["price"] if last_quote else float(es["close"].iloc[-1])
    options = sources.fetch_options(now, ref_px, snapshot_path, health) if with_options else None
    return Bundle(es=es, ctx=ctx, nq=nq, macro=macro, extras=load_extras(options_path=snapshot_path),
                  source="live", events=events, macro_hi=macro_hi, bars5=bars5,
                  last_quote=last_quote, options=options, health=health.to_list())


# ------------------------------------------------------------------ CSV
def _read_es_csv(path: str | Path) -> pd.DataFrame:
    d = pd.read_csv(path)
    d.columns = [c.strip().lower() for c in d.columns]
    tcol = next((c for c in ("datetime", "timestamp", "date", "time") if c in d.columns), None)
    if tcol is None:
        raise DataError("le CSV ES doit avoir une colonne datetime")
    ts = pd.to_datetime(d[tcol], utc=True)
    d = d.drop(columns=[tcol]).set_index(pd.DatetimeIndex(ts).tz_convert(TZ))
    return d[["open", "high", "low", "close", "volume"]].sort_index()


def load_csv(es_csv: str | Path, ctx_csv: str | Path | None = None,
             nq_csv: str | Path | None = None) -> Bundle:
    """Données depuis des exports (Tradovate, NinjaTrader, Databento).

    es_csv  : datetime (ISO, UTC ou avec fuseau), open, high, low, close, volume — barres 1h
    ctx_csv : date, vix, dxy, tnx (quotidien) — requis
    nq_csv  : même format que es_csv — optionnel (sinon rendement relatif Nasdaq neutre)
    """
    es = _read_es_csv(es_csv)
    if ctx_csv is None:
        raise DataError("ctx_csv (date, vix, dxy, tnx) est requis en mode CSV")
    c = pd.read_csv(ctx_csv, parse_dates=["date"]).set_index("date").sort_index()
    c.index = pd.DatetimeIndex(c.index).tz_localize(None).normalize()
    ctx = pd.DataFrame({
        "vix": c["vix"], "vix_chg": c["vix"].diff(),
        "dxy_chg": c["dxy"].pct_change(), "tnx_chg": c["tnx"].diff(),
    }).shift(1)
    nq = _read_es_csv(nq_csv)["close"] if nq_csv else es["close"].copy()
    health = Health()
    events = ev_mod.build_events(es.index[0], es.index[-1] + pd.Timedelta(days=30), health=health, live=False)
    macro, macro_hi = ev_mod.to_indexes(events)
    health.ok("es", "ES (CSV)", "export fourni", rows=int(len(es)), asof=es.index[-1].strftime("%d/%m %H:%M"))
    return Bundle(es=es, ctx=ctx, nq=nq, macro=macro, extras=load_extras(), source="csv",
                  events=events, macro_hi=macro_hi, health=health.to_list())


# ------------------------------------------------------------------ optionnels
def load_macro(path: str | Path = "macro.csv") -> pd.DatetimeIndex:
    """Publications macro : CSV avec une colonne `datetime` (heure de Paris)."""
    p = Path(path)
    if not p.exists():
        return pd.DatetimeIndex([], tz=TZ)
    m = pd.to_datetime(pd.read_csv(p)["datetime"], utc=False, errors="coerce")
    if m.dt.tz is None:
        # Heures ambiguës ou inexistantes (nuits de changement d'heure) : ignorées plutôt que bloquantes.
        m = m.dt.tz_localize(TZ, ambiguous="NaT", nonexistent="NaT")
    m = m.dropna()
    return pd.DatetimeIndex(m).tz_convert(TZ).sort_values()


def load_extras(path: str | Path = "data/extras.csv",
                options_path: str | Path | None = "data/options_history.csv") -> pd.DataFrame | None:
    """Variables quotidiennes optionnelles : `data/extras.csv` (vos données : CAPE, PER...) et
    l'historique d'instantanés d'options construit automatiquement (gamma, murs, skew).
    Chaque valeur est décalée d'une ligne avant usage : on ne voit que la veille."""
    from .optionsdata import load_history_features
    parts = []
    p = Path(path)
    if p.exists():
        d = pd.read_csv(p, parse_dates=["date"]).set_index("date").sort_index()
        d.index = pd.DatetimeIndex(d.index).tz_localize(None).normalize()
        d = d.select_dtypes(include=[np.number]).add_prefix("x_")
        if d.shape[1]:
            parts.append(d)
    if options_path:
        oh = load_history_features(options_path)
        if oh is not None and len(oh):
            parts.append(oh)
    if not parts:
        return None
    return pd.concat(parts, axis=1).sort_index().shift(1)
