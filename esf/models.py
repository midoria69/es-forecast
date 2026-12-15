"""Modèles : régimes de volatilité, direction calibrée, fourchette conforme, amplitude.

- Régime : mélange gaussien à 2 états (calme / agité), ajusté sur l'entraînement seul.
- Direction : moyenne d'un gradient boosting et d'une régression logistique, puis
  calibration de Platt sur un bloc final (pente bornée à >= 0).
- Fourchette 10-90 % : régressions quantiles du rendement normalisé par le mouvement
  implicite du VIX, puis correction conforme (CQR) sur le même bloc.
- Amplitude haut-bas : régression du log du rapport amplitude / benchmark VIX (le modèle
  apprend une correction autour du benchmark), avec correction de Duan.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import (ExtraTreesClassifier, HistGradientBoostingClassifier,
                              HistGradientBoostingRegressor)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.mixture import GaussianMixture
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

# Trois niveaux de modèles qui se relaient (voir tiers.py) :
#   1 « Socle »      : régression logistique + gradient boosting peu profond, variables de base
#   2 « Ensemble »   : gradient boosting + régression logistique, toutes les variables disponibles
#   3 « Empilement » : + forêt d'arbres extrêmes, amplitude par moyenne de deux modèles,
#                      + variables d'options et de 5 minutes dès qu'elles ont assez d'historique
CORE_FEATURES = ["win_us", "dow", "r1", "r6", "r24", "rv_d", "rv_w", "rv_m", "rv_ratio", "ewma_vol",
                 "seas_rv", "vix", "vix_move", "rv_vs_vix", "trend_fast", "trend_slow",
                 "macro_win", "macro_day"]
HGB_BY_TIER = {1: dict(max_depth=2, max_iter=80, min_samples_leaf=40),
               2: {},
               3: dict(max_iter=220, learning_rate=0.04, min_samples_leaf=25)}
REGIME_COLS = ["rv_ratio", "rv_d", "vix", "trend_fast"]
MIN_FOR_CALIBRATION = 300
RANGE_FACTOR = 1.596  # E[haut-bas] d'un mouvement brownien = 2*sqrt(2/pi) * sigma


def _scale(X: pd.DataFrame) -> np.ndarray:
    """Mouvement implicite ±1σ du créneau (VIX) : échelle de normalisation."""
    return np.maximum(X["vix_move"].to_numpy(dtype=float), 1e-6)


def _logit(p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


class RegimeModel:
    def fit(self, X: pd.DataFrame) -> "RegimeModel":
        self.scaler = StandardScaler().fit(X[REGIME_COLS])
        Z = self.scaler.transform(X[REGIME_COLS])
        self.gmm = GaussianMixture(n_components=2, covariance_type="full",
                                   n_init=3, random_state=0).fit(Z)
        self.hi = int(np.argmax(self.gmm.means_[:, REGIME_COLS.index("rv_d")]))
        return self

    def proba_high(self, X: pd.DataFrame) -> np.ndarray:
        Z = self.scaler.transform(X[REGIME_COLS])
        return self.gmm.predict_proba(Z)[:, self.hi]


class ForecastModel:
    def __init__(self, features: list[str], seed: int = 0, cal_frac: float = 0.2, tier: int = 2):
        self.tier = tier
        feats = [f for f in features if f in CORE_FEATURES] if tier == 1 else list(features)
        self.features = feats or list(features)
        self.seed = seed
        self.cal_frac = cal_frac
        self.cols_ = self.features + ["p_highvol"]

    def _hgb(self, cls, **kw):
        base = dict(max_depth=3, learning_rate=0.05, max_iter=150, min_samples_leaf=30,
                    l2_regularization=1.0, random_state=self.seed)
        base.update(HGB_BY_TIER[self.tier])
        base.update(kw)
        return cls(**base)

    def _with_regime(self, X: pd.DataFrame) -> pd.DataFrame:
        Xr = X[self.features].copy()
        Xr["p_highvol"] = self.regime.proba_high(X)
        return Xr

    def fit(self, X: pd.DataFrame, Y: pd.DataFrame) -> "ForecastModel":
        """X : variables ; Y : colonnes y_up, y_ret, y_range. Lignes triées par date."""
        n = len(X)
        n_cal = int(n * self.cal_frac) if n >= MIN_FOR_CALIBRATION else 0
        tr = slice(0, n - n_cal)
        ca = slice(n - n_cal, n)

        # Une variable constante (ou presque vide) sur l'entraînement n'apporte rien et fait échouer le binning.
        self.features = [f for f in self.features if X.iloc[tr][f].nunique() >= 2] or self.features
        self.cols_ = self.features + ["p_highvol"]
        self.regime = RegimeModel().fit(X.iloc[tr])
        Xr = self._with_regime(X)
        Xt, Yt = Xr.iloc[tr], Y.iloc[tr]

        self.clfs = []
        if self.tier >= 2:
            self.clfs.append(self._hgb(HistGradientBoostingClassifier).fit(Xt, Yt["y_up"]))
        self.clfs.append(make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                                       LogisticRegression(C=0.05, max_iter=500)).fit(Xt, Yt["y_up"]))
        if self.tier == 1:
            self.clfs.append(self._hgb(HistGradientBoostingClassifier).fit(Xt, Yt["y_up"]))
        if self.tier >= 3:
            self.clfs.append(make_pipeline(
                SimpleImputer(strategy="median"),
                ExtraTreesClassifier(n_estimators=300, min_samples_leaf=20, max_features=0.5,
                                     random_state=self.seed, n_jobs=1)).fit(Xt, Yt["y_up"]))
        sc_t = _scale(X.iloc[tr])
        z_t = Yt["y_ret"].to_numpy() / sc_t
        self.q = {a: self._hgb(HistGradientBoostingRegressor, loss="quantile", quantile=a)
                  .fit(Xt, z_t) for a in (0.1, 0.5, 0.9)}
        y_rng = np.log(Yt["y_range"].to_numpy() / (RANGE_FACTOR * sc_t))
        self.rng_model = self._hgb(HistGradientBoostingRegressor).fit(Xt, y_rng)
        self.rng_ridge = None
        if self.tier >= 3:
            self.rng_ridge = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                                           Ridge(alpha=50.0)).fit(Xt, y_rng)

        self.base_rate = float(Yt["y_up"].mean())
        self.platt = None
        self.cal_done = bool(n_cal)
        self.cqr = 0.0
        self.smear = 1.0
        if n_cal:
            Xc, Yc = Xr.iloc[ca], Y.iloc[ca]
            raw = self._raw_p(Xc)
            if Yc["y_up"].nunique() == 2:
                lg = LogisticRegression().fit(_logit(raw).reshape(-1, 1), Yc["y_up"])
                if lg.coef_[0, 0] > 0:
                    self.platt = lg
                else:  # le modèle n'a aucun pouvoir prédictif hors-échantillon : base rate
                    self.base_rate = float(Yc["y_up"].mean())
            lo, hi = self.q[0.1].predict(Xc), self.q[0.9].predict(Xc)
            sc_c = _scale(X.iloc[ca])
            y = Yc["y_ret"].to_numpy() / sc_c
            scores = np.maximum(lo - y, y - hi)
            k = min(1.0, np.ceil((len(scores) + 1) * 0.8) / len(scores))
            self.cqr = float(np.quantile(scores, k, method="higher"))
            resid = np.log(Yc["y_range"].to_numpy() / (RANGE_FACTOR * sc_c)) - self._rng_pred(Xc)
            self.smear = float(np.mean(np.exp(resid)))
        return self

    def _raw_p(self, Xr: pd.DataFrame) -> np.ndarray:
        return np.mean([c.predict_proba(Xr)[:, 1] for c in self.clfs], axis=0)

    def _rng_pred(self, Xr: pd.DataFrame) -> np.ndarray:
        a = self.rng_model.predict(Xr)
        return a if self.rng_ridge is None else 0.5 * (a + self.rng_ridge.predict(Xr))

    def predict(self, X: pd.DataFrame) -> pd.DataFrame:
        Xr = self._with_regime(X)
        raw = self._raw_p(Xr)
        if self.platt is not None:
            p = self.platt.predict_proba(_logit(raw).reshape(-1, 1))[:, 1]
        elif self.cal_done:  # calibration tentée mais sans pouvoir prédictif : taux de base
            p = np.full(len(Xr), self.base_rate)
        else:  # échantillon trop petit pour calibrer
            p = raw
        sc = _scale(X)
        q = np.sort(np.column_stack([
            self.q[0.1].predict(Xr) - self.cqr,
            self.q[0.5].predict(Xr),
            self.q[0.9].predict(Xr) + self.cqr,
        ]), axis=1) * sc[:, None]
        rng = RANGE_FACTOR * sc * np.exp(self._rng_pred(Xr)) * self.smear
        return pd.DataFrame({"p_up": p, "q10": q[:, 0], "q50": q[:, 1], "q90": q[:, 2],
                             "range": rng, "p_highvol": Xr["p_highvol"].to_numpy()},
                            index=X.index)
