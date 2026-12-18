"""Évaluation hors-échantillon des modèles de direction et critères de rétention (figés dans config.py)."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss, roc_auc_score

from ..evaluate import _block_bootstrap_auc, calibration_table, purged_splits
from . import config as C
from .models import MODEL_CLASSES


def walk_forward(X: pd.DataFrame, y: np.ndarray, n_splits: int = C.N_SPLITS) -> pd.DataFrame:
    """Probabilités hors-échantillon de chaque modèle : validation expanding, purge + embargo.
    Seuls les créneaux dont la cible est connue et non égale sont fournis (X, y alignés)."""
    parts = []
    emb = pd.Timedelta(hours=C.EMBARGO_HOURS)
    for tr, te in purged_splits(X, n_splits=n_splits, embargo=emb):
        if len(tr) < 40:
            continue
        cols = {}
        for k, cls in MODEL_CLASSES.items():
            m = cls().fit(X.iloc[tr], y[tr])
            cols[k] = m.predict(X.iloc[te])
        parts.append(pd.DataFrame(cols, index=X.index[te]))
    if not parts:
        raise ValueError("historique trop court pour la validation de la direction")
    return pd.concat(parts)


def ece(y: np.ndarray, p: np.ndarray, bins: int = C.CALIB_BINS) -> float:
    """Écart moyen pondéré entre probabilité annoncée et fréquence observée, par tranche de probabilité."""
    tab = calibration_table(y, p, bins=bins)
    n = sum(t["n"] for t in tab)
    return float(sum(t["n"] * abs(t["p_mean"] - t["freq_up"]) for t in tab) / n) if n else float("nan")


def net_gain(p: np.ndarray, move: np.ndarray, cost: float = C.COST_PTS) -> np.ndarray:
    """Gain net par créneau en points si l'on suit le modèle jusqu'à la sortie : ±(sortie - référence) - coût."""
    side = np.where(p >= 0.5, 1.0, -1.0)
    return side * move - cost


def model_stats(mid: str, y: np.ndarray, p: np.ndarray, move: np.ndarray, p4: np.ndarray) -> dict:
    """Statistiques d'un modèle sur les créneaux où il a voté. y : 1/0 ; move : sortie - référence (points)."""
    ok = np.isfinite(p) & np.isfinite(y)
    y, p, move, p4 = y[ok], p[ok], move[ok], p4[ok]
    n = int(len(y))
    out = {"id": mid, "n": n, "hit_rate": None, "auc": None, "auc_ci_low": None, "auc_ci_high": None,
           "brier": None, "brier_ref": None, "ece": None, "calibration": [], "mean_net_pts": None,
           "t_net": None, "criteria": [], "retained": False, "reason": ""}
    if n == 0 or len(np.unique(y)) < 2:
        out["reason"] = "aucun créneau jugé" if n == 0 else "un seul résultat observé"
        return out
    dec = (p >= 0.5).astype(int)
    out["hit_rate"] = float((dec == y).mean())
    out["auc"] = float(roc_auc_score(y, p)) if np.ptp(p) > 0 else 0.5
    lo, hi = _block_bootstrap_auc(y, p) if (np.ptp(p) > 0 and n >= 40) else (0.0, 1.0)
    out["auc_ci_low"], out["auc_ci_high"] = lo, hi
    out["brier"] = float(brier_score_loss(y, p))
    out["brier_ref"] = float(brier_score_loss(y, p4))
    out["ece"] = ece(y, p)
    out["calibration"] = calibration_table(y, p)
    g = net_gain(p, move)
    out["mean_net_pts"] = float(g.mean())
    out["t_net"] = float(g.mean() / (g.std(ddof=1) / np.sqrt(n))) if n > 2 and g.std(ddof=1) > 0 else 0.0
    crit = [
        {"id": "n", "label": f"Au moins {C.MIN_WINDOWS} créneaux jugés", "value": n, "threshold": C.MIN_WINDOWS,
         "passed": n >= C.MIN_WINDOWS},
        {"id": "auc", "label": f"AUC supérieure à {C.GATE_AUC:.2f}", "value": out["auc"], "threshold": C.GATE_AUC,
         "passed": out["auc"] > C.GATE_AUC},
        {"id": "auc_ci", "label": f"Borne basse de l'intervalle de confiance de l'AUC supérieure à {C.GATE_AUC_CI_LOW:.2f}",
         "value": lo, "threshold": C.GATE_AUC_CI_LOW, "passed": lo > C.GATE_AUC_CI_LOW},
        {"id": "calib", "label": f"Calibration : écart moyen inférieur à {C.GATE_ECE * 100:.0f} points", "value": out["ece"],
         "threshold": C.GATE_ECE, "passed": out["ece"] <= C.GATE_ECE},
        {"id": "brier", "label": "Score de Brier meilleur que le taux de base (modèle 4)", "value": out["brier"],
         "threshold": out["brier_ref"], "passed": out["brier"] < out["brier_ref"]},
        {"id": "gain", "label": f"Gain net moyen positif et significatif (t > {C.GATE_T:g}), coûts inclus",
         "value": out["t_net"], "threshold": C.GATE_T, "passed": out["mean_net_pts"] > 0 and out["t_net"] > C.GATE_T},
    ]
    out["criteria"] = crit
    if mid == "m4":
        out["reason"] = "référence naïve : ne peut pas se battre elle-même, jamais retenue"
        out["retained"] = False
    else:
        failed = [c["label"] for c in crit if not c["passed"]]
        out["retained"] = not failed
        out["reason"] = "tous les critères sont franchis" if not failed else f"{len(failed)} critère(s) non franchi(s)"
    return out


def evaluate_all(oos: pd.DataFrame, y: pd.Series, move: pd.Series) -> dict:
    p4 = oos["m4"].to_numpy()
    res = {}
    for k in oos.columns:
        res[k] = model_stats(k, y.loc[oos.index].to_numpy(float), oos[k].to_numpy(float),
                             move.loc[oos.index].to_numpy(float), p4)
    return res
