"""Points 1 à 4 : champion/challenger, moteurs d'amplitude, excursions, planificateur stop/objectif."""
import json

import numpy as np
import pandas as pd
import pytest

from esf import champion as ch
from esf import evaluate as ev
from esf import excursion as ex
from esf import optionsdata as od
from esf import passage as ps
from esf import rangeengines as reng
from esf import risk as rk
from esf import tiers as tr
from esf.features import build_dataset, feature_columns
from esf.synthetic import make_synthetic, synthetic_cboe_payload

NOW = pd.Timestamp("2026-11-09 08:00", tz="Europe/Paris")


@pytest.fixture(scope="module")
def world():
    b = make_synthetic(days=520, seed=3, end="2026-11-27")
    ds = build_dataset(b)
    usable, _ = tr.usable_features(ds, feature_columns(ds))
    pred = ev.walk_forward(ds, tr.feature_set(1, usable), tier=1)
    return ds, usable, pred


# ---------------------------------------------------------------- champion / challenger
def test_pick_requires_margin_and_majority_of_blocks():
    f = lambda *v: np.array(v, dtype=float)  # noqa: E731
    # nette amélioration sur tous les blocs : bascule
    a, _ = ch.pick({"ml": 20.0, "har": 18.0}, {"ml": f(20, 20, 20, 20, 20), "har": f(18, 18, 18, 18, 18)}, "ml", "ml")
    assert a == "har"
    # gain moyen mais gagné sur 2 blocs sur 5 seulement : on garde le champion
    a, why = ch.pick({"ml": 20.0, "har": 18.0}, {"ml": f(20, 20, 20, 20, 20), "har": f(10, 10, 25, 25, 25)}, "ml", "ml")
    assert a == "ml" and "blocs gagnés" in why
    # gain sous la marge de 1 % : on garde
    a, _ = ch.pick({"ml": 20.0, "har": 19.9}, {"ml": f(20, 20, 20), "har": f(19.9, 19.9, 19.9)}, "ml", "ml")
    assert a == "ml"
    # champion absent des candidats : valeur par défaut
    a, _ = ch.pick({"ml": 20.0, "har": 19.0}, {"ml": f(20, 20, 20), "har": f(19, 19, 19)}, "zzz", "ml", margin=0.5)
    assert a == "ml"


def test_record_only_writes_on_change(tmp_path):
    p = tmp_path / "s.json"
    h1 = ch.record(p, "range_engine", "ml", "départ", {"ml": 20}, NOW)
    h2 = ch.record(p, "range_engine", "ml", "toujours", {"ml": 20}, NOW)
    h3 = ch.record(p, "range_engine", "har", "mieux", {"ml": 20, "har": 18}, NOW)
    assert len(h1) == len(h2) == 1 and len(h3) == 2
    st = json.loads(p.read_text())
    assert st["range_engine"]["active"] == "har" and st["range_engine"]["history"][-1]["scores"]["har"] == 18
    ch.record(p, "excursion", "base", "x", {}, NOW)               # une autre famille ne touche pas la première
    assert json.loads(p.read_text())["range_engine"]["active"] == "har"


# ---------------------------------------------------------------- moteurs d'amplitude
def test_vix1d_features_exist_and_are_consistent(world):
    ds, usable, _ = world
    assert {"vix1d", "vix1d_move", "vix1d_vs_vix", "rv_vs_vix1d"} <= set(ds.columns)
    assert np.allclose(ds["vix1d_move"], ds["vix1d"] / 100 * np.sqrt(2 / (252 * 24)))


def test_scaled_engine_falls_back_to_vix_when_vix1d_missing(world):
    ds, _, _ = world
    X = ds.iloc[:200].copy()
    X.iloc[:50, X.columns.get_loc("vix1d_move")] = np.nan
    m = reng.ScaledEngine("vix1d_move").fit(X, X["y_range"])
    p = m.predict(X)
    assert np.isfinite(p).all() and (p > 0).all()
    assert np.allclose(p[:50], reng.RF * X["vix_move"].to_numpy()[:50] * m.c)


def test_har_engine_learns_range_better_than_constant(world):
    ds, _, _ = world
    tr_, te = ds.iloc[:700], ds.iloc[700:]
    p = reng.HarEngine().fit(tr_, tr_["y_range"]).predict(te)
    mae = np.abs(te["y_range"] - p).mean()
    assert mae < np.abs(te["y_range"] - tr_["y_range"].median()).mean()


def test_engine_selection_is_stable_and_never_regresses(world, tmp_path):
    ds, _, pred = world
    sp = tmp_path / "state.json"
    s1 = reng.select(ds, pred, state_path=sp, now=NOW)
    s2 = reng.select(ds, pred, state_path=sp, now=NOW)       # mêmes données : aucune bascule
    assert s1["active"] == s2["active"] and len(s2["history"]) == 1
    assert s1["pred"]["range"].index.equals(pred.index)
    # l'amplitude retenue n'est jamais moins bonne que celle du modèle principal en service avant
    mae = lambda p: float((ds.loc[pred.index, "y_range"] - p).abs().mean())  # noqa: E731
    assert mae(s1["pred"]["range"]) <= mae(pred["range"]) * 1.0001
    assert {r["engine"] for r in s1["table"]} >= {"ml", "vix", "har", "blend"}


def test_forced_champion_is_kept_without_clear_improvement(world, tmp_path):
    ds, _, pred = world
    sp = tmp_path / "state.json"
    ch.record(sp, "range_engine", "ml", "imposé pour le test", {}, NOW)
    s = reng.select(ds, pred, state_path=sp, now=NOW, margin=0.9)    # marge énorme : personne ne peut le détrôner
    assert s["active"] == "ml"


def test_live_guard_statuses_and_fallback(world):
    ds, _, pred = world
    few = pd.DataFrame({"range": [0.01] * 5, "realized_range": [0.011] * 5})
    assert reng.live_guard(few, 17.0)["status"] == "insufficient"
    good = pd.DataFrame({"range": [0.010] * 40, "realized_range": [0.0115] * 40})
    assert reng.live_guard(good, 17.0)["status"] == "ok"
    bad = pd.DataFrame({"range": [0.010] * 40, "realized_range": [0.020] * 40})
    g = reng.live_guard(bad, 17.0)
    assert g["status"] == "degraded"
    sel = reng.select(ds, pred, state_path=None, now=NOW, force="har")
    sel = reng.apply_guard(sel, g, None, NOW)
    assert sel["active"] == "vix" and "repli" in sel["why"]


# ---------------------------------------------------------------- excursions haut / bas
def test_pinball_is_zero_for_perfect_quantile_and_positive_otherwise():
    y = np.array([1.0, 2.0, 3.0])
    assert ex.pinball(y, y, 0.8) == 0
    assert ex.pinball(y, y - 1, 0.8) > 0


def test_excursion_selection_is_calibrated_and_ordered(world):
    ds, usable, _ = world
    feats = tr.feature_set(1, usable)
    sel = ex.select(ds, feats)
    for k, a in (("up_50", .5), ("up_80", .8), ("dn_50", .5), ("dn_80", .8)):
        assert abs(sel["coverage"][k] - a) < 0.10, (k, sel["coverage"][k])
    row = pd.DataFrame([ds.iloc[-1]])
    out = ex.predict_row(sel, row, 7500.0)
    assert out["up80"] >= out["up50"] >= 0 and out["dn80"] >= out["dn50"] >= 0
    assert sel["active"] in {"base", "core", "full"}


def test_baseline_excursion_matches_training_quantiles(world):
    ds, _, _ = world
    m = ex.BaselineExcursion().fit(ds, ds)
    z = np.maximum(ds["y_maxup"], 0) / ds["vix_move"]
    assert np.isclose(m.q[("up", 0.8)], np.quantile(z, 0.8))


# ---------------------------------------------------------------- passage : probabilité de toucher
def test_touch_prob_closed_form():
    assert np.isclose(ps.touch_prob(0.0, 1.0), 1.0)
    assert np.isclose(ps.touch_prob(1.0, 1.0), 2 * (1 - 0.8413447), atol=1e-6)
    assert ps.touch_prob(2.0, 1.0) < ps.touch_prob(1.0, 1.0)


def test_zero_drift_two_to_one_wins_a_third_of_the_time_and_loses_the_costs():
    r = ps.simulate_levels(30.0, 0.0, [6.0], 2.0, 0.75, n_paths=30000)[0]
    assert abs(r["p_tp"] - 1 / 3) < 0.025
    assert abs(r["p_tp"] + r["p_sl"] + r["p_time"] - 1) < 1e-9
    assert -1.0 < r["ev_pts"] < -0.45                      # ~ -coût : pas d'avantage sans dérive


def test_positive_drift_raises_hit_probability_and_expectation():
    a = ps.simulate_levels(30.0, 0.0, [6.0], 2.0, 0.75)[0]
    b = ps.simulate_levels(30.0, 6.0, [6.0], 2.0, 0.75)[0]
    assert b["p_tp"] > a["p_tp"] and b["ev_pts"] > a["ev_pts"]


def test_simulation_is_reproducible():
    a = ps.simulate_levels(25.0, 1.0, [5.0, 7.0], 2.0, 0.75)
    b = ps.simulate_levels(25.0, 1.0, [5.0, 7.0], 2.0, 0.75)
    assert a == b


def test_sigma_scale_calibration_on_oos_predictions(world):
    ds, _, pred = world
    c = ps.fit_sigma_scale(ds, pred)
    assert c["applied"] and 0.6 <= c["sigma_scale"] <= 1.6
    assert [r["k"] for r in c["reliability"]] == list(ps.LEVELS_K)
    for r in c["reliability"]:
        assert abs(r["predicted"] - r["observed"]) < 0.08           # probabilités de toucher cohérentes avec le réel
    tiny = ps.fit_sigma_scale(ds, pred.iloc[:50])
    assert tiny["sigma_scale"] == 1.0 and not tiny["applied"]


def test_plan_levels_optimises_only_with_a_validated_drift():
    cfg = rk.RiskConfig()
    no = ps.plan_levels(7500.0, 0.52, False, 40.0, 1.0, cfg, 6.0)
    assert not no["optimised"] and no["stop"] == 6.0 and no["ev_pts"] < 0
    yes = ps.plan_levels(7500.0, 0.60, True, 40.0, 1.0, cfg, 6.0)
    assert yes["optimised"] and cfg.min_stop_pts <= yes["stop"] <= cfg.max_stop_pts
    assert yes["ev_pts"] >= no["ev_pts"]
    short = ps.plan_levels(7500.0, 0.40, True, 40.0, 1.0, cfg, 6.0)
    assert short["side"] == "short" and short["ev_pts"] > 0


def test_plan_refuses_negative_expectation_even_with_validated_direction():
    cfg = rk.RiskConfig()
    neg = {"stop": 6.0, "tp": 12.0, "p_tp": 0.30, "p_sl": 0.65, "p_time": 0.05, "ev_pts": -0.4}
    plan = rk.build_plan(7500.0, 0.60, 40.0, -20.0, 20.0, True, cfg, neg)
    assert plan["action"] == "NO_TRADE" and "Espérance nette estimée négative" in plan["reason"]
    pos = dict(neg, ev_pts=0.8, p_tp=0.45)
    assert rk.build_plan(7500.0, 0.60, 40.0, -20.0, 20.0, True, cfg, pos)["action"] == "TRADE"
    assert rk.build_plan(7500.0, 0.60, 40.0, -20.0, 20.0, False, cfg, pos)["action"] == "NO_TRADE"


def test_expectation_filter_never_adds_trades(world):
    ds, _, pred = world
    b = make_synthetic(days=520, seed=3, end="2026-11-27")
    cfg = rk.RiskConfig()
    plain = rk.simulate(ds, pred, b.es, cfg)
    filt = rk.simulate(ds, pred, b.es, cfg, ev_filter=True, sigma_scale=1.0)
    assert filt["n_trades"] <= plain["n_trades"]


# ---------------------------------------------------------------- options : mouvement implicite
def test_implied_move_from_straddle_and_history_migration(tmp_path):
    payload = synthetic_cboe_payload(7500.0, 18.0, NOW, np.random.default_rng(5))
    spot, ch_ = od.parse_chain(payload, NOW)
    im = od.implied_move(spot, ch_, NOW)
    assert im and 0.001 < im["pct"] < 0.08 and im["pts"] > 0 and im["days"] >= 0
    s = od.summarize_chain(spot, ch_, NOW)
    assert s["implied"]["pct"] == im["pct"]
    # un ancien fichier d'historique sans la colonne imp_move reste lisible et se complète
    old = tmp_path / "h.csv"
    pd.DataFrame([{"date": "2026-11-05", "spot": 7400.0, "gex_bn": 1.0, "flip": 7350.0, "call_wall": 7500.0,
                   "put_wall": 7300.0, "atm_iv": 0.15, "skew25": 0.02, "pcr_oi": 1.1}]).to_csv(old, index=False)
    od.append_snapshot(old, s, NOW)
    d = pd.read_csv(old)
    assert len(d) == 2 and "imp_move" in d and d["imp_move"].notna().sum() == 1
    f = od.load_history_features(old)
    assert "x_imp_move" in f


def test_published_files_contain_new_blocks(tmp_path):
    from esf import pipeline
    pipeline.run(source="synthetic", out_dir=str(tmp_path / "d"), log_path=str(tmp_path / "log.csv"),
                 days=400, state_path=None, verbose=False)
    lt = json.loads((tmp_path / "d/latest.json").read_text())
    pf = json.loads((tmp_path / "d/performance.json").read_text())
    for w in lt["windows"]:
        e = w["excursions"]
        assert e["up80"] >= e["up50"] >= 0 and e["dn80"] >= e["dn50"] >= 0
        assert "passage" in w["plan"] and 0 <= w["plan"]["passage"]["p_tp"] <= 1
        assert w["range_engine"] == lt["range_engine"]["active"]
    assert {"engines", "excursion", "passage", "backtest_risk_ev"} <= set(pf)
    assert pf["engines"]["table"] and pf["passage"]["sigma_scale"] > 0


def test_sparse_option_feature_activates_automatically_at_300_rows(world):
    ds, _, _ = world
    few, many = ds.copy(), ds.copy()
    few["x_imp_move"] = np.nan
    few.iloc[-120:, few.columns.get_loc("x_imp_move")] = 0.01
    many["x_imp_move"] = np.nan
    many.iloc[-350:, many.columns.get_loc("x_imp_move")] = 0.01 * (1 + 0.1 * np.sin(np.arange(350)))
    assert "x_imp_move" not in reng.HarEngine().fit(few.iloc[:700], few.iloc[:700]["y_range"]).cols_log
    h = reng.HarEngine().fit(many, many["y_range"])
    assert "x_imp_move" in h.cols_log and np.isfinite(h.predict(many)).all()
