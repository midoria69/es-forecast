"""Backtest simple et prudent d'une règle de décision, net de coûts.

Règle : à l'ouverture du créneau, acheter si p_up > 0,5 + seuil, vendre si
p_up < 0,5 - seuil, sortir à la fin du créneau. Coûts : glissement d'un tick à
l'entrée et à la sortie plus commissions, exprimés en points d'indice.
Résultat à lire avec prudence : le nombre d'essais (seuils, modèles) gonfle la
performance apparente (voir la section « Risques » de la feuille de route).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

POINT_VALUE_USD = 50.0  # ES : 50 $ par point


def backtest(ds: pd.DataFrame, pred: pd.DataFrame, threshold: float = 0.03,
             cost_pts: float = 0.75) -> dict:
    d = ds.loc[pred.index]
    edge = pred["p_up"] - 0.5
    take = edge.abs() > threshold
    direction = np.sign(edge)
    gross = direction * d["y_ret"] * d["entry"]
    net = (gross - cost_pts)[take]
    n = int(take.sum())
    if n == 0:
        return {"n_trades": 0, "threshold": threshold, "cost_pts": cost_pts,
                "equity": [], "note": "aucun signal au-dessus du seuil"}
    eq = net.cumsum()
    dd = (eq - eq.cummax()).min()
    t_stat = float(net.mean() / net.std(ddof=1) * np.sqrt(n)) if n > 2 and net.std(ddof=1) > 0 else 0.0
    wins, losses = net[net > 0].sum(), -net[net < 0].sum()
    # courbe sous-échantillonnée pour le site (au plus 200 points)
    step = max(1, n // 200)
    equity = [{"t": t.isoformat(), "pts": float(v)} for t, v in eq.iloc[::step].items()]
    return {
        "n_trades": n, "threshold": threshold, "cost_pts": cost_pts,
        "share_of_windows": float(take.mean()),
        "win_rate": float((net > 0).mean()),
        "mean_net_pts": float(net.mean()),
        "total_net_pts": float(net.sum()),
        "total_net_usd_1lot": float(net.sum() * POINT_VALUE_USD),
        "t_stat": t_stat,
        "profit_factor": float(wins / losses) if losses > 0 else None,
        "max_drawdown_pts": float(dd),
        "equity": equity,
    }
