"""Tests de la couche Direction : aucun accès réseau, données synthétiques ou fabriquées ici."""
import json

import numpy as np
import pandas as pd
import pytest

from esf.config import TZ
from esf.direction import config as C
from esf.direction import importer, log as dlog, state as dstate, trades as dtrades
from esf.direction.models import Model4
from esf.direction.target import add_targets, direction_target, success
from esf.direction.volprofile import previous_session, session_bounds, volume_profile
from esf.direction.vote import NO_SIGNAL, vote


# ------------------------------------------------------------------ cible
def test_target_up_down_and_tie():
    assert direction_target(100.0, 100.25) == 1
    assert direction_target(100.0, 99.75) == 0
    assert direction_target(6000.25, 6000.25) is None          # égalité : exclue
    assert direction_target(100.0, float("nan")) is None


def test_ties_excluded_from_dataset():
    ds = pd.DataFrame({"entry": [100.0, 100.0, 100.0], "y_ret": [0.001, 0.0, -0.002]},
                      index=pd.date_range("2026-01-05 08:00", periods=3, freq="D", tz=TZ))
    tg = add_targets(ds)
    assert tg["d_target"].tolist()[0] == 1 and np.isnan(tg["d_target"].iloc[1]) and tg["d_target"].iloc[2] == 0


def test_success_labels():
    assert success(1, 1) == "succès" and success(0, 1) == "échec"
    assert success(1, None) == "exclu" and success(None, 1) == "sans signal"


# ------------------------------------------------------------------ profil de volume
def _bars(rows, start="2026-03-03 14:30"):
    idx = pd.date_range(start, periods=len(rows), freq="5min", tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=idx)


def test_poc_and_vpoc():
    # tp = (h+l+c)/3 : 100.0, 100.0, 101.0, 102.0 ; le seau 100.0-100.25 cumule 10+20, la barre 101 pèse 25 seule
    b = _bars([(100, 100, 100, 100, 10), (100, 100, 100, 100, 20), (101, 101, 101, 101, 25), (102, 102, 102, 102, 5)])
    vp = volume_profile(b, bucket=0.25)
    assert vp["poc"] == pytest.approx(100.125)        # centre du seau le plus volumineux (30)
    assert vp["vpoc"] == pytest.approx(101.0)         # barre unique la plus volumineuse (25)
    assert volume_profile(_bars([(1, 1, 1, 1, 0)])) is None


def test_previous_session_coverage():
    o, c = session_bounds(pd.Timestamp("2026-03-03"))
    idx = pd.date_range(o, c, freq="5min", inclusive="left").tz_convert(TZ)
    full = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 10.0}, index=idx)
    t0 = pd.Timestamp("2026-03-04 08:00", tz=TZ)
    ok = previous_session(full, t0)
    assert ok["ok"] and ok["coverage"] == 1.0
    half = full.iloc[: len(full) // 2]
    bad = previous_session(half, t0)
    assert not bad["ok"] and "couverte" in bad["reason"]            # « données insuffisantes »
    assert not previous_session(None, t0)["ok"]


# ------------------------------------------------------------------ vote
def test_vote_majority_and_no_signal():
    p = {"m1": 0.6, "m2": 0.7, "m3": 0.4, "m4": 0.5}
    assert vote(p, {"m1", "m2", "m3"})["verdict"] == "haussier"
    assert vote({"m1": 0.4, "m2": 0.3, "m3": 0.6}, {"m1", "m2", "m3"})["verdict"] == "baissier"
    assert vote(p, set())["verdict"] == NO_SIGNAL                      # aucun modèle retenu


def test_vote_tie_two_two():
    r = vote({"m1": 0.6, "m2": 0.7, "m3": 0.3, "m4": 0.2}, {"m1", "m2", "m3", "m4"})
    assert r["verdict"] == NO_SIGNAL and r["up"] == 2 and r["down"] == 2


def test_vote_ignores_non_voting_model():
    r = vote({"m1": 0.6, "m3": None}, {"m1", "m3"})                    # m3 « données insuffisantes » ne vote pas
    assert r["verdict"] == "haussier" and r["voters"] == ["m1"]


def test_model4_beta_prior():
    X = pd.DataFrame({"window": ["EU"] * 4 + ["US"] * 2})
    m = Model4().fit(X, np.array([1, 1, 1, 0, 0, 0]))
    p = m.predict(pd.DataFrame({"window": ["EU", "US", "XX"]}))
    assert p[0] == pytest.approx(4 / 6) and p[1] == pytest.approx(1 / 4) and p[2] == 0.5


# ------------------------------------------------------------------ journal CSV
def _es():
    idx = pd.date_range("2026-03-04 07:00", periods=6, freq="1h", tz=TZ)
    return pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": [100, 100, 101, 102, 103, 104.0],
                         "volume": 1.0}, index=idx)


def test_log_roundtrip_and_no_rewrite(tmp_path):
    p = tmp_path / "direction_log.csv"
    t0 = pd.Timestamp("2026-03-04 08:00", tz=TZ)
    probs = {"m1": 0.6, "m2": 0.4, "m3": None, "m4": 0.55}
    v = vote(probs, {"m1"})
    row = dlog.make_row("EU", t0, 100.5, "saisi", probs, {"m1"}, v, "1.4.0")
    df = dlog.upsert(dlog.load(p), [row], now=pd.Timestamp("2026-03-04 07:30", tz=TZ))
    dlog.save(df, p)
    df = dlog.load(p)
    assert len(df) == 1 and df["p_m1"].iloc[0] == 0.6 and df["vote"].iloc[0] == "haussier"
    # créneau commencé : une nouvelle prévision ne remplace pas la ligne archivée
    row2 = dict(row, p_m1=0.9)
    df2 = dlog.upsert(df, [row2], now=pd.Timestamp("2026-03-04 08:30", tz=TZ))
    assert df2["p_m1"].iloc[0] == 0.6
    # résolution : sortie 10h = clôture de la barre 09h00 (=101) > 100.5
    done = dlog.resolve(df2, _es(), pd.Timestamp("2026-03-04 10:05", tz=TZ))
    r = done.iloc[0]
    assert r["exit_price"] == 101.0 and r["result"] == "hausse"
    assert r["v_m1"] == "succès" and r["v_m2"] == "échec" and r["v_m3"] == "sans signal" and r["v_vote"] == "succès"
    ev = dlog.live_evidence(done)
    assert len(ev) == 1 and ev["y"].iloc[0] == 1 and ev["move"].iloc[0] == pytest.approx(0.5)
    # barre de sortie absente : rien n'est deviné
    miss = dlog.resolve(df2, _es().iloc[:2], pd.Timestamp("2026-03-04 10:05", tz=TZ))
    assert pd.isna(miss["exit_price"].iloc[0])


def test_log_tie_is_excluded():
    row = dlog.make_row("EU", pd.Timestamp("2026-03-04 08:00", tz=TZ), 101.0, "saisi", {"m1": 0.6}, set(),
                        vote({}, set()), "x")
    done = dlog.resolve(pd.DataFrame([row]).reindex(columns=dlog.COLUMNS), _es(), pd.Timestamp("2026-03-04 11:00", tz=TZ))
    assert done["result"].iloc[0].startswith("égalité") and done["v_m1"].iloc[0] == "exclu"
    assert len(dlog.live_evidence(done)) == 0


# ------------------------------------------------------------------ trades
def test_trade_result_and_rules():
    r = dtrades.result("buy", 6000.0, 6003.0, 1)
    assert r["net_pts"] == pytest.approx(2.25) and r["net_usd"] == pytest.approx(112.5) and r["success"]
    s = dtrades.result("sell", 6000.0, 6000.5, 1)
    assert s["net_pts"] == pytest.approx(-1.25) and not s["success"]
    df = pd.DataFrame([["2026-03-04", "EU", "buy", "08:05", "6000", "09:00", "5980", "1", "", ""],
                       ["2026-03-04", "US", "buy", "14:05", "6000", "15:00", "5980", "1", "", ""],
                       ["2026-03-04", "US", "buy", "15:05", "6000", "15:30", "5990", "1", "", ""]], columns=dtrades.COLUMNS)
    out = dtrades.evaluate(df)
    txt = " ".join(out["warnings"])
    assert "maximum 1 par créneau" in txt and "maximum 2 par jour" in txt and "limite" in txt


# ------------------------------------------------------------------ réentraînement
def test_retrain_trigger(tmp_path):
    assert not dstate.should_retrain({}, C.RETRAIN_MIN_HISTORY - 1)[0]
    assert dstate.should_retrain({}, C.RETRAIN_MIN_HISTORY + 1)[0]
    st = {"n_train": 400}
    assert not dstate.should_retrain(st, 400 + C.RETRAIN_EVERY - 1)[0]
    assert dstate.should_retrain(st, 400 + C.RETRAIN_EVERY)[0]


def test_train_keeps_previous_and_rollback(tmp_path):
    rng = np.random.default_rng(0)
    n = 120
    X = pd.DataFrame({"window": ["EU", "US"] * (n // 2)}, index=pd.date_range("2026-01-01", periods=n, freq="D", tz=TZ))
    X["t_end"] = X.index + pd.Timedelta(hours=2)
    from esf.direction.features import M1_COLS, M2_COLS, M3_COLS
    for c in set(M1_COLS + M2_COLS + M3_COLS):
        X[c] = rng.normal(size=n)
    X["m3_ok"] = False
    y = rng.integers(0, 2, n)
    sp, md = tmp_path / "model_state.json", tmp_path / "models"
    now = pd.Timestamp("2026-06-01", tz=TZ)
    dstate.train_and_save(X, y, md, sp, now, 300, "test 1")
    assert (md / "current").exists() and not (md / "previous").exists()
    dstate.train_and_save(X, y, md, sp, now, 360, "test 2")
    assert (md / "previous").exists()                                    # version précédente conservée
    st = json.loads(sp.read_text())["direction"]
    assert st["n_train"] == 360 and st["version"] == 2 and len(st["history"]) == 2
    assert dstate.load_models(md) is not None
    assert "restaurée" in dstate.rollback(md, sp)
    assert "aucune version" in dstate.rollback(md, sp)


# ------------------------------------------------------------------ import CSV
def test_import_csv_quality(tmp_path):
    idx = pd.date_range("2026-03-02 14:30", periods=40, freq="1min", tz="UTC")
    close = 6000 + np.arange(40) * 0.25
    close[30:] += 150                                                    # saut ~2,5 % : roulement suspect
    df = pd.DataFrame({"timestamp": idx.strftime("%Y-%m-%d %H:%M:%S"), "open": close, "high": close + 0.5,
                       "low": close - 0.5, "close": close, "volume": 5})
    df = pd.concat([df, df.iloc[[3]]])                                   # un doublon
    f = tmp_path / "es.csv"
    df.to_csv(f, index=False)
    rep = importer.import_csv(f, tmp_path / "imp.csv.gz", tmp_path / "rep.json")
    assert rep["duplicates_dropped"] == 1 and rep["bars"] == 8
    assert rep["price_jumps"] and any("roulement" in w for w in rep["warnings"])
    back = importer.load_imported(tmp_path / "imp.csv.gz")
    assert len(back) == 8 and back["volume"].iloc[0] == 25               # 5 barres 1 min agrégées
    assert (tmp_path / "rep.json").exists()
    with pytest.raises(ValueError):
        pd.DataFrame({"a": [1]}).to_csv(tmp_path / "bad.csv", index=False)
        importer.import_csv(tmp_path / "bad.csv", tmp_path / "x.csv.gz", tmp_path / "x.json")


# ------------------------------------------------------------------ pipeline (démo, sans réseau)
def test_pipeline_publishes_direction(tmp_path):
    from esf.pipeline import run
    out = run(source="synthetic", out_dir=str(tmp_path / "site"), log_path=str(tmp_path / "forecast_log_demo.csv"),
              days=420, verbose=False)
    d = json.loads((tmp_path / "site" / "direction.json").read_text())
    assert "error" not in d and d["schema_version"] == 2
    assert set(d["stats"]) == {"m1", "m2", "m3", "m4"}
    assert d["status"]["note_m4"] and "m4" not in d["status"]["retained"]
    for w in d["today"]:
        assert set(w["models"]) == {"m1", "m2", "m3", "m4"}               # les quatre probabilités sont toujours listées
        if not d["status"]["retained"]:
            assert w["vote"]["verdict"] == NO_SIGNAL                      # aucun modèle retenu -> pas de signal
    assert (tmp_path / "direction_forecast_log_demo.csv").exists() or (tmp_path / "direction_log_demo.csv").exists()
    assert "direction" in (tmp_path / "site" / "bundle.js").read_text()
    assert out["paths"]["direction"].endswith("direction.json")
