"""Profil de volume de la séance précédente, à partir de barres de 5 minutes.

Définitions utilisées (les deux notions du cahier des charges sont très proches, voici comment elles
sont distinguées ici) :
  * POC  : centre du SEAU de prix (taille BUCKET_PTS) qui concentre le plus de volume sur la séance.
           Chaque barre dépose son volume dans le seau de son prix typique (haut+bas+clôture)/3.
  * VPOC : prix typique de la SEULE barre de 5 min la plus volumineuse de la séance.
Séance = séance régulière américaine 09h30-16h00 (New York), la dernière terminée avant t0.
Si moins de MIN_SESSION_COVERAGE des barres sont présentes, aucun profil : « données insuffisantes ».
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C


def typical(bars: pd.DataFrame) -> pd.Series:
    return (bars["high"] + bars["low"] + bars["close"]) / 3


def volume_profile(bars: pd.DataFrame, bucket: float = C.BUCKET_PTS) -> dict | None:
    """POC et VPOC d'un ensemble de barres ; None si aucun volume."""
    if bars is None or len(bars) == 0:
        return None
    vol = bars["volume"].astype(float).fillna(0.0)
    if vol.sum() <= 0:
        return None
    tp = typical(bars)
    seau = np.floor(tp / bucket).astype(int)
    agg = vol.groupby(seau).sum()
    poc_bucket = int(agg.idxmax())
    poc = (poc_bucket + 0.5) * bucket
    vpoc = float(tp.loc[vol.idxmax()])
    return {"poc": float(poc), "vpoc": vpoc, "poc_volume": float(agg.max()),
            "volume": float(vol.sum()), "buckets": int(len(agg))}


def session_bounds(day: pd.Timestamp) -> tuple[pd.Timestamp, pd.Timestamp]:
    d = pd.Timestamp(day).tz_localize(None) if pd.Timestamp(day).tzinfo else pd.Timestamp(day)
    d = d.normalize()
    o = pd.Timestamp(year=d.year, month=d.month, day=d.day, hour=C.SESSION_OPEN[0], minute=C.SESSION_OPEN[1], tz=C.SESSION_TZ)
    c = pd.Timestamp(year=d.year, month=d.month, day=d.day, hour=C.SESSION_CLOSE[0], minute=C.SESSION_CLOSE[1], tz=C.SESSION_TZ)
    return o, c


def previous_session(bars5: pd.DataFrame | None, t0: pd.Timestamp, max_back: int = 6) -> dict:
    """Profil de la dernière séance régulière terminée avant t0.

    Retourne {'ok': True, poc, vpoc, high, low, close, coverage, date} ou {'ok': False, 'reason': ...}."""
    if bars5 is None or len(bars5) == 0:
        return {"ok": False, "reason": "aucune barre de 5 minutes"}
    t0u = pd.Timestamp(t0).tz_convert(C.SESSION_TZ)
    day = t0u.normalize().tz_localize(None)
    idx = bars5.index
    for k in range(max_back + 1):
        d = day - pd.Timedelta(days=k)
        if d.dayofweek >= 5:
            continue
        o, c = session_bounds(d)
        if c > t0u:
            continue
        sel = bars5[(idx >= o) & (idx < c)]
        cov = len(sel) / C.SESSION_BARS_5M
        if len(sel) == 0:
            continue
        if cov < C.MIN_SESSION_COVERAGE:
            return {"ok": False, "reason": f"séance du {d.date()} couverte à {cov:.0%} (minimum {C.MIN_SESSION_COVERAGE:.0%})",
                    "coverage": float(cov)}
        vp = volume_profile(sel)
        if vp is None:
            return {"ok": False, "reason": f"séance du {d.date()} sans volume"}
        return {"ok": True, **vp, "high": float(sel["high"].max()), "low": float(sel["low"].min()),
                "close": float(sel["close"].iloc[-1]), "coverage": float(cov), "date": str(d.date())}
    return {"ok": False, "reason": "aucune séance régulière couverte avant ce créneau"}
