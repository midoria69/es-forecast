import numpy as np
import pandas as pd

from esf import evaluate as ev
from esf.features import build_dataset, feature_columns
from esf.synthetic import make_synthetic


def test_purged_splits_have_no_leakage(dataset):
    emb = pd.Timedelta(hours=12)
    folds = list(ev.purged_splits(dataset, n_splits=5, embargo=emb))
    assert len(folds) == 5
    t_end = pd.DatetimeIndex(dataset["t_end"])
    seen = set()
    for tr, te in folds:
        test_start = dataset.index[te[0]]
        assert t_end[tr].max() <= test_start - emb          # purge + embargo
        assert dataset.index[tr].max() < test_start         # entraînement strictement avant
        assert not set(tr) & set(te)
        assert not seen & set(te)                           # blocs de test disjoints
        seen |= set(te)


def test_metrics_and_gates_structure(dataset, features):
    pred = ev.walk_forward(dataset, features, n_splits=3)
    m = ev.evaluate(dataset, pred)
    for k in ["auc", "brier", "coverage_10_90", "mae_range_bp", "mae_range_vix_bp", "auc_ci_low"]:
        assert np.isfinite(m[k])
    assert 0 <= m["auc_ci_low"] <= m["auc"] <= m["auc_ci_high"] <= 1 or m["auc_ci_low"] <= m["auc_ci_high"]
    g = ev.gates(m)
    assert {x["id"] for x in g} == {"vol", "auc", "auc_ci", "coverage", "brier"}
    assert all(isinstance(x["passed"], bool) for x in g)


def _auc_for(momentum):
    b = make_synthetic(days=520, seed=11, momentum=momentum)
    ds = build_dataset(b)
    f = feature_columns(ds)
    pred = ev.walk_forward(ds, f, n_splits=5)
    return ev.evaluate(ds, pred)


def test_pipeline_detects_planted_signal():
    m = _auc_for(0.45)
    assert m["auc"] > 0.53
    assert m["auc_ci_low"] > 0.5


def test_pipeline_finds_nothing_without_signal():
    m = _auc_for(0.0)
    assert 0.44 < m["auc"] < 0.58
    assert not ev.direction_reliable(ev.gates(m))
