"""Point 3 : excursions haute et basse séparées.

L'amplitude haut-bas ne dit pas où le prix ira chercher son extrême. Ici on prévoit séparément
  - la hausse maximale depuis le prix d'entrée (haut du créneau),
  - la baisse maximale depuis le prix d'entrée (bas du créneau),
chacune à deux niveaux : médiane (50 %) et prudent (80 %). Le résultat sert à placer stop et objectif.

Trois candidats se concurrencent hors-échantillon (champion.pick) :
  base : quantiles historiques non conditionnels (la référence à battre)
  core : gradient boosting peu profond sur les variables de base
  full : gradient boosting plus riche sur toutes les variables (utile quand l'historique grandit)
Le modèle n'est publié que s'il bat la référence (perte « pinball » plus basse) ; sinon la référence est publiée.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from . import champion as ch
from .evaluate import purged_splits
from .models import CORE_FEATURES

QUANTS = (0.5, 0.8)
STATE_KEY = "excursion"
MIN_FOR_CALIBRATION = 300


def _targets(Y: pd.DataFrame) -> dict[str, np.ndarray]:
    return {"up": np.maximum(Y["y_maxup"].to_numpy(dtype=float), 0.0),
            "dn": np.maximum(-Y["y_maxdn"].to_numpy(dtype=float), 0.0)}


def _scale(X: pd.DataFrame) -> np.ndarray:
    return np.maximum(X["vix_move"].to_numpy(dtype=float), 1e-6)


def pinball(y: np.ndarray, q: np.ndarray, a: float) -> float:
    d = y - q
    return float(np.mean(np.maximum(a * d, (a - 1) * d)))


class BaselineExcursion:
    def fit(self, X, Y):
        z = {k: v / _scale(X) for k, v in _targets(Y).items()}
        self.q = {(s, a): float(np.quantile(z[s], a)) for s in ("up", "dn") for a in QUANTS}
        return self

    def predict(self, X):
        sc = _scale(X)
        return {(s, a): np.full(len(X), self.q[(s, a)]) * sc for s in ("up", "dn") for a in QUANTS}


class QuantileExcursion:
    def __init__(self, features: list[str], deep: bool, seed: int = 0):
        self.features, self.deep, self.seed = features, deep, seed

    def _hgb(self, a):
        kw = dict(max_depth=3, max_iter=120, learning_rate=0.05, min_samples_leaf=25) if self.deep \
            else dict(max_depth=2, max_iter=60, learning_rate=0.05, min_samples_leaf=40)
        return HistGradientBoostingRegressor(loss="quantile", quantile=a, l2_regularization=1.0,
                                             random_state=self.seed, **kw)

    def fit(self, X, Y):
        n = len(X)
        n_cal = int(n * 0.2) if n >= MIN_FOR_CALIBRATION else 0
        tr, ca = slice(0, n - n_cal), slice(n - n_cal, n)
        self.features = [f for f in self.features if X.iloc[tr][f].nunique() >= 2] or self.features
        z = {k: v / _scale(X) for k, v in _targets(Y).items()}
        self.m = {(s, a): self._hgb(a).fit(X.iloc[tr][self.features], z[s][tr]) for s in z for a in QUANTS}
        self.shift = {k: 0.0 for k in self.m}
        if n_cal:   # correction conforme à un côté : la couverture réelle sur le bloc final doit valoir a
            for (s, a), m in self.m.items():
                r = z[s][ca] - m.predict(X.iloc[ca][self.features])
                k = min(1.0, np.ceil((len(r) + 1) * a) / len(r))
                self.shift[(s, a)] = float(np.quantile(r, k, method="higher"))
        return self

    def predict(self, X):
        sc = _scale(X)
        out = {k: np.maximum(m.predict(X[self.features]) + self.shift[k], 0.0) * sc for k, m in self.m.items()}
        for s in ("up", "dn"):      # les quantiles ne se croisent pas
            out[(s, 0.8)] = np.maximum(out[(s, 0.8)], out[(s, 0.5)])
        return out


def candidates(usable: list[str]) -> dict:
    core = [f for f in usable if f in CORE_FEATURES or f in ("vix1d_move", "vix1d_vs_vix", "rv_vs_vix1d")]
    full = [f for f in usable if not f.startswith(("x_", "m5_"))]
    return {"base": lambda: BaselineExcursion(),
            "core": lambda: QuantileExcursion(core or usable, deep=False),
            "full": lambda: QuantileExcursion(full or usable, deep=True)}


def select(ds: pd.DataFrame, usable: list[str], n_splits: int = 5, state_path=None,
           now: pd.Timestamp | None = None) -> dict:
    cands = candidates(usable)
    oos = {n: [] for n in cands}
    idx_parts, fold_of, f = [], [], 0
    for tr, te in purged_splits(ds, n_splits):
        if len(tr) < 100:
            continue
        Xtr, Xte = ds.iloc[tr], ds.iloc[te]
        for n, mk in cands.items():
            oos[n].append(mk().fit(Xtr, Xtr).predict(Xte))
        idx_parts.append(Xte.index)
        fold_of += [f] * len(te)
        f += 1
    idx = idx_parts[0].append(idx_parts[1:]) if len(idx_parts) > 1 else idx_parts[0]
    fold_of = np.asarray(fold_of)
    y = _targets(ds.loc[idx])
    pred = {n: {k: np.concatenate([p[k] for p in parts]) for k in parts[0]} for n, parts in oos.items()}
    scores, folds = {}, {}
    for n, p in pred.items():
        per = np.array([[pinball(y[s][fold_of == k], p[(s, a)][fold_of == k], a) for s in ("up", "dn") for a in QUANTS]
                        for k in range(f)])
        folds[n] = per.mean(axis=1) * 1e4
        scores[n] = float(folds[n].mean())
    champ_prev = ch.current(state_path, STATE_KEY)
    active, why = ch.pick(scores, folds, champ_prev, default="base")
    history = ch.record(state_path, STATE_KEY, active, why, {k: round(v, 3) for k, v in scores.items()}, now)
    use_model = active != "base"
    pb = pred[active]
    cover = {f"{s}_{int(a * 100)}": float(np.mean(y[s] <= pb[(s, a)])) for s in ("up", "dn") for a in QUANTS}
    skill = {"all": 1 - scores[active] / scores["base"] if scores["base"] > 0 else 0.0}
    final = cands[active]().fit(ds, ds)
    return {"active": active, "why": why, "use_model": use_model, "scores": scores, "coverage": cover,
            "skill": skill, "n": int(len(idx)), "final": final, "history": history}


def predict_row(sel: dict, X: pd.DataFrame, price: float) -> dict:
    p = sel["final"].predict(X)
    return {"up50": float(p[("up", 0.5)][0]) * price, "up80": float(p[("up", 0.8)][0]) * price,
            "dn50": float(p[("dn", 0.5)][0]) * price, "dn80": float(p[("dn", 0.8)][0]) * price}
