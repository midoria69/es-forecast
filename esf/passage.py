"""Point 4 : probabilité de toucher l'objectif avant le stop, et choix du stop par l'espérance.

Modèle : le prix suit un mouvement brownien sur le créneau, de volatilité tirée de l'amplitude prévue
(sigma = amplitude / 1,596), avec une dérive tirée de la probabilité de hausse seulement si la direction
a été validée. Une simulation (nombres aléatoires fixés, résultat reproductible) donne, pour chaque stop :
  p_tp : probabilité de toucher l'objectif (2 x stop) avant le stop
  p_sl : probabilité de toucher le stop d'abord
  p_time : ni l'un ni l'autre, sortie à la fin du créneau
  ev : gain net moyen par transaction en points, après coûts.
Sans dérive, l'espérance vaut moins le coût : c'est le résultat attendu, et le plan reste alors « pas de trade ».

Le coefficient `sigma_scale` est appris hors-échantillon en comparant les probabilités de TOUCHER un niveau
(connues exactement avec les hauts et bas des barres) aux fréquences réelles. Il n'est appliqué que si
l'échantillon est assez grand.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.special import ndtr, ndtri

RF = 1.596
MIN_CALIB = 150
LEVELS_K = (0.5, 0.8, 1.2, 1.6)      # niveaux testés, en multiples de sigma


def touch_prob(b, sigma):
    """P(max du mouvement brownien sans dérive >= b) = 2 (1 - Phi(b / sigma))."""
    return 2.0 * (1.0 - ndtr(np.asarray(b, dtype=float) / np.maximum(sigma, 1e-12)))


def fit_sigma_scale(ds: pd.DataFrame, pred: pd.DataFrame) -> dict:
    """Coefficient sur sigma qui rend les probabilités de toucher un niveau cohérentes avec le réel."""
    d = ds.loc[pred.index]
    sig = pred["range"].to_numpy() / RF
    up = np.maximum(d["y_maxup"].to_numpy(), 0.0)
    dn = np.maximum(-d["y_maxdn"].to_numpy(), 0.0)
    n = int(len(d))

    def rows(scale):
        out = []
        for k in LEVELS_K:
            b = k * sig
            for ex in (up, dn):
                p = np.clip(touch_prob(b, sig * scale), 1e-4, 1 - 1e-4)
                y = (ex >= b).astype(float)
                out.append((k, p, y))
        return out

    def logloss(scale):
        tot = 0.0
        for _, p, y in rows(scale):
            tot += -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))
        return tot

    grid = np.linspace(0.6, 1.6, 41)
    best = float(grid[int(np.argmin([logloss(s) for s in grid]))]) if n >= MIN_CALIB else 1.0
    rel = []
    for k in LEVELS_K:
        ps, ys = [], []
        for kk, p, y in rows(best):
            if kk == k:
                ps.append(p)
                ys.append(y)
        rel.append({"k": k, "predicted": float(np.mean(np.concatenate(ps))),
                    "observed": float(np.mean(np.concatenate(ys))), "n": int(2 * n)})
    return {"sigma_scale": best, "n": n, "applied": n >= MIN_CALIB, "reliability": rel}


def simulate_levels(sigma_pts: float, mu_pts: float, stops, rr: float, cost_pts: float,
                    n_paths: int = 6000, steps: int = 96, seed: int = 0) -> list[dict]:
    """Longs ; pour un short, passer mu_pts changé de signe. Stop supposé touché avant la cible dans un même pas."""
    rng = np.random.default_rng(seed)
    min_s = max(min(stops), 0.25)
    steps = int(np.clip(np.ceil((1.5 * sigma_pts / min_s) ** 2), steps, 400))   # pas assez fins : on les affine
    z = rng.standard_normal((n_paths, steps))
    path = np.cumsum(mu_pts / steps + sigma_pts / np.sqrt(steps) * z, axis=1)
    final = path[:, -1]
    shift = 0.5826 * sigma_pts / np.sqrt(steps)   # correction de surveillance discrète (Broadie-Glasserman-Kou)
    out = []
    for s in stops:
        tp = rr * s
        hit_sl = path <= -max(s - shift, 1e-9)
        hit_tp = path >= max(tp - shift, 1e-9)
        t_sl = np.where(hit_sl.any(axis=1), hit_sl.argmax(axis=1), steps + 1)
        t_tp = np.where(hit_tp.any(axis=1), hit_tp.argmax(axis=1), steps + 1)
        sl_first = t_sl <= t_tp
        tp_first = (t_tp < t_sl)
        timed = ~(sl_first & (t_sl <= steps)) & ~(tp_first & (t_tp <= steps))
        sl_first = sl_first & (t_sl <= steps)
        tp_first = tp_first & (t_tp <= steps)
        gross = np.where(tp_first, tp, np.where(sl_first, -s, final))
        out.append({"stop": float(s), "tp": float(tp), "p_tp": float(tp_first.mean()), "p_sl": float(sl_first.mean()),
                    "p_time": float(timed.mean()), "ev_pts": float(gross.mean() - cost_pts)})
    return out


def plan_levels(price: float, p_up: float, reliable: bool, range_pts: float, sigma_scale: float, cfg,
                rule_stop: float, n_paths: int = 6000, seed: int = 0) -> dict:
    """Stop, objectif et espérance pour le côté du signal. Le stop n'est optimisé que si une dérive existe."""
    sigma = range_pts / RF * sigma_scale
    side = 1 if p_up >= 0.5 else -1
    mu = float(sigma * ndtri(np.clip(p_up, 0.01, 0.99))) if reliable else 0.0
    lo, hi = cfg.min_stop_pts, max(cfg.max_stop_pts, cfg.min_stop_pts)
    grid = np.unique(np.round(np.linspace(lo, hi, 9) / cfg.tick) * cfg.tick)
    cand = sorted(set(grid.tolist()) | {float(rule_stop)})
    res = simulate_levels(sigma, side * mu, cand, cfg.rr, cfg.cost_pts, n_paths=n_paths, seed=seed)
    by = {r["stop"]: r for r in res}
    best = max(res, key=lambda r: r["ev_pts"]) if (reliable and mu != 0.0) else by[float(rule_stop)]
    b = dict(best)
    b.update({"side": "long" if side == 1 else "short", "sigma_pts": float(sigma), "drift_pts": float(side * mu),
              "ev_usd": b["ev_pts"] * cfg.point_value * cfg.max_contracts_window,
              "drift_used": bool(reliable and mu != 0.0),
              "optimised": bool(reliable and mu != 0.0), "n_paths": n_paths})
    return b
