"""Chemin « live » de bout en bout avec un faux Yahoo Finance (le réseau n'est pas requis).

Reproduit le format réel de yfinance : barres 1h horodatées à New York, séries quotidiennes
sans fuseau, colonnes en minuscules après `_dl`."""
import json

import numpy as np
import pandas as pd
import pytest

import esf.data as data
import esf.events as events
import esf.net as net
from esf.pipeline import run
from esf.synthetic import make_synthetic

NY = "America/New_York"


@pytest.fixture()
def fake_yahoo(monkeypatch):
    b = make_synthetic(days=300, seed=11, end="2026-11-06")
    es_ny = b.es.copy()
    es_ny.index = es_ny.index.tz_convert(NY)
    days = pd.bdate_range(b.es.index[0].tz_localize(None).normalize() - pd.Timedelta(days=30),
                          b.es.index[-1].tz_localize(None).normalize())
    rng = np.random.default_rng(0)
    daily = {
        "^VIX": pd.DataFrame({"close": 16 + np.cumsum(rng.normal(0, .3, len(days)))}, index=days),
        "DX-Y.NYB": pd.DataFrame({"close": 100 + np.cumsum(rng.normal(0, .1, len(days)))}, index=days),
        "^TNX": pd.DataFrame({"close": 4.2 + np.cumsum(rng.normal(0, .02, len(days)))}, index=days),
    }
    calls = []
    vix = daily["^VIX"]["close"]
    daily["^VIX1D"] = pd.DataFrame({"close": vix * 0.9}, index=days)
    daily["^VIX9D"] = pd.DataFrame({"close": vix * 0.95}, index=days)
    daily["^VIX3M"] = pd.DataFrame({"close": vix * 1.08}, index=days)
    daily["^VIX6M"] = pd.DataFrame({"close": vix * 1.14}, index=days)
    daily["^VVIX"] = pd.DataFrame({"close": 90 + 0 * vix}, index=days)
    daily["^SKEW"] = pd.DataFrame({"close": 135 + 0 * vix}, index=days)
    b5 = b.bars5.copy()
    b5.index = b5.index.tz_convert(NY)

    def fake_dl(ticker, interval, period, retries=3, pause=4.0):
        calls.append((ticker, interval))
        if ticker == "ES=F":
            return b5 if interval == "5m" else es_ny
        if ticker == "NQ=F":
            return es_ny[["close"]]
        if ticker in daily:
            return daily[ticker]
        raise data.DataError(f"inconnu : {ticker}")

    def no_network(*a, **k):     # aucune source hors Yahoo ne doit être jointe pendant les tests
        raise net.NetError("réseau coupé pour les tests")

    monkeypatch.setattr(data, "_dl", fake_dl)
    monkeypatch.setattr(net, "fetch", no_network)
    monkeypatch.setattr(events, "fetch_yahoo_calendar", no_network)
    from esf import optionsdata
    monkeypatch.setattr(optionsdata, "yahoo_payload", no_network)   # le repli Yahoo ne doit pas toucher au réseau
    return calls, b


def test_load_live_builds_a_consistent_bundle(fake_yahoo, tmp_path):
    calls, b = fake_yahoo
    bundle = data.load_live(cache_path=tmp_path / "es.csv.gz", cache5_path=tmp_path / "es5.csv.gz",
                            snapshot_path=tmp_path / "opt.csv")
    assert bundle.source == "live"
    assert str(bundle.es.index.tz) == "Europe/Paris" and bundle.es.index.is_monotonic_increasing
    assert {"vix", "vix_chg", "dxy_chg", "tnx_chg"} <= set(bundle.ctx.columns)
    assert {t for t, _ in calls} >= {"ES=F", "NQ=F", "^VIX", "DX-Y.NYB", "^TNX", "^VIX3M", "^VVIX"}
    assert {"ts_3m", "vvix", "skew_idx", "vix1d"} <= set(bundle.ctx.columns)
    assert bundle.bars5 is not None and bundle.last_quote is not None
    h = {i["id"]: i["status"] for i in bundle.health}
    assert h["es"] == "ok" and h["term"] == "ok" and h["options"] == "missing"   # options : réseau coupé
    assert h["calendar"] == "degraded"                                          # repli sur les règles
    assert (tmp_path / "es.csv.gz").exists()                       # le cache est écrit
    assert data.validate_es(bundle.es) == []


def test_cache_extends_history_beyond_the_download_window(fake_yahoo, monkeypatch, tmp_path):
    _, b = fake_yahoo
    cache = tmp_path / "es.csv.gz"
    data.load_live(cache_path=cache, cache5_path=tmp_path / "e5.csv.gz", snapshot_path=tmp_path / "o.csv")
    n_first = len(data._read_cache(cache))
    # Plus tard, Yahoo ne renvoie plus que les 600 dernières barres : le cache garde le reste.
    recent = b.es.iloc[-600:].copy()
    recent.index = recent.index.tz_convert(NY)
    orig = data._dl
    monkeypatch.setattr(data, "_dl", lambda t, *a, **k: recent if t == "ES=F" else orig(t, *a, **k))
    bundle = data.load_live(cache_path=cache, cache5_path=tmp_path / "e5.csv.gz", snapshot_path=tmp_path / "o.csv")
    assert len(bundle.es) >= n_first


def test_full_live_run_publishes_all_files(fake_yahoo, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)                                    # cache et journal relatifs
    now = pd.Timestamp("2026-11-09 07:05", tz="Europe/Paris")      # lundi, avant 8h
    out = run(source="live", out_dir=str(tmp_path / "site"), log_path=str(tmp_path / "log.csv"),
              now=now, n_splits=3, verbose=False)
    latest = json.loads((tmp_path / "site" / "latest.json").read_text(encoding="utf-8"))
    assert latest["is_demo"] is False and latest["source"] == "live"
    assert [w["id"] for w in latest["windows"]] == ["EU", "US"]
    for w in latest["windows"]:
        assert 0.0 <= w["p_up"] <= 1.0 and w["low80"] < w["median_target"] < w["high80"]
        assert w["expected_range_pts"] > 0
    assert (tmp_path / "site" / "bundle.js").read_text(encoding="utf-8").startswith("window.ESF = ")
    assert (tmp_path / "log.csv").exists() and out is not None
    # 2e lancement sur le même journal : ne doit ni planter ni dupliquer les créneaux en attente
    run(source="live", out_dir=str(tmp_path / "site"), log_path=str(tmp_path / "log.csv"),
        now=now + pd.Timedelta(minutes=30), n_splits=3, verbose=False)
    log = pd.read_csv(tmp_path / "log.csv")
    assert not log.duplicated(["window", "t0", "source"]).any()
