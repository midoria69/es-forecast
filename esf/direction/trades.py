"""Journal de trades de l'utilisateur : calcul du résultat et contrôle des règles de risque.

Le journal est SÉPARÉ des modèles : la réussite d'un modèle (bon sens) et la réussite d'un trade
(gain net après coûts > 0) sont deux mesures distinctes.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C

COLUMNS = ["date", "window", "side", "entry_time", "entry_price", "exit_time", "exit_price", "contracts",
           "stop", "target"]


def result(side: str, entry: float, exit_: float, contracts: int = 1, cost_pts: float = C.COST_PTS) -> dict:
    """Résultat d'un trade : points bruts et nets (coût par contrat), dollars nets, succès si net > 0.
    La formule est identique à tradeResult() de site/assets/lib.js."""
    s = 1.0 if str(side).lower() in ("buy", "achat", "long") else -1.0
    gross = s * (float(exit_) - float(entry))
    net = gross - cost_pts
    usd = net * C.POINT_VALUE * int(contracts)
    return {"gross_pts": gross, "net_pts": net, "net_usd": usd, "success": bool(net > 0)}


def load(path) -> pd.DataFrame:
    try:
        df = pd.read_csv(path, dtype=str)
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return pd.DataFrame(columns=COLUMNS)
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = ""
    return df[COLUMNS].fillna("")


def evaluate(df: pd.DataFrame) -> dict:
    """Résultats par trade, totaux et avertissements sur les règles (1/créneau, 2/jour, 1 000 $/jour)."""
    rows, warns = [], []
    for _, r in df.iterrows():
        try:
            n = int(float(r["contracts"] or 1))
            res = result(r["side"], float(r["entry_price"]), float(r["exit_price"]), n)
        except (ValueError, TypeError):
            warns.append(f"ligne ignorée (valeurs illisibles) : {r['date']} {r['window']}")
            continue
        rows.append({**{c: r[c] for c in COLUMNS}, "contracts": n, **res})
    out = pd.DataFrame(rows)
    if len(out):
        for (d, w), g in out.groupby(["date", "window"]):
            if g["contracts"].sum() > C.MAX_CONTRACTS_WINDOW:
                warns.append(f"{d} {w} : {int(g['contracts'].sum())} contrats (maximum {C.MAX_CONTRACTS_WINDOW} par créneau)")
        for d, g in out.groupby("date"):
            if g["contracts"].sum() > C.MAX_CONTRACTS_DAY:
                warns.append(f"{d} : {int(g['contracts'].sum())} contrats (maximum {C.MAX_CONTRACTS_DAY} par jour)")
            if g["net_usd"].sum() < -C.MAX_LOSS_DAY_USD:
                warns.append(f"{d} : perte de {-g['net_usd'].sum():.0f} $ (limite {C.MAX_LOSS_DAY_USD:.0f} $ par jour)")
    n = len(out)
    summary = {"n": n, "net_usd": float(out["net_usd"].sum()) if n else 0.0,
               "success_rate": float(out["success"].mean()) if n else None,
               "mean_net_pts": float(out["net_pts"].mean()) if n else None}
    return {"rows": out.to_dict(orient="records") if n else [], "summary": summary, "warnings": warns}
