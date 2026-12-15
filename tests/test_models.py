import numpy as np
import pandas as pd

from esf.models import ForecastModel


def test_forecast_shapes_and_constraints(dataset, features):
    n = int(len(dataset) * 0.8)
    m = ForecastModel(features, seed=0).fit(dataset[features].iloc[:n], dataset.iloc[:n])
    p = m.predict(dataset[features].iloc[n:])
    assert len(p) == len(dataset) - n
    assert p["p_up"].between(0, 1).all()
    assert (p["q10"] <= p["q50"]).all() and (p["q50"] <= p["q90"]).all()
    assert (p["range"] > 0).all()
    assert p["p_highvol"].between(0, 1).all()
    assert not p.isna().any().any()


def test_forecast_is_deterministic(dataset, features):
    a = ForecastModel(features, seed=1).fit(dataset[features], dataset).predict(dataset[features].tail(20))
    b = ForecastModel(features, seed=1).fit(dataset[features], dataset).predict(dataset[features].tail(20))
    pd.testing.assert_frame_equal(a, b)


def test_small_sample_skips_calibration(dataset, features):
    d = dataset.iloc[:150]
    m = ForecastModel(features).fit(d[features], d)
    assert not m.cal_done
    p = m.predict(d[features].tail(5))
    assert p["p_up"].between(0, 1).all()


def test_interval_coverage_close_to_target(dataset, features):
    n = int(len(dataset) * 0.65)
    m = ForecastModel(features).fit(dataset[features].iloc[:n], dataset.iloc[:n])
    te = dataset.iloc[n:]
    p = m.predict(te[features])
    cov = ((te["y_ret"] >= p["q10"]) & (te["y_ret"] <= p["q90"])).mean()
    assert 0.65 <= cov <= 0.92


def test_nan_extras_are_tolerated(dataset, features):
    d = dataset.copy()
    d["x_gex"] = np.where(np.arange(len(d)) % 3 == 0, np.nan, np.random.default_rng(0).normal(size=len(d)))
    feats = features + ["x_gex"]
    m = ForecastModel(feats).fit(d[feats], d)
    assert not m.predict(d[feats].tail(10)).isna().any().any()
