"""Journal des prévisions : écriture, relecture CSV, rapprochement avec le réel."""
import numpy as np
import pandas as pd

from esf.publish import LOG_COLUMNS, history_summary, load_log, resolve_log, upsert_forecasts
from esf.synthetic import make_synthetic

TZ = "Europe/Paris"


def _forecast_row(t0: pd.Timestamp, p_up: float = 0.55) -> dict:
    return {"generated_at": (t0 - pd.Timedelta(hours=1)).isoformat(), "window": "EU", "t0": t0.isoformat(),
            "t_end": (t0 + pd.Timedelta(hours=2)).isoformat(), "price_ref": 7600.0, "p_up": p_up,
            "q10": -0.002, "q50": 0.0, "q90": 0.002, "range": 0.003, "source": "synthetic",
            "model_version": "test"}


def _past_t0(es) -> pd.Timestamp:
    day = es.index[-1].normalize() - pd.Timedelta(days=3)
    while day.dayofweek >= 5:
        day -= pd.Timedelta(days=1)
    return day + pd.Timedelta(hours=8)


def test_resolve_after_csv_roundtrip(tmp_path):
    """Régression : le 2e lancement relisait resolved_at en float64 et plantait."""
    es = make_synthetic(days=60, seed=4).es
    t0 = _past_t0(es)
    path = tmp_path / "log.csv"
    upsert_forecasts(load_log(path), [_forecast_row(t0)]).to_csv(path, index=False)   # 1er lancement
    log = load_log(path)                                                               # 2e lancement
    done = resolve_log(log, es, pd.Timestamp.now(tz=TZ))
    row = done.iloc[0]
    assert pd.notna(row["realized_ret"]) and isinstance(row["resolved_at"], str)
    assert row["in_band"] in (0, 1) and row["realized_up"] in (0, 1)


def test_resolve_is_idempotent_and_keeps_pending(tmp_path):
    es = make_synthetic(days=60, seed=4).es
    past = _past_t0(es)
    future = es.index[-1].normalize() + pd.Timedelta(days=2, hours=8)
    log = upsert_forecasts(load_log(tmp_path / "none.csv"), [_forecast_row(past), _forecast_row(future)])
    once = resolve_log(log, es, pd.Timestamp.now(tz=TZ))
    twice = resolve_log(once, es, pd.Timestamp.now(tz=TZ))
    pd.testing.assert_frame_equal(once, twice)
    assert once["realized_ret"].notna().sum() == 1            # le créneau futur reste en attente
    assert history_summary(once)["n_pending"] == 1


def test_regeneration_replaces_pending_but_not_resolved():
    es = make_synthetic(days=60, seed=4).es
    t0 = _past_t0(es)
    log = upsert_forecasts(pd.DataFrame(columns=LOG_COLUMNS), [_forecast_row(t0, 0.55)])
    log = upsert_forecasts(log, [_forecast_row(t0, 0.60)])    # nouvelle prévision, même créneau
    assert len(log) == 1 and log.iloc[0]["p_up"] == 0.60
    log = resolve_log(log, es, pd.Timestamp.now(tz=TZ))
    log = upsert_forecasts(log, [_forecast_row(t0, 0.40)])    # déjà jugé : on ne réécrit pas l'histoire
    assert len(log) == 2 and (log["realized_ret"].notna().sum() == 1)


def test_summary_numbers():
    es = make_synthetic(days=60, seed=4).es
    log = upsert_forecasts(pd.DataFrame(columns=LOG_COLUMNS), [_forecast_row(_past_t0(es))])
    s = history_summary(resolve_log(log, es, pd.Timestamp.now(tz=TZ)))
    assert s["n_resolved"] == 1 and 0.0 <= s["hit_rate"] <= 1.0 and np.isfinite(s["brier"])
