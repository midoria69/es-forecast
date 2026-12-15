"""Microstructure estimée à partir des barres : delta de volume, déséquilibre, sauts, illiquidité.

IMPORTANT : le vrai carnet d'ordres et le vrai delta (volume acheteur - vendeur) ne sont pas
disponibles gratuitement. On estime ici le volume acheteur par la « bulk volume classification » :
la part acheteuse d'une barre vaut N(rendement / écart-type récent). Ce n'est pas le flux réel,
c'est un proxy déduit du prix et du volume. Avec un flux Tradovate / Databento, remplacer
`bar_micro` par le vrai delta suffirait.

Toutes les variables d'un créneau n'utilisent que des barres terminées avant son début.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.special import ndtr

MAX_GAP = pd.Timedelta(hours=3)
M_COLS = ["m_delta1", "m_imb4", "m_imb24", "m_div24", "m_volz", "m_illiq", "m_clv6"]
M5_COLS = ["m5_imb2h", "m5_rv2h", "m5_jump", "m5_rv_ratio"]


def bar_micro(es: pd.DataFrame) -> pd.DataFrame:
    close = es["close"]
    r = np.log(close).diff()
    gap = es.index.to_series().diff() > MAX_GAP
    r = r.mask(gap.to_numpy())
    sig = r.rolling(120, min_periods=30).std().shift(1)
    z = (r / sig).replace([np.inf, -np.inf], np.nan)
    buy = pd.Series(ndtr(z.fillna(0.0).to_numpy()), index=es.index)     # 0,5 si inconnu
    delta = (2 * buy - 1) * es["volume"]
    rng = (es["high"] - es["low"]).replace(0, np.nan)
    clv = (((es["close"] - es["low"]) - (es["high"] - es["close"])) / rng).fillna(0.0)
    illiq = (r.abs() / (es["volume"].replace(0, np.nan) * es["close"] / 1e9)).replace([np.inf, -np.inf], np.nan)
    return pd.DataFrame({"ret": r, "delta": delta, "clv": clv, "illiq": illiq})


def micro_features(m: pd.DataFrame, es: pd.DataFrame, i: int) -> dict:
    """Variables à partir des barres [0, i) : i = nombre de barres antérieures au créneau."""
    if i < 130:
        return {c: np.nan for c in M_COLS}
    vol = es["volume"].iloc[i - 120:i].to_numpy(dtype=float)
    avg = float(vol.mean()) or 1.0
    d = m["delta"].iloc[i - 24:i].to_numpy(dtype=float)
    v24 = es["volume"].iloc[i - 24:i].to_numpy(dtype=float)
    d4, v4 = d[-4:].sum(), v24[-4:].sum()
    px = es["close"].iloc[i - 25:i].to_numpy(dtype=float)
    price_dir = np.sign(px[-1] - px[0])
    il = m["illiq"].iloc[i - 120:i].dropna()
    il_now = m["illiq"].iloc[i - 24:i].dropna()
    return {
        "m_delta1": float(m["delta"].iloc[i - 1]) / avg,
        "m_imb4": float(d4 / v4) if v4 > 0 else 0.0,
        "m_imb24": float(d.sum() / v24.sum()) if v24.sum() > 0 else 0.0,
        "m_div24": float(np.sign(d.sum()) != price_dir) if price_dir != 0 else 0.0,
        "m_volz": float(vol[-6:].mean() / avg - 1),
        "m_illiq": float(il_now.mean() / il.mean() - 1) if len(il) > 10 and len(il_now) > 3 and il.mean() > 0 else np.nan,
        "m_clv6": float(m["clv"].iloc[i - 6:i].mean()),
    }


def micro5_features(bars5: pd.DataFrame | None, t0: pd.Timestamp) -> dict:
    """Variables de barres de 5 minutes sur les 4 h précédant le créneau (si disponibles)."""
    nan = {c: np.nan for c in M5_COLS}
    if bars5 is None or len(bars5) < 100 or t0 < bars5.index[0] + pd.Timedelta(hours=6):
        return nan
    j = bars5.index.searchsorted(t0 - pd.Timedelta(minutes=5), side="right")   # barres terminées
    b = bars5.iloc[max(0, j - 48): j]
    if len(b) < 36 or t0 - b.index[-1] > pd.Timedelta(minutes=45):
        return nan
    r = np.log(b["close"]).diff().dropna().to_numpy()
    if len(r) < 30 or not np.isfinite(r).all():
        return nan
    r2h = r[-24:]
    rv = float(np.sqrt((r2h ** 2).sum()))
    bv = float((np.pi / 2) * (np.abs(r2h[1:]) * np.abs(r2h[:-1])).sum())
    jump = max(0.0, rv ** 2 - bv) / rv ** 2 if rv > 0 else 0.0
    sig = r.std() or 1.0
    vol = b["volume"].to_numpy(dtype=float)[-24:]
    buy = ndtr(r2h / sig)
    imb = float(((2 * buy - 1) * vol).sum() / vol.sum()) if vol.sum() > 0 else 0.0
    rv4 = float(np.sqrt((r ** 2).sum())) or 1.0
    return {"m5_imb2h": imb, "m5_rv2h": rv, "m5_jump": jump, "m5_rv_ratio": rv / (rv4 * np.sqrt(0.5))}
