import copy

import numpy as np
import pandas as pd

from esf.config import TARGET_COLS, TZ, WINDOWS
from esf.features import at_hour, build_dataset, feature_columns, window_features, window_targets


def test_at_hour_survives_dst_change():
    # Passage à l'heure d'hiver : le 25/10/2026 dure 25 heures.
    t = at_hour(pd.Timestamp("2026-10-25"), 8)
    assert (t.hour, t.day) == (8, 25)
    t = at_hour(pd.Timestamp("2026-03-29", tz=TZ), 14)
    assert (t.hour, t.day) == (14, 29)


def test_features_do_not_use_future_data(bundle):
    """Anti-fuite : abîmer tout ce qui est >= t0 ne doit pas changer les variables."""
    win = WINDOWS["US"]
    t0 = at_hour(bundle.es.index[len(bundle.es) // 2], win.h0)
    ref, ref_levels = window_features(bundle, t0, win)

    b2 = copy.deepcopy(bundle)
    fut = b2.es.index >= t0
    b2.es.loc[fut, ["open", "high", "low", "close"]] *= 7.0
    b2.es.loc[fut, "volume"] *= 50
    b2.nq = b2.nq.copy()
    b2.nq[b2.nq.index >= t0] *= 3.0
    day = t0.tz_localize(None).normalize()
    b2.ctx = b2.ctx.copy()
    b2.ctx.loc[b2.ctx.index > day, :] = 999.0
    got, got_levels = window_features(b2, t0, win)
    assert got == ref
    assert got_levels == ref_levels


def test_extras_are_not_used_before_available(bundle):
    b = copy.deepcopy(bundle)
    days = pd.date_range("2025-01-01", periods=800, freq="D")
    b.extras = pd.DataFrame({"x_gex": np.arange(800, dtype=float)}, index=days).shift(1)
    win = WINDOWS["EU"]
    t0 = at_hour(b.es.index[len(b.es) // 2], win.h0)
    feats, _ = window_features(b, t0, win)
    day = t0.tz_localize(None).normalize()
    assert feats["x_gex"] == b.extras.loc[:day].iloc[-1]["x_gex"]


def test_targets_match_manual_computation(bundle):
    win = WINDOWS["EU"]
    es = bundle.es
    t0 = at_hour(es.index[len(es) // 3], win.h0)
    tg = window_targets(es, t0, win)
    w = es[(es.index >= t0) & (es.index < at_hour(t0, win.h1))]
    entry = es[es.index < t0]["close"].iloc[-1]
    assert tg["entry"] == entry
    assert np.isclose(tg["y_ret"], w["close"].iloc[-1] / entry - 1)
    assert np.isclose(tg["y_range"], (w["high"].max() - w["low"].min()) / entry)
    assert tg["y_up"] == int(w["close"].iloc[-1] > entry)


def test_incomplete_window_has_no_target(bundle):
    es = bundle.es.iloc[:-3]  # coupe la fin
    t0 = at_hour(es.index[-1], 22)  # créneau 22h non défini : utiliser EU/US sur dernier jour
    win = WINDOWS["US"]
    last_day_t0 = at_hour(es.index[-1], win.h0)
    # le dernier jour est tronqué avant 21h : le créneau 14h-16h reste complet, un créneau
    # démarrant après la dernière barre ne l'est pas
    assert window_targets(es, at_hour(es.index[-1] + pd.Timedelta(days=3), win.h0), win) is None


def test_dataset_is_clean(dataset, features):
    assert set(dataset["window"]) == {"EU", "US"}
    # seules les variables à historique progressif (options, 5 min) peuvent être vides
    dense = [c for c in features if not c.startswith(("x_", "m5_"))]
    assert not dataset[dense].isna().any().any()
    assert not set(features) & set(TARGET_COLS)
    assert "entry" not in features and "t_end" not in features and "window" not in features
    assert dataset.index.is_monotonic_increasing
    assert (dataset["y_range"] > 0).all()
    assert (dataset["t_end"] > dataset.index).all()


def test_dataset_rows_equal_recomputed_features(bundle, dataset):
    row = dataset.iloc[len(dataset) // 2]
    win = WINDOWS[row["window"]]
    feats, _ = window_features(bundle, row.name, win)
    for k, v in feats.items():
        assert np.isclose(row[k], v, equal_nan=True), k
