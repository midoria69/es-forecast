"""Variables de direction. Toutes sont calculées avec des données STRICTEMENT antérieures à t0
(+ le prix de référence, lui-même connu à t0)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..micro import M5_COLS, M_COLS
from . import config as C
from .volprofile import previous_session, session_bounds

M1_COLS = ["win_us", "r1", "r3", "r6", "gap", "vix", "vix_chg", "ts_3m", "macro_hi_win"]
M2_COLS = M1_COLS + ["r24", "rv_ratio", "rv_trend", "trend_fast", "trend_slow", "d_vwap", "d_poc",
                     "d_vah", "d_val", "dow", "macro_hi_day", "fomc_day", "vix1d_vs_vix", "nq_rel",
                     "dxy_chg", "tnx_chg"] + M_COLS + M5_COLS
M3_COLS = ["m3_mom1h", "m3_mom3h", "m3_dist_ma", "m3_vs_prev", "m3_vs_poc", "m3_vs_vpoc"]
# Signe a priori de chaque composante du score (fixé avant tout résultat) :
# momentum : + ; distance à la moyenne, au clôture précédente, au POC et au VPOC : - (retour vers le niveau).
M3_SIGNS = {"m3_mom1h": 1.0, "m3_mom3h": 1.0, "m3_dist_ma": -1.0, "m3_vs_prev": -1.0,
            "m3_vs_poc": -1.0, "m3_vs_vpoc": -1.0}


def prev_close(es: pd.DataFrame, t0: pd.Timestamp):
    """Clôture de la dernière séance régulière (16h New York) terminée avant t0, d'après les barres 1 h."""
    t0u = pd.Timestamp(t0).tz_convert(C.SESSION_TZ)
    day = t0u.normalize().tz_localize(None)
    for k in range(0, 7):
        d = day - pd.Timedelta(days=k)
        if d.dayofweek >= 5:
            continue
        _, c = session_bounds(d)
        if c > t0u:
            continue
        i = es.index.searchsorted(c.tz_convert(es.index.tz) - pd.Timedelta(hours=1), side="right") - 1
        if i >= 0 and (c.tz_convert(es.index.tz) - es.index[i]) <= pd.Timedelta(hours=3):
            return float(es["close"].iloc[i])
    return np.nan


def extra_features(es: pd.DataFrame, bars5: pd.DataFrame | None, t0: pd.Timestamp, ref: float) -> dict:
    """Variables absentes du jeu de base : rendement 3 barres, écart à la clôture, composantes du modèle 3."""
    i = es.index.searchsorted(t0, side="left")
    out = {c: np.nan for c in ["r3", "gap"] + M3_COLS}
    out["m3_ok"], out["m3_reason"] = False, ""
    if i >= 4:
        out["r3"] = float(es["close"].iloc[i - 1] / es["close"].iloc[i - 4] - 1)
    pc = prev_close(es, t0)
    if np.isfinite(pc):
        out["gap"] = float(ref / pc - 1)
    # --- modèle 3 : barres de 5 minutes et profil de la séance précédente
    if bars5 is None or len(bars5) == 0:
        out["m3_reason"] = "aucune barre de 5 minutes"
        return out
    j = bars5.index.searchsorted(t0, side="left")
    if j < 48:
        out["m3_reason"] = "moins de 48 barres de 5 minutes avant le créneau"
        return out
    if t0 - bars5.index[j - 1] > pd.Timedelta(minutes=20):
        out["m3_reason"] = "barres de 5 minutes trop anciennes avant le créneau"
        return out
    ps = previous_session(bars5, t0)
    if not ps["ok"]:
        out["m3_reason"] = "données insuffisantes : " + ps["reason"]
        return out
    cl = bars5["close"]
    out["m3_mom1h"] = float(ref / cl.iloc[j - 12] - 1)
    out["m3_mom3h"] = float(ref / cl.iloc[j - 36] - 1)
    out["m3_dist_ma"] = float(ref / cl.iloc[j - 48:j].mean() - 1)
    out["m3_vs_prev"] = float(ref / ps["close"] - 1)
    out["m3_vs_poc"] = float(ref / ps["poc"] - 1)
    out["m3_vs_vpoc"] = float(ref / ps["vpoc"] - 1)
    out["m3_ok"] = True
    out["_profile"] = {"poc": ps["poc"], "vpoc": ps["vpoc"], "date": ps["date"], "coverage": ps["coverage"]}
    return out


def build_frame(ds: pd.DataFrame, es: pd.DataFrame, bars5: pd.DataFrame | None) -> pd.DataFrame:
    """Une ligne par créneau historique : variables des modèles 1 à 3 (colonnes du jeu de base + extras)."""
    rows = []
    for t0, r in ds.iterrows():
        ex = extra_features(es, bars5, t0, float(r["entry"]))
        ex.pop("_profile", None)
        rows.append(ex)
    ex = pd.DataFrame(rows, index=ds.index)
    base_cols = [c for c in dict.fromkeys(M2_COLS) if c in ds.columns]
    X = pd.concat([ds[base_cols], ex.drop(columns=["m3_reason"])], axis=1)
    X["window"] = ds["window"]
    X["t_end"] = ds["t_end"]
    return X
