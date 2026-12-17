"""Moteurs d'amplitude (points 1 et 2) : plusieurs façons de prévoir l'amplitude haut-bas d'un créneau,
mises en concurrence sur les mêmes créneaux hors-échantillon.

  ml     : l'amplitude du modèle principal (gradient boosting, voir models.py)
  vix    : le VIX à 30 jours converti en mouvement de créneau, calibré par un coefficient médian
  vix1d  : idem avec le VIX à 1 jour (volatilité implicite du jour), quand la série existe
  har    : régression log-log de type HAR-RV (volatilité réalisée du jour, de la semaine, du mois),
           profil horaire du créneau, jours de publication, VIX1D et mouvement implicite des options
           dès que leur historique est assez long
  blend  : moyenne géométrique de har et ml

Les variables dont l'historique se construit avec le temps (mouvement implicite des options) entrent
dans HAR automatiquement dès 300 créneaux renseignés ; le champion ne change que si cela améliore le test.

Le moteur en service est choisi par champion.pick (marge et majorité de blocs) : il ne change que
si un autre fait mieux de façon nette sur des données jamais vues.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from . import champion as ch
from .evaluate import purged_splits

RF = 1.596
STATE_KEY = "range_engine"
BASE_COLS = ["rv_d", "rv_w", "rv_m", "seas_rv", "ewma_vol", "vix_move"]
DENSE_LOG_COLS = ["vix1d_move"]                     # utilisée si renseignée sur au moins 80 % des lignes
SPARSE_LOG_COLS = ["x_imp_move"]                    # historique qui se construit jour après jour
MIN_SPARSE_ROWS = 300                               # créneaux renseignés minimum pour l'activer (comme tiers.py)
FLAG_COLS = ["macro_hi_win", "macro_hi_day", "fomc_day", "win_us", "macro_win"]
MIN_RARE = 0.8                                       # part minimale de lignes renseignées (entraînement)


def _design(X: pd.DataFrame, cols_log: list[str], cols_flag: list[str]) -> np.ndarray:
    parts = [np.log(np.maximum(X[c].to_numpy(dtype=float), 1e-6)) for c in cols_log]
    parts += [X[c].to_numpy(dtype=float) for c in cols_flag]
    return np.column_stack(parts)


class HarEngine:
    """Régression Ridge de log(amplitude) sur les log-volatilités et les indicateurs de calendrier."""

    def __init__(self, alpha: float = 8.0):
        self.alpha = alpha

    def fit(self, X: pd.DataFrame, y_range) -> "HarEngine":
        self.cols_log = [c for c in BASE_COLS if c in X and X[c].notna().all()]
        self.cols_log += [c for c in DENSE_LOG_COLS if c in X and X[c].notna().mean() >= MIN_RARE]
        self.cols_log += [c for c in SPARSE_LOG_COLS if c in X and int(X[c].notna().sum()) >= MIN_SPARSE_ROWS]
        self.cols_flag = [c for c in FLAG_COLS if c in X and X[c].notna().all() and X[c].nunique() > 1]
        Z = _design(X, self.cols_log, self.cols_flag)
        y = np.log(np.asarray(y_range, dtype=float))
        self.m = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), Ridge(alpha=self.alpha)).fit(Z, y)
        self.smear = float(np.mean(np.exp(y - self.m.predict(Z))))     # correction de Duan
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        Z = _design(X, self.cols_log, self.cols_flag)
        return np.exp(self.m.predict(Z)) * self.smear


class ScaledEngine:
    """Un benchmark de volatilité implicite (VIX ou VIX1D) multiplié par un coefficient médian."""

    def __init__(self, col: str):
        self.col = col

    def fit(self, X: pd.DataFrame, y_range) -> "ScaledEngine":
        base = self._base(X)
        self.c = float(np.nanmedian(np.asarray(y_range, dtype=float) / (RF * base)))
        return self

    def _base(self, X: pd.DataFrame) -> np.ndarray:
        b = X[self.col].to_numpy(dtype=float)
        fb = X["vix_move"].to_numpy(dtype=float)
        return np.where(np.isfinite(b) & (b > 0), b, fb)

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return RF * self._base(X) * self.c


def _make(name: str, X: pd.DataFrame):
    if name == "har":
        return HarEngine()
    if name == "vix":
        return ScaledEngine("vix_move")
    if name == "vix1d":
        return ScaledEngine("vix1d_move")
    raise ValueError(name)


def available(ds: pd.DataFrame) -> list[str]:
    names = ["vix", "har"]
    if "vix1d_move" in ds and ds["vix1d_move"].notna().mean() >= MIN_RARE:
        names.append("vix1d")
    return names


def select(ds: pd.DataFrame, pred_ml: pd.DataFrame, n_splits: int = 5, state_path=None,
           now: pd.Timestamp | None = None, force: str | None = None, margin: float = 0.01) -> dict:
    """Évalue les moteurs hors-échantillon, choisit le champion, ajuste les moteurs sur tout l'historique.
    `pred_ml` : prévisions walk-forward du modèle principal (mêmes créneaux de test)."""
    names = available(ds)
    oos: dict[str, list] = {n: [] for n in names}
    idx_parts, fold_of = [], []
    f = 0
    for tr, te in purged_splits(ds, n_splits):
        if len(tr) < 100:
            continue
        Xtr, ytr, Xte = ds.iloc[tr], ds.iloc[tr]["y_range"], ds.iloc[te]
        for n in names:
            oos[n].append(pd.Series(_make(n, Xtr).fit(Xtr, ytr).predict(Xte), index=Xte.index))
        idx_parts.append(Xte.index)
        fold_of += [f] * len(te)
        f += 1
    idx = idx_parts[0].append(idx_parts[1:]) if len(idx_parts) > 1 else idx_parts[0]
    preds = {n: pd.concat(v).reindex(idx) for n, v in oos.items()}
    preds["ml"] = pred_ml["range"].reindex(idx)
    if "har" in preds:
        preds["blend"] = np.sqrt(preds["har"] * preds["ml"])
    y = ds.loc[idx, "y_range"]
    fold_of = np.asarray(fold_of)
    scores, folds = {}, {}
    for n, p in preds.items():
        e = (y - p).abs()
        scores[n] = float(e.mean() * 1e4)
        folds[n] = np.array([e[fold_of == k].mean() * 1e4 for k in range(f)])
    champ_prev = ch.current(state_path, STATE_KEY)
    active, why = ch.pick(scores, folds, champ_prev, default="ml", margin=margin)
    if force:
        active, why = force, "moteur imposé manuellement"
    history = ch.record(state_path, STATE_KEY, active, why,
                        {k: round(v, 2) for k, v in scores.items()}, now)
    fitted = {n: _make(n, ds).fit(ds, ds["y_range"]) for n in names}
    table = [{"engine": n, "mae_bp": round(scores[n], 2), "active": n == active,
              "blocks_better_than_active": int((folds[n] < folds[active]).sum()) if n != active else None,
              "n_blocks": int(f)} for n in sorted(scores, key=scores.get)]
    pred = pred_ml.copy()
    pred["range"] = preds[active].reindex(pred.index).fillna(pred_ml["range"])
    return {"active": active, "why": why, "scores": scores, "table": table, "fitted": fitted,
            "preds": preds, "pred": pred, "history": history}


def predict_live(sel: dict, X: pd.DataFrame, ml_range: float) -> float:
    """Amplitude du moteur actif pour une ligne de variables (fraction du prix de référence)."""
    a, fitted = sel["active"], sel["fitted"]
    if a == "ml":
        return float(ml_range)
    if a == "blend":
        return float(np.sqrt(float(fitted["har"].predict(X)[0]) * ml_range))
    return float(fitted[a].predict(X)[0])


def live_guard(log: pd.DataFrame, oos_mae_bp: float, min_n: int = 30, tol: float = 1.5) -> dict:
    """Compare l'erreur d'amplitude réellement observée sur les prévisions publiées à celle de la validation.
    Au-delà de `tol` fois l'erreur attendue, le moteur est jugé dégradé (repli sur le benchmark VIX)."""
    d = log[log["realized_range"].notna()] if len(log) else log
    n = int(len(d))
    if n < min_n:
        return {"status": "insufficient", "n": n, "message": f"{n} créneaux jugés sur {min_n} requis pour comparer au test."}
    live = float((d["range"] - d["realized_range"]).abs().mean() * 1e4)
    ratio = live / max(oos_mae_bp, 1e-9)
    if ratio > tol:
        return {"status": "degraded", "n": n, "live_mae_bp": live, "ratio": ratio,
                "message": f"erreur réelle {live:.1f} bp, soit {ratio:.1f} fois celle du test : repli sur le benchmark VIX."}
    return {"status": "ok", "n": n, "live_mae_bp": live, "ratio": ratio,
            "message": f"erreur réelle {live:.1f} bp, cohérente avec le test ({ratio:.1f} fois)."}


def apply_guard(sel: dict, guard: dict, state_path=None, now=None) -> dict:
    """Si la prévision publiée s'écarte trop de ce que le test promettait, repli sur le benchmark VIX calibré."""
    if guard.get("status") != "degraded" or sel["active"] == "vix" or "vix" not in sel["preds"]:
        return sel
    why = "repli sur vix : " + guard["message"]
    sel["active"], sel["why"] = "vix", why
    sel["pred"]["range"] = sel["preds"]["vix"].reindex(sel["pred"].index).fillna(sel["pred"]["range"])
    sel["history"] = ch.record(state_path, STATE_KEY, "vix", why, {k: round(v, 2) for k, v in sel["scores"].items()}, now)
    for r in sel["table"]:
        r["active"] = r["engine"] == "vix"
    return sel
