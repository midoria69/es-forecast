"""Gestion du risque : plafonds, 2 pour 1, simulation barre par barre."""
import numpy as np
import pandas as pd

from esf.risk import RiskConfig, breakeven_win_rate, build_plan, simulate, stop_points


def test_stop_is_capped_so_that_stop_plus_costs_fit_the_trade_budget():
    c = RiskConfig()
    assert c.max_loss_trade_usd == 500 and np.isclose(c.max_stop_pts, 9.25)
    assert stop_points(500.0, c) <= c.max_stop_pts and stop_points(1.0, c) == c.min_stop_pts
    worst = (c.max_stop_pts + c.cost_pts) * c.point_value
    assert worst <= c.max_loss_trade_usd + 1e-9
    assert 2 * worst <= c.max_daily_loss_usd + 1e-9                  # 2 contrats par jour : plafond de 1 000 $


def test_breakeven_is_above_one_third_for_two_to_one():
    c = RiskConfig()
    assert breakeven_win_rate(8.0, c) > 1 / 3
    assert np.isclose(breakeven_win_rate(8.0, RiskConfig(cost_pts=0.0)), 1 / 3)


def test_plan_requires_reliable_direction_and_edge():
    c = RiskConfig()
    args = dict(price=7500.0, expected_range_pts=40.0, q10_pts=-30.0, q90_pts=30.0, cfg=c)
    assert build_plan(p_up=0.60, reliable=False, **args)["action"] == "NO_TRADE"
    assert build_plan(p_up=0.51, reliable=True, **args)["action"] == "NO_TRADE"
    p = build_plan(p_up=0.60, reliable=True, **args)
    assert p["action"] == "TRADE" and p["side"] == "long" and p["tp_pts"] == 2 * p["stop_pts"]
    assert p["template"]["long"]["stop"] == 7500 - p["stop_pts"]
    q = build_plan(p_up=0.40, reliable=True, **args)
    assert q["side"] == "short" and q["template"]["short"]["tp"] == 7500 - q["tp_pts"]
    assert p["risk_usd"] <= c.max_loss_trade_usd


def _toy(n_days=6, up=True):
    rows, bars, preds = [], [], []
    idx = []
    for d in range(n_days):
        day = pd.Timestamp("2026-11-02", tz="Europe/Paris") + pd.Timedelta(days=d)
        for h0 in (8, 14):
            t0 = day + pd.Timedelta(hours=h0)
            idx.append(t0)
            rows.append({"entry": 7500.0, "t_end": t0 + pd.Timedelta(hours=2), "window": "EU" if h0 == 8 else "US"})
            px = 7500.0
            for k in range(2):
                bars.append((t0 + pd.Timedelta(hours=k), px, px + (30 if up else 1), px - (1 if up else 30), px))
            preds.append({"p_up": 0.7, "range": 40.0 / 7500, "q10": -.004, "q50": 0, "q90": .004})
    ds = pd.DataFrame(rows, index=pd.DatetimeIndex(idx))
    es = pd.DataFrame(bars, columns=["t", "open", "high", "low", "close"]).set_index("t")
    es["volume"] = 1000.0
    return ds, pd.DataFrame(preds, index=ds.index), es


def test_simulation_enforces_two_trades_per_day_and_target_hit():
    ds, pred, es = _toy(up=True)
    out = simulate(ds, pred, es, RiskConfig())
    assert out["n_trades"] == 12 and out["exits"]["cible"] == 1.0       # 2 créneaux/jour, tous gagnants
    assert out["win_rate"] == 1.0 and out["total_usd"] > 0
    ds2, pred2, es2 = _toy(up=False)
    lose = simulate(ds2, pred2, es2, RiskConfig())
    assert lose["exits"]["stop"] == 1.0 and lose["worst_day_usd"] >= -1000.0   # plafond journalier respecté


def test_daily_loss_never_exceeds_cap_even_with_costs():
    ds, pred, es = _toy(n_days=4, up=False)
    for cap in (400.0, 1000.0):
        out = simulate(ds, pred, es, RiskConfig(max_daily_loss_usd=cap))
        assert out["worst_day_usd"] >= -cap - 1e-9 and out["days_cap_hit"] >= 0
