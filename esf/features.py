"""Construction des variables et des cibles, créneau par créneau.

Règle d'or : les variables d'un créneau qui démarre à t0 n'utilisent QUE des
données strictement antérieures à t0 (tests dans tests/test_features.py).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import META_COLS, TARGET_COLS, TZ, WINDOWS, WindowSpec
from .data import TERM_COLS, Bundle
from .events import is_fomc_day
from .micro import bar_micro, micro5_features, micro_features

LOOKBACK = 480      # barres horaires examinées (~ 4 semaines de séances)
MIN_BARS = 240
MAX_GAP = pd.Timedelta(hours=3)


def at_hour(day: pd.Timestamp, hour: int) -> pd.Timestamp:
    """Heure locale `hour` du jour `day` (gère les changements d'heure)."""
    d = pd.Timestamp(day)
    d = d.tz_localize(TZ) if d.tzinfo is None else d.tz_convert(TZ)
    return pd.Timestamp(year=d.year, month=d.month, day=d.day, hour=hour, tz=TZ)


def _log_returns(close: pd.Series) -> pd.Series:
    """Rendements log horaires ; les sauts de calendrier (week-ends, fermetures) sont écartés."""
    r = np.log(close).diff()
    gap = close.index.to_series().diff() > MAX_GAP
    return r.mask(gap.to_numpy()).dropna()


def volume_profile(past: pd.DataFrame, bins: int = 40) -> tuple[float, float, float]:
    """POC, VAH, VAL (zone de valeur à 70 %) du profil de volume."""
    tp = ((past["high"] + past["low"] + past["close"]) / 3).to_numpy()
    w = past["volume"].to_numpy(dtype=float)
    if w.sum() <= 0:
        w = np.ones_like(w)
    hist, edges = np.histogram(tp, bins=bins, weights=w)
    mid = (edges[:-1] + edges[1:]) / 2
    poc = float(mid[hist.argmax()])
    order = np.argsort(hist)[::-1]
    cum = np.cumsum(hist[order]) / hist.sum()
    va = mid[order[: np.searchsorted(cum, 0.70) + 1]]
    return poc, float(va.max()), float(va.min())


def _any_between(idx: pd.DatetimeIndex, a: pd.Timestamp, b: pd.Timestamp) -> int:
    if len(idx) == 0:
        return 0
    return int(idx.searchsorted(b, side="left") > idx.searchsorted(a, side="left"))


def _micro_series(bundle: Bundle) -> pd.DataFrame:
    """Microstructure par barre, calculée une fois par jeu de données (sans fuite : par barre)."""
    key = (len(bundle.es), bundle.es.index[-1])
    cached = getattr(bundle, "_micro_cache", None)
    if cached is None or cached[0] != key:
        cached = (key, bar_micro(bundle.es))
        bundle._micro_cache = cached
    return cached[1]


def window_features(bundle: Bundle, t0: pd.Timestamp, win: WindowSpec):
    """Variables + niveaux pour un créneau démarrant à t0. None si données insuffisantes."""
    es = bundle.es
    i = es.index.searchsorted(t0, side="left")  # barres strictement avant t0 : [0, i)
    if i < MIN_BARS:
        return None
    past = es.iloc[max(0, i - LOOKBACK): i]
    close = past["close"]
    last = float(close.iloc[-1])
    lr = _log_returns(close)
    if len(lr) < 200:
        return None
    n = win.hours
    scale = np.sqrt(n)

    # --- volatilité (Q1) : HAR-RV (jour, semaine, mois), EWMA, saisonnalité du créneau
    rv_d = lr.tail(24).std(ddof=0) * scale
    rv_w = lr.tail(120).std(ddof=0) * scale
    rv_m = lr.std(ddof=0) * scale
    ewma = np.sqrt((lr ** 2).ewm(alpha=0.06, adjust=False).mean().iloc[-1]) * scale
    seas = lr[(lr.index.hour >= win.h0) & (lr.index.hour < win.h1)]
    seas_rv = np.sqrt((seas ** 2).mean()) * scale if len(seas) >= 10 else rv_w

    # --- niveaux clés (Q2)
    p24 = past.tail(24)
    tp24 = (p24["high"] + p24["low"] + p24["close"]) / 3
    vsum = float(p24["volume"].sum())
    vwap = float((tp24 * p24["volume"]).sum() / vsum) if vsum > 0 else float(tp24.mean())
    H, L, C = float(p24["high"].max()), float(p24["low"].min()), float(p24["close"].iloc[-1])
    P = (H + L + C) / 3
    R1, S1 = 2 * P - L, 2 * P - H
    poc, vah, val = volume_profile(past)

    # --- tendance multi-horizons (Q5)
    ema = lambda k: float(close.ewm(span=k).mean().iloc[-1])  # noqa: E731

    # --- contexte quotidien : VIX implicite (Q1), dollar, taux
    day = pd.Timestamp(t0).tz_convert(TZ).tz_localize(None).normalize()
    ctx = bundle.ctx.loc[:day]
    if ctx.empty:
        return None
    c = ctx.iloc[-1]
    if c[["vix", "vix_chg", "dxy_chg", "tnx_chg"]].isna().any():
        return None
    vix_move = float(c["vix"]) / 100 * np.sqrt(n / (252 * 24))  # mouvement ±1σ implicite

    # --- Nasdaq relatif (Q5)
    nq = bundle.nq
    j = nq.index.searchsorted(t0, side="left")
    r6 = last / float(close.iloc[-7]) - 1
    nq_rel = (float(nq.iloc[j - 1] / nq.iloc[j - 7] - 1) - r6) if j >= 7 else 0.0

    # --- calendrier macro (Q3)
    t1 = at_hour(t0, win.h1) if t0.hour == win.h0 else t0 + pd.Timedelta(hours=n)
    d0 = at_hour(t0, 0)
    mac_win = _any_between(bundle.macro, t0, t1)
    mac_day = _any_between(bundle.macro, d0, d0 + pd.Timedelta(days=1))
    hi = bundle.macro_hi if bundle.macro_hi is not None else bundle.macro
    mac_hi_win = _any_between(hi, t0, t1)
    mac_hi_day = _any_between(hi, d0, d0 + pd.Timedelta(days=1))

    feats = {
        "win_us": int(win.id == "US"), "dow": int(t0.dayofweek),
        "r1": last / float(close.iloc[-2]) - 1, "r6": r6, "r24": last / float(close.iloc[-25]) - 1,
        "rv_d": rv_d, "rv_w": rv_w, "rv_m": rv_m, "rv_ratio": rv_d / rv_w, "rv_trend": rv_w / rv_m,
        "ewma_vol": ewma, "seas_rv": seas_rv,
        "vix": float(c["vix"]), "vix_chg": float(c["vix_chg"]), "vix_move": vix_move,
        "rv_vs_vix": rv_d / vix_move,
        "d_vwap": last / vwap - 1, "d_pivot": last / P - 1, "d_r1": last / R1 - 1,
        "d_s1": last / S1 - 1, "d_poc": last / poc - 1, "d_vah": last / vah - 1,
        "d_val": last / val - 1,
        "trend_fast": ema(12) / ema(48) - 1, "trend_slow": ema(24) / ema(96) - 1,
        "dxy_chg": float(c["dxy_chg"]), "tnx_chg": float(c["tnx_chg"]), "nq_rel": nq_rel,
        "macro_win": mac_win, "macro_day": mac_day,
        "macro_hi_win": mac_hi_win, "macro_hi_day": mac_hi_day, "fomc_day": is_fomc_day(day),
    }
    # structure par terme du VIX : colonnes optionnelles (NaN si la source manque)
    for k in TERM_COLS:
        feats[k] = float(c[k]) if k in c.index and pd.notna(c[k]) else np.nan
    # volatilité implicite à 1 jour : mouvement attendu du créneau, même convention que le VIX
    v1 = feats.get("vix1d", np.nan)
    feats["vix1d_move"] = float(v1) / 100 * np.sqrt(n / (252 * 24)) if pd.notna(v1) else np.nan
    feats["vix1d_vs_vix"] = float(v1) / float(c["vix"]) - 1 if pd.notna(v1) else np.nan
    feats["rv_vs_vix1d"] = rv_d / feats["vix1d_move"] if pd.notna(v1) else np.nan
    # microstructure estimée (1 h : tout l'historique ; 5 min : fenêtre récente)
    feats.update(micro_features(_micro_series(bundle), es, i))
    feats.update(micro5_features(bundle.bars5, t0))
    if bundle.extras is not None and len(bundle.extras):
        ex = bundle.extras.loc[:day]
        if len(ex) and (day - ex.index[-1]) <= pd.Timedelta(days=5):   # valeur périmée : ignorée
            feats.update({k: (float(v) if pd.notna(v) else np.nan) for k, v in ex.iloc[-1].items()})
    levels = {"last": last, "vwap": vwap, "pivot": P, "r1": R1, "s1": S1,
              "poc": poc, "vah": vah, "val": val}
    return feats, levels


def window_targets(es: pd.DataFrame, t0: pd.Timestamp, win: WindowSpec):
    """Cibles réalisées d'un créneau, ou None si le créneau n'est pas complet dans les données."""
    t1 = at_hour(t0, win.h1)
    i0 = es.index.searchsorted(t0, side="left")
    i1 = es.index.searchsorted(t1, side="left")
    if i0 < 1 or i1 - i0 < win.hours:
        return None
    if es.index[i0] - es.index[i0 - 1] > MAX_GAP:
        return None  # pas de prix de référence récent (fermeture)
    w = es.iloc[i0:i1]
    entry = float(es["close"].iloc[i0 - 1])
    end = float(w["close"].iloc[-1])
    return {
        "entry": entry, "t_end": t1,
        "y_ret": end / entry - 1, "y_up": int(end > entry),
        "y_range": float(w["high"].max() - w["low"].min()) / entry,
        "y_maxup": float(w["high"].max()) / entry - 1,
        "y_maxdn": float(w["low"].min()) / entry - 1,
    }


def build_dataset(bundle: Bundle, windows=None) -> pd.DataFrame:
    """Un enregistrement par créneau historique : variables + cibles + métadonnées."""
    windows = windows or WINDOWS
    es = bundle.es
    days = pd.DatetimeIndex(es.index.normalize().unique())
    rows = []
    for day in days:
        for win in windows.values():
            t0 = at_hour(day, win.h0)
            if t0.dayofweek >= 5:
                continue
            tg = window_targets(es, t0, win)
            if tg is None:
                continue
            f = window_features(bundle, t0, win)
            if f is None:
                continue
            row = dict(f[0])
            row.update(tg)
            row.update({"t0": t0, "window": win.id})
            rows.append(row)
    if not rows:
        raise ValueError("aucun créneau exploitable : vérifier les données")
    ds = pd.DataFrame(rows).set_index("t0").sort_index()
    return ds


def feature_columns(ds: pd.DataFrame) -> list[str]:
    return [c for c in ds.columns if c not in TARGET_COLS and c not in META_COLS]
