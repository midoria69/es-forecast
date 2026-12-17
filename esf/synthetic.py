"""Données synthétiques de démonstration et de test.

Elles imitent la structure de l'ES (barres horaires, saisonnalité intraday de la
volatilité, regroupement de volatilité, jours de publications macro) mais ne
contiennent PAS de vraie information de marché. Par défaut aucun signal
directionnel n'est injecté : un modèle honnête doit donc trouver une AUC proche
de 0,50 sur la direction, tout en battant les benchmarks sur l'amplitude.

`momentum` > 0 injecte une autocorrélation des rendements (signal connu) pour
vérifier que le pipeline sait détecter un vrai signal.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import events as ev_mod
from . import optionsdata as od
from .config import TZ
from .data import Bundle
from .health import Health

# Profil de volatilité par heure de Paris (relatif).
_HOUR_PROFILE = np.array(
    [0.6, 0.55, 0.5, 0.5, 0.5, 0.55, 0.6, 0.7,  # 00h-07h
     0.95, 0.9, 0.8, 0.8, 0.8, 0.85, 1.0, 1.8,  # 08h-15h
     1.6, 1.2, 1.1, 1.0, 0.9, 0.8, 0.7, 0.65]  # 16h-23h
)


def make_synthetic(days: int = 520, seed: int = 7, end: str = "2026-11-06",
                   momentum: float = 0.0, last_price: float = 7612.5) -> Bundle:
    if not -0.95 < momentum < 0.95:
        raise ValueError(f"momentum doit être dans ]-0,95 ; 0,95[ (reçu {momentum}) : "
                         "au-delà, la série diverge")
    rng = np.random.default_rng(seed)
    end_ts = pd.Timestamp(end, tz=TZ) + pd.Timedelta(hours=23)
    idx = pd.date_range(end=end_ts, periods=int(days * 7 / 5) * 24, freq="h")
    idx = idx[idx.dayofweek < 5][-days * 24:]
    n = len(idx)

    # Volatilité journalière : AR(1) sur le log (regroupement de volatilité).
    dates = idx.normalize()
    uniq = pd.DatetimeIndex(dates.unique())
    logv = np.zeros(len(uniq))
    for k in range(1, len(uniq)):
        logv[k] = 0.97 * logv[k - 1] + 0.12 * rng.standard_normal()
    day_vol = pd.Series(np.exp(logv - logv.mean()), index=uniq)
    vol_hour = day_vol.reindex(dates).to_numpy() * _HOUR_PROFILE[idx.hour.to_numpy()]

    # Publications macro : ~2 jours par semaine à 14h30 (barre de 14h x2,5).
    macro_days = uniq[rng.random(len(uniq)) < 0.3]
    macro = pd.DatetimeIndex(
        [d + pd.Timedelta(hours=14, minutes=30) for d in macro_days]
    )
    is_macro_bar = idx.isin(macro.floor("h"))
    vol_hour = vol_hour * np.where(is_macro_bar, 2.5, 1.0)

    base = 0.0016
    eps = rng.standard_normal(n)
    x = np.zeros(n)
    for t in range(1, n):
        x[t] = momentum * x[t - 1] + eps[t]
    ret = base * vol_hour * x
    logp = np.cumsum(ret)
    close = last_price * np.exp(logp - logp[-1])
    close = np.round(close * 4) / 4  # tick de 0,25
    opn = np.r_[close[0], close[:-1]]
    wick = np.abs(rng.standard_normal((n, 2))) * base * vol_hour[:, None] * 0.5
    high = np.maximum(opn, close) * (1 + wick[:, 0])
    low = np.minimum(opn, close) * (1 - wick[:, 1])
    volume = (20000 * _HOUR_PROFILE[idx.hour.to_numpy()] * np.exp(0.3 * rng.standard_normal(n))
              * vol_hour).round()
    es = pd.DataFrame({"open": opn, "high": high, "low": low, "close": close, "volume": volume},
                      index=idx)

    # Contexte quotidien, valeurs connues à l'ouverture de la date (décalées d'un jour).
    vix_level = 100 * base * np.sqrt(24 * 252) * day_vol * 1.25 * np.exp(0.05 * rng.standard_normal(len(uniq)))
    vix = pd.Series(vix_level.to_numpy(), index=uniq.tz_localize(None))
    dxy = pd.Series(104 * np.exp(np.cumsum(0.003 * rng.standard_normal(len(uniq)))), index=vix.index)
    tnx = pd.Series(4.2 + np.cumsum(0.03 * rng.standard_normal(len(uniq))), index=vix.index)
    ctx = pd.DataFrame({
        "vix": vix, "vix_chg": vix.diff(),
        "dxy_chg": dxy.pct_change(), "tnx_chg": tnx.diff(),
    }).shift(1)

    nq_ret = 1.2 * ret + base * vol_hour * 0.6 * rng.standard_normal(n)
    nq_log = np.cumsum(nq_ret)
    nq = pd.Series(26000 * np.exp(nq_log - nq_log[-1]), index=idx)

    # --- structure par terme du VIX (synthétique : pentes liées à la volatilité du jour)
    lv = pd.Series(logv - logv.mean(), index=vix.index)
    sh = lambda a: pd.Series(np.asarray(a), index=lv.index).shift(1).to_numpy()  # noqa: E731
    ctx["ts_9d"] = sh(-0.04 + 0.10 * lv + 0.03 * rng.standard_normal(len(lv)))
    ctx["ts_3m"] = sh(0.08 - 0.12 * lv + 0.03 * rng.standard_normal(len(lv)))
    ctx["ts_6m"] = sh(0.14 - 0.14 * lv + 0.03 * rng.standard_normal(len(lv)))
    # VIX 1 jour : proche du VIX, plus nerveux, avec un peu d'information propre sur la volatilité du jour
    ctx["vix1d"] = sh(np.asarray(vix) * np.exp(0.18 * np.asarray(lv) + 0.10 * rng.standard_normal(len(lv))))
    ctx["vvix"] = sh(90 + 18 * lv + 4 * rng.standard_normal(len(lv)))
    ctx["skew_idx"] = sh(135 + 6 * rng.standard_normal(len(lv)))

    # --- calendrier : règles (emploi, FOMC, chômage) + publications synthétiques de 14h30
    events = ev_mod.build_events(es.index[0], es.index[-1] + pd.Timedelta(days=30), health=Health(), live=False)
    syn = pd.DataFrame({"time": macro, "name": "Publication macro (démo)", "impact": "high", "source": "démo"})
    events = pd.concat([events, syn], ignore_index=True).sort_values("time").reset_index(drop=True)
    macro_idx, macro_hi = ev_mod.to_indexes(events)

    # --- barres de 5 minutes sur les 60 derniers jours (pont brownien entre barres horaires)
    cut = es.index[-1] - pd.Timedelta(days=60)
    sel = np.where(idx >= cut)[0]
    m = len(sel)
    start = np.r_[close[0], close[:-1]][sel]
    e = rng.standard_normal((m, 12))
    e -= e.mean(axis=1, keepdims=True)
    e = e * (base * vol_hour[sel, None] / np.sqrt(12)) + (np.log(close[sel] / start) / 12)[:, None]
    c5 = start[:, None] * np.exp(np.cumsum(e, axis=1))
    o5 = np.concatenate([start[:, None], c5[:, :-1]], axis=1)
    w5 = np.abs(rng.standard_normal((m, 12))) * base * vol_hour[sel, None] * 0.12
    base_ns = idx[sel].as_unit("ns").asi8[:, None] + (np.arange(12) * 5 * 60 * 10 ** 9)[None, :]
    t5 = pd.DatetimeIndex(base_ns.ravel(), tz="UTC").tz_convert(TZ)
    bars5 = pd.DataFrame({
        "open": o5.ravel(), "close": c5.ravel(),
        "high": (np.maximum(o5, c5) * (1 + w5)).ravel(), "low": (np.minimum(o5, c5) * (1 - w5)).ravel(),
        "volume": (volume[sel, None] / 12 * np.exp(0.3 * rng.standard_normal((m, 12)))).ravel().round(),
    }, index=t5)
    last_quote = {"price": float(bars5["close"].iloc[-1]),
                  "time": (bars5.index[-1] + pd.Timedelta(minutes=5)).isoformat(),
                  "source": "dernière barre 5 min (démo)"}

    # --- options : chaîne SPX synthétique passée par le vrai analyseur (teste aussi le parseur)
    now_syn = end_ts + pd.Timedelta(hours=1)
    payload = synthetic_cboe_payload(last_price - 55.0, float(vix.iloc[-1]), now_syn, rng)
    spot, chain = od.parse_chain(payload, now_syn)
    options = od.summarize_chain(spot, chain, now_syn)
    options["source"] = "données de démonstration"
    options["basis"] = 55.0
    for k in ("flip", "call_wall", "put_wall"):
        options[k + "_es"] = options[k] + 55.0 if options.get(k) is not None else None

    # --- historique d'instantanés d'options sur 90 jours (activation progressive des variables)
    nx = min(90, len(uniq))
    ex_idx = uniq.tz_localize(None)[-nx:]
    lvx = lv.iloc[-nx:].to_numpy()
    extras = pd.DataFrame({
        "x_gex_bn": 3.0 - 4.0 * lvx + rng.standard_normal(nx),
        "x_flip_dist": -0.012 + 0.006 * rng.standard_normal(nx),
        "x_callwall_dist": 0.02 + 0.008 * rng.standard_normal(nx),
        "x_putwall_dist": -0.03 + 0.008 * rng.standard_normal(nx),
        "x_atm_iv": 0.16 + 0.05 * lvx,
        "x_skew25": 0.045 + 0.01 * rng.standard_normal(nx),
        "x_pcr_oi": 1.4 + 0.15 * rng.standard_normal(nx),
    }, index=ex_idx).shift(1)

    health = Health()
    for sid, label in (("es", "ES (barres 1 h)"), ("bars5", "ES (barres 5 min)"), ("macro_daily", "VIX, dollar, taux"),
                       ("term", "Structure par terme du VIX"), ("options", "Options SPX (gamma, murs)"),
                       ("calendar", "Calendrier économique")):
        health.ok(sid, label, "données synthétiques de démonstration", asof=end_ts.strftime("%d/%m %H:%M"))
    return Bundle(es=es, ctx=ctx, nq=nq, macro=macro_idx, extras=extras, source="synthetic",
                  events=events, macro_hi=macro_hi, bars5=bars5, last_quote=last_quote,
                  options=options, health=health.to_list())


def synthetic_cboe_payload(spot: float, vix: float, now: pd.Timestamp, rng) -> dict:
    """Chaîne au format CBOE : calls et puts, 12 échéances, intérêt ouvert concentré sur des strikes ronds."""
    days = [0, 1, 2, 3, 4, 7, 14, 21, 30, 45, 60, 90]
    strikes = np.arange(np.round(spot * 0.85 / 5) * 5, spot * 1.15, 5.0)
    opts = []
    for d in days:
        exp = (now.normalize() + pd.Timedelta(days=d))
        while exp.dayofweek >= 5:
            exp += pd.Timedelta(days=1)
        T = max((exp + pd.Timedelta(hours=22) - now).total_seconds() / (365 * 86400), 0.5 / 365)
        mny = np.log(strikes / spot)
        iv = np.clip(vix / 100 * (1 - 1.1 * mny + 2.2 * mny ** 2) * (1 + 0.015 * np.sqrt(d)), 0.05, 1.5)
        wt = 1.0 / (1 + d / 10) ** 0.8
        for is_call in (True, False):
            centre = spot + 60 if is_call else spot - 90
            width = spot * (0.03 if is_call else 0.035)
            oi = (3000 * np.exp(-((strikes - centre) / width) ** 2) + 120) * wt
            oi = oi * np.where(strikes % 100 == 0, 2.2, np.where(strikes % 50 == 0, 1.4, 1.0))
            oi = np.round(oi * np.exp(0.25 * rng.standard_normal(len(strikes))))
            dl, gm, vg, th, rh = od.bs_greeks(spot, strikes, T, iv, is_call)
            for k in range(len(strikes)):
                opts.append({
                    "option": f"SPXW{exp:%y%m%d}{'C' if is_call else 'P'}{int(strikes[k] * 1000):08d}",
                    "iv": float(iv[k]), "delta": float(dl[k]), "gamma": float(gm[k]), "vega": float(vg[k]),
                    "theta": float(th[k]), "rho": float(rh[k]), "open_interest": float(oi[k]),
                    "volume": float(np.round(oi[k] * 0.1)),
                })
    return {"data": {"current_price": spot, "options": opts}}
