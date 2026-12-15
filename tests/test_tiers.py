"""Relais des trois niveaux de modèles et activation progressive des variables."""
import json

import pandas as pd
import pytest

from esf import tiers
from esf.features import build_dataset, feature_columns
from esf.models import ForecastModel
from esf.synthetic import make_synthetic


def test_sparse_features_activate_only_with_enough_rows(dataset, features):
    usable, status = tiers.usable_features(dataset, features)
    assert not any(c.startswith(("x_", "m5_")) for c in usable)        # < 300 créneaux renseignés
    grp = {s["group"]: s for s in status}
    assert grp["Options et valorisation"]["n_active"] == 0 and grp["Options et valorisation"]["needed"] == 300
    assert "m_imb24" in usable and "ts_3m" in usable                   # variables denses actives


def test_feature_sets_are_nested():
    u = ["win_us", "r1", "rv_d", "vix", "vix_move", "m_imb4", "ts_3m", "x_gex_bn", "m5_jump"]
    t1, t2, t3 = (tiers.feature_set(t, u) for t in (1, 2, 3))
    assert set(t1) <= set(t2) <= set(t3) and "x_gex_bn" in t3 and "x_gex_bn" not in t2 and "m_imb4" not in t1


@pytest.mark.parametrize("tier", [1, 2, 3])
def test_each_tier_fits_and_predicts_sane_outputs(dataset, features, tier):
    usable, _ = tiers.usable_features(dataset, features)
    f = tiers.feature_set(tier, usable)
    m = ForecastModel(f, tier=tier).fit(dataset[f], dataset)
    p = m.predict(dataset[f].tail(20))
    assert p["p_up"].between(0, 1).all() and (p["q10"] < p["q90"]).all() and (p["range"] > 0).all()


def test_tier_is_gated_by_history_and_proof(dataset, features, tmp_path):
    usable, _ = tiers.usable_features(dataset, features)
    state = tmp_path / "state.json"
    few = tiers.choose_tier(dataset, usable, n_splits=3, min_windows={2: 10_000, 3: 20_000}, state_path=state)
    assert few["active"] == 1 and few["eligible"] == [1] and few["next_tier"] == 2
    assert few["windows_missing"] == 10_000 - len(dataset)
    many = tiers.choose_tier(dataset, usable, n_splits=3, min_windows={2: 50, 3: 100})
    assert many["eligible"] == [1, 2, 3] and many["active"] in (1, 2, 3)
    t = {r["tier"]: r for r in many["table"]}
    assert all(t[k]["brier"] is not None for k in (1, 2, 3))
    forced = tiers.choose_tier(dataset, usable, n_splits=3, force=3, min_windows={2: 50, 3: 100})
    assert forced["active"] == 3 and forced["why"] == "niveau imposé manuellement"
    assert json.loads(state.read_text())["active"] == 1


def test_challenger_must_beat_champion_with_margin():
    champ = {"mae_range_bp": 20.0, "brier": 0.2500, "brier_naive": 0.2500}
    assert tiers._beats({"mae_range_bp": 19.5, "brier": 0.2503, "brier_naive": 0.25}, champ)[0]
    assert not tiers._beats({"mae_range_bp": 19.9, "brier": 0.2500, "brier_naive": 0.25}, champ)[0]
    # un gain de Brier ne compte pas tant que le modèle ne bat pas la prévision naïve
    assert not tiers._beats({"mae_range_bp": 20.0, "brier": 0.2505, "brier_naive": 0.25}, {**champ, "brier": 0.2520})[0]
    assert tiers._beats({"mae_range_bp": 20.0, "brier": 0.2490, "brier_naive": 0.2500}, {**champ, "brier": 0.2505})[0]


def test_options_features_join_once_history_is_long_enough():
    b = make_synthetic(days=520, seed=5)          # options : 90 jours seulement -> 180 créneaux
    ds = build_dataset(b)
    usable, _ = tiers.usable_features(ds, feature_columns(ds))
    assert not any(c.startswith("x_") for c in usable)
    b.extras = pd.concat([b.extras] * 1).reindex(pd.DatetimeIndex(b.es.index.normalize().tz_localize(None).unique())).ffill().bfill()
    ds2 = build_dataset(b)
    usable2, _ = tiers.usable_features(ds2, feature_columns(ds2))
    assert any(c.startswith("x_") for c in usable2)
