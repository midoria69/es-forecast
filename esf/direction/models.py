"""Les quatre modèles de direction. Chacun : fit(X, y) puis predict(X) -> p(hausse) dans [0, 1].

Un modèle qui ne peut pas voter (données insuffisantes) renvoie NaN : il n'est ni compté, ni jugé.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from . import config as C
from .features import M1_COLS, M2_COLS, M3_COLS, M3_SIGNS


def _clip(p):
    return np.clip(np.asarray(p, dtype=float), *C.CLIP)


def _logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def _split_time(n: int, frac: float = 0.8):
    k = max(int(n * frac), 1)
    return slice(0, k), slice(k, n)


class Model1:
    """Régression logistique L2 + recalibration de Platt (sur les derniers 20 % de l'apprentissage, dans l'ordre du temps)."""
    id, cols = "m1", M1_COLS
    version = 1

    def fit(self, X: pd.DataFrame, y: np.ndarray):
        X = X[self.cols]
        a0, _ = _split_time(len(X))
        self.keep_ = [c for c in self.cols if X[c].iloc[a0].notna().sum() >= 20]
        if len(X) < 60 or len(self.keep_) == 0 or len(np.unique(y)) < 2:
            self.ok_ = False
            return self
        a, b = _split_time(len(X))
        Xa, Xb = X[self.keep_].iloc[a], X[self.keep_].iloc[b]
        self.base_ = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                                   LogisticRegression(C=0.1, max_iter=500))
        self.base_.fit(Xa, y[a])
        self.platt_ = None
        if len(np.unique(y[b])) == 2 and len(y[b]) >= 20:
            z = _logit(self.base_.predict_proba(Xb)[:, 1]).reshape(-1, 1)
            self.platt_ = LogisticRegression(C=1e6, max_iter=200).fit(z, y[b])
        self.ok_ = True
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        if not getattr(self, "ok_", False):
            return np.full(len(X), np.nan)
        p = self.base_.predict_proba(X[self.keep_])[:, 1]
        if self.platt_ is not None:
            p = self.platt_.predict_proba(_logit(p).reshape(-1, 1))[:, 1]
        return _clip(p)


class Model2:
    """Gradient boosting (sklearn HistGradientBoosting : LightGBM/XGBoost ne sont pas requis).
    Profondeur 3, apprentissage lent, nombre d'arbres choisi par arrêt précoce sur les derniers 20 % (ordre du temps)."""
    id, cols = "m2", M2_COLS
    version = 1

    def _new(self, n_iter: int):
        return HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=n_iter,
                                              min_samples_leaf=30, l2_regularization=1.0,
                                              early_stopping=False, random_state=0)

    def fit(self, X: pd.DataFrame, y: np.ndarray):
        a, b = _split_time(len(X))
        # une variable doit avoir au moins 20 valeurs dans la partie d'apprentissage ET dans la validation
        cols = [c for c in dict.fromkeys(self.cols) if c in X.columns
                and X[c].iloc[a].notna().sum() >= 20 and X[c].iloc[b].notna().sum() >= 5]
        self.keep_ = cols
        if len(X) < 100 or not cols or len(np.unique(y)) < 2:
            self.ok_ = False
            return self
        Xc = X[cols]
        if len(np.unique(y[a])) < 2 or len(np.unique(y[b])) < 2:
            self.ok_ = False
            return self
        probe = self._new(300).fit(Xc.iloc[a], y[a])
        losses = []
        for p in probe.staged_predict_proba(Xc.iloc[b]):
            pp = np.clip(p[:, 1], 1e-6, 1 - 1e-6)
            losses.append(-np.mean(y[b] * np.log(pp) + (1 - y[b]) * np.log(1 - pp)))
        self.n_trees_ = int(np.argmin(losses)) + 1
        self.model_ = self._new(max(self.n_trees_, 5)).fit(Xc, y)
        self.ok_ = True
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        if not getattr(self, "ok_", False):
            return np.full(len(X), np.nan)
        return _clip(self.model_.predict_proba(X[self.keep_])[:, 1])


class Model3:
    """Score fixe à signes a priori (momentum +, distances aux niveaux -) puis calibration de Platt (1 paramètre + biais)."""
    id, cols = "m3", M3_COLS
    version = 1

    def _score(self, X):
        Z = (X[M3_COLS] - self.mu_) / self.sd_
        return sum(M3_SIGNS[c] * Z[c] for c in M3_COLS).to_numpy() / len(M3_COLS)

    def fit(self, X: pd.DataFrame, y: np.ndarray):
        ok = X["m3_ok"].astype(bool).to_numpy() & X[M3_COLS].notna().all(axis=1).to_numpy()
        self.n_train_ = int(ok.sum())
        if self.n_train_ < C.M3_MIN_ROWS or len(np.unique(y[ok])) < 2:
            self.ok_ = False
            return self
        Xo = X.loc[ok, M3_COLS]
        self.mu_, self.sd_ = Xo.mean(), Xo.std(ddof=0).replace(0, 1.0)
        s = self._score(Xo).reshape(-1, 1)
        self.platt_ = LogisticRegression(C=1.0, max_iter=200).fit(s, y[ok])
        self.ok_ = True
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        out = np.full(len(X), np.nan)
        if not getattr(self, "ok_", False):
            return out
        ok = X["m3_ok"].astype(bool).to_numpy() & X[M3_COLS].notna().all(axis=1).to_numpy()
        if ok.any():
            s = self._score(X.loc[ok, M3_COLS]).reshape(-1, 1)
            out[ok] = _clip(self.platt_.predict_proba(s)[:, 1])
        return out


class Model4:
    """Taux de base bayésien par type de créneau : prior Beta(1,1), p = (hausses + 1) / (total + 2)."""
    id, cols = "m4", []
    version = 1

    def fit(self, X: pd.DataFrame, y: np.ndarray):
        self.counts_ = {}
        for w in sorted(X["window"].unique()):
            m = (X["window"] == w).to_numpy()
            self.counts_[w] = (int(y[m].sum()), int(m.sum()))
        self.ok_ = True
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        out = []
        for w in X["window"]:
            u, n = self.counts_.get(w, (0, 0))
            out.append((u + 1) / (n + 2))
        return np.asarray(out, dtype=float)


MODEL_CLASSES = {"m1": Model1, "m2": Model2, "m3": Model3, "m4": Model4}


def fit_all(X: pd.DataFrame, y: np.ndarray) -> dict:
    return {k: cls().fit(X, y) for k, cls in MODEL_CLASSES.items()}


def predict_all(models: dict, X: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({k: m.predict(X) for k, m in models.items()}, index=X.index)
