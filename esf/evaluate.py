"""Validation walk-forward purgée, métriques, benchmarks et critères de passage."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss, mean_absolute_error, roc_auc_score

from .config import GATE_AUC, GATE_COVERAGE
from .models import ForecastModel

EXPECTED_RANGE_FACTOR = 1.596  # E[haut-bas] d'un mouvement brownien = 2*sqrt(2/pi) * sigma


def purged_splits(ds: pd.DataFrame, n_splits: int = 5, min_train_frac: float = 0.4,
                  embargo: pd.Timedelta = pd.Timedelta(hours=12)):
    """Découpes expanding : pour chaque bloc test, l'entraînement ne contient que des
    créneaux terminés au moins `embargo` avant le début du test (purge + embargo)."""
    n = len(ds)
    start = int(n * min_train_frac)
    edges = np.linspace(start, n, n_splits + 1).astype(int)
    t0 = ds.index
    t_end = pd.DatetimeIndex(ds["t_end"])
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            continue
        test_start = t0[a]
        train_idx = np.where(t_end <= test_start - embargo)[0]
        yield train_idx, np.arange(a, b)


def walk_forward(ds: pd.DataFrame, features: list[str], n_splits: int = 5,
                 seed: int = 0, tier: int = 2) -> pd.DataFrame:
    """Prévisions hors-échantillon pour toutes les lignes après le premier bloc d'entraînement."""
    parts = []
    for tr, te in purged_splits(ds, n_splits):
        if len(tr) < 100:
            continue
        m = ForecastModel(features, seed=seed, tier=tier).fit(ds.iloc[tr][features], ds.iloc[tr])
        parts.append(m.predict(ds.iloc[te][features]))
    if not parts:
        raise ValueError("historique trop court pour la validation walk-forward")
    return pd.concat(parts)


def _block_bootstrap_auc(y, p, n_boot=300, block=20, seed=0):
    rng = np.random.default_rng(seed)
    n = len(y)
    starts = np.arange(0, n - block + 1)
    k = int(np.ceil(n / block))
    out = []
    for _ in range(n_boot):
        idx = np.concatenate([np.arange(s, s + block) for s in rng.choice(starts, k)])[:n]
        yy = y[idx]
        if yy.min() == yy.max():
            continue
        out.append(roc_auc_score(yy, p[idx]))
    return float(np.quantile(out, 0.025)), float(np.quantile(out, 0.975))


def _metrics_block(d: pd.DataFrame, o: pd.DataFrame, ci: bool = True) -> dict:
    y = d["y_up"].to_numpy()
    p = o["p_up"].to_numpy()
    base = float(y.mean())
    persist = (d["r1"] > 0).astype(int).to_numpy()
    auc = float(roc_auc_score(y, p)) if len(np.unique(y)) == 2 and np.ptp(p) > 0 else 0.5
    m = {
        "n": int(len(d)),
        "auc": auc,
        "brier": float(brier_score_loss(y, p)),
        "brier_naive": float(brier_score_loss(y, np.full(len(y), base))),
        "acc": float(((p > 0.5) == y).mean()),
        "acc_always_up": float(max(base, 1 - base)),
        "acc_persistence": float((persist == y).mean()),
        "coverage_10_90": float(((d["y_ret"] >= o["q10"]) & (d["y_ret"] <= o["q90"])).mean()),
        "mae_range_bp": float(mean_absolute_error(d["y_range"], o["range"]) * 1e4),
        "mae_range_vix_bp": float(mean_absolute_error(
            d["y_range"], d["vix_move"] * EXPECTED_RANGE_FACTOR) * 1e4),
        "mae_range_vix1d_bp": (float(mean_absolute_error(
            d["y_range"], d["vix1d_move"].fillna(d["vix_move"]) * EXPECTED_RANGE_FACTOR) * 1e4)
            if "vix1d_move" in d and d["vix1d_move"].notna().mean() > 0.8 else None),
        "mae_range_ewma_bp": float(mean_absolute_error(
            d["y_range"], d["ewma_vol"] * EXPECTED_RANGE_FACTOR) * 1e4),
        "mae_range_mean_bp": float(mean_absolute_error(
            d["y_range"], np.full(len(d), d["y_range"].mean())) * 1e4),
        "mean_width_bp": float((o["q90"] - o["q10"]).mean() * 1e4),
    }
    m["brier_skill"] = 1 - m["brier"] / m["brier_naive"]
    if ci and len(np.unique(y)) == 2 and np.ptp(p) > 0:
        m["auc_ci_low"], m["auc_ci_high"] = _block_bootstrap_auc(y, p)
    else:
        m["auc_ci_low"], m["auc_ci_high"] = 0.0, 1.0
    return m


def calibration_table(y: np.ndarray, p: np.ndarray, bins: int = 5) -> list[dict]:
    if np.ptp(p) == 0:
        return [{"p_mean": float(p.mean()), "freq_up": float(y.mean()), "n": int(len(y))}]
    q = pd.qcut(pd.Series(p), q=bins, duplicates="drop")
    out = []
    for _, g in pd.DataFrame({"y": y, "p": p, "q": q.to_numpy()}).groupby("q", observed=True):
        out.append({"p_mean": float(g["p"].mean()), "freq_up": float(g["y"].mean()),
                    "n": int(len(g))})
    return out


def evaluate(ds: pd.DataFrame, pred: pd.DataFrame) -> dict:
    d = ds.loc[pred.index]
    res = _metrics_block(d, pred)
    res["by_window"] = {
        w: _metrics_block(d[d["window"] == w], pred[d["window"] == w], ci=False)
        for w in sorted(d["window"].unique()) if (d["window"] == w).sum() >= 30
    }
    res["calibration"] = calibration_table(d["y_up"].to_numpy(), pred["p_up"].to_numpy())
    res["period"] = {"start": d.index.min().isoformat(), "end": d.index.max().isoformat()}
    return res


def gates(m: dict) -> list[dict]:
    """Critères de passage de la feuille de route, évalués hors-échantillon."""
    lo, hi = GATE_COVERAGE
    return [
        {"id": "vol", "phase": 1,
         "label": "Erreur d'amplitude inférieure au benchmark VIX",
         "value": m["mae_range_bp"], "threshold": m["mae_range_vix_bp"], "unit": "bp",
         "passed": bool(m["mae_range_bp"] < m["mae_range_vix_bp"])},
        {"id": "auc", "phase": 2,
         "label": f"AUC de la direction supérieure à {GATE_AUC:.2f}",
         "value": m["auc"], "threshold": GATE_AUC, "unit": "",
         "passed": bool(m["auc"] > GATE_AUC)},
        {"id": "auc_ci", "phase": 2,
         "label": "Borne basse de l'intervalle de confiance de l'AUC supérieure à 0,50",
         "value": m["auc_ci_low"], "threshold": 0.5, "unit": "",
         "passed": bool(m["auc_ci_low"] > 0.5)},
        {"id": "coverage", "phase": 2,
         "label": "Couverture de la fourchette 10-90 % proche de 80 %",
         "value": m["coverage_10_90"], "threshold": f"{lo:.2f}-{hi:.2f}", "unit": "",
         "passed": bool(lo <= m["coverage_10_90"] <= hi)},
        {"id": "brier", "phase": 2,
         "label": "Score de Brier meilleur que la prévision naïve",
         "value": m["brier"], "threshold": m["brier_naive"], "unit": "",
         "passed": bool(m["brier"] < m["brier_naive"])},
    ]


def direction_reliable(gate_list: list[dict]) -> bool:
    ok = {g["id"]: g["passed"] for g in gate_list}
    return bool(ok.get("auc") and ok.get("auc_ci") and ok.get("brier"))
