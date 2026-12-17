import json

import numpy as np
import pandas as pd

from esf import tiers as tr
from esf.data import data_warnings, validate_es


def _bars(n=800):
    idx = pd.date_range("2025-01-01", periods=n, freq="1h", tz="Europe/Paris")
    c = 5000 + np.cumsum(np.random.default_rng(0).normal(0, 2, n))
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1000.0}, index=idx)


def test_validate_rejects_non_numeric_and_negative_volume():
    es = _bars()
    assert validate_es(es) == []
    bad = es.copy(); bad["close"] = bad["close"].astype(str)
    assert any("non numérique" in i for i in validate_es(bad))
    neg = es.copy(); neg.iloc[10, neg.columns.get_loc("volume")] = -5
    assert "volumes négatifs" in validate_es(neg)


def test_data_warnings_flag_bad_tick_but_not_clean_data():
    es = _bars()
    assert data_warnings(es) == []
    es.iloc[300, es.columns.get_loc("close")] *= 1.2          # +20 % en une barre
    assert any("saut" in w for w in data_warnings(es))


def test_model_state_records_scores_on_switch(tmp_path):
    p = tmp_path / "state.json"
    h = tr._update_state(p, 1, "départ", pd.Timestamp("2026-12-01", tz="Europe/Paris"),
                         {"1": {"brier": 0.25, "auc": 0.51}})
    assert h[-1]["scores"]["1"]["brier"] == 0.25
    h = tr._update_state(p, 2, "relais", pd.Timestamp("2026-12-20", tz="Europe/Paris"),
                         {"1": {"brier": 0.25}, "2": {"brier": 0.248}})
    assert len(h) == 2 and h[-1]["to"] == 2 and "2" in h[-1]["scores"]
    assert json.loads(p.read_text())["active"] == 2
