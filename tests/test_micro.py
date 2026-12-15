"""Microstructure estimée : aucune fuite, cohérence du delta."""
import numpy as np
import pandas as pd

from esf.config import WINDOWS
from esf.features import window_features
from esf.micro import bar_micro, micro5_features, micro_features


def test_micro_features_ignore_bars_from_the_window_onwards(bundle):
    t0 = pd.Timestamp("2026-10-20 14:00", tz="Europe/Paris")
    base, _ = window_features(bundle, t0, WINDOWS["US"])
    es2 = bundle.es.copy()
    after = es2.index >= t0
    es2.loc[after, ["open", "high", "low", "close"]] *= 1.3
    es2.loc[after, "volume"] *= 50
    b5 = bundle.bars5.copy()
    b5.loc[b5.index >= t0, ["open", "high", "low", "close", "volume"]] *= 1.3
    import dataclasses
    changed = dataclasses.replace(bundle, es=es2, bars5=b5)
    again, _ = window_features(changed, t0, WINDOWS["US"])
    for k, v in base.items():
        assert np.isclose(v, again[k], equal_nan=True), k


def test_delta_sign_follows_price_move():
    idx = pd.date_range("2026-01-05", periods=200, freq="h", tz="Europe/Paris")
    rng = np.random.default_rng(0)
    c = 5000 * np.exp(np.cumsum(rng.normal(0, .001, 200)))
    es = pd.DataFrame({"open": np.r_[c[0], c[:-1]], "high": c * 1.001, "low": c * .999, "close": c,
                       "volume": 1000.0}, index=idx)
    m = bar_micro(es)
    up = es["close"].pct_change() > 0.002
    assert (m.loc[up, "delta"] > 0).all()
    f = micro_features(m, es, 150)
    assert -1 <= f["m_imb24"] <= 1 and set(f) >= {"m_delta1", "m_imb4", "m_clv6"}
    assert all(np.isnan(v) for v in micro_features(m, es, 50).values())      # historique insuffisant


def test_micro5_needs_recent_complete_bars(bundle):
    t0 = pd.Timestamp("2026-10-20 14:00", tz="Europe/Paris")
    f = micro5_features(bundle.bars5, t0)
    assert np.isfinite(list(f.values())).all() and 0 <= f["m5_jump"] <= 1
    assert all(np.isnan(v) for v in micro5_features(bundle.bars5, pd.Timestamp("2026-01-05 14:00", tz="Europe/Paris")).values())
    assert all(np.isnan(v) for v in micro5_features(None, t0).values())
