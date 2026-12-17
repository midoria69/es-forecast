"""Sources secondaires : repli Yahoo -> CBOE -> FRED, options, calendrier. Aucun accès réseau."""
import numpy as np
import pandas as pd
import pytest

import esf.data as data
import esf.events as events
import esf.optionsdata as od
import esf.sources as sources
from esf.health import Health
from esf.synthetic import synthetic_cboe_payload

NOW = pd.Timestamp("2026-12-14 09:00", tz="Europe/Paris")


def _csv(n=30, col="CLOSE"):
    d = pd.bdate_range("2026-10-01", periods=n)
    return "DATE,OPEN,HIGH,LOW," + col + "\n" + "\n".join(
        f"{x:%m/%d/%Y},1,2,0,{20 + i * 0.1:.2f}" for i, x in enumerate(d))


def test_daily_close_falls_back_to_cboe_then_fred():
    def dead(*a, **k):
        raise data.DataError("yahoo hors service")
    s, src, errs = sources.daily_close("^VIX", "VIX", "VIXCLS", dead, fetch_text=lambda u: _csv())
    assert src == "CBOE" and len(s) == 30 and errs
    seen = []

    def txt(u):
        seen.append(u)
        if "cboe" in u:
            raise RuntimeError("403")
        return "observation_date,VIXCLS\n2026-10-01,20.5\n2026-10-02,.\n2026-10-05,21.0\n"
    s, src, _ = sources.daily_close("^VIX", "VIX", "VIXCLS", dead, fetch_text=txt)
    assert src == "FRED" and list(s.round(1)) == [20.5, 21.0]       # '.' = valeur manquante FRED
    s, src, _ = sources.daily_close("^VIX", "VIX", None, dead, fetch_text=lambda u: 1 / 0)
    assert s is None and src == "aucune"


def test_term_structure_reports_missing_series():
    h = Health()

    def dl(t, i, p):
        if t in ("^VIX9D", "^VIX3M"):
            return pd.DataFrame({"close": [15.0, 16.0]}, index=pd.to_datetime(["2026-12-10", "2026-12-11"]))
        raise data.DataError("x")
    df = sources.fetch_term_structure(dl, h, fetch_text=lambda u: 1 / 0)
    assert set(df.columns) == {"vix9d", "vix3m"}
    st = {i["id"]: i for i in h.to_list()}
    assert st["term"]["status"] == "degraded" and "vix6m" in st["term"]["detail"]


def test_chain_parser_greeks_and_walls():
    rng = np.random.default_rng(1)
    payload = synthetic_cboe_payload(7500.0, 18.0, NOW, rng)
    spot, ch = od.parse_chain(payload, NOW)
    assert spot == 7500.0 and len(ch) > 1000
    s = od.summarize_chain(spot, ch, NOW)
    assert s["put_wall"] <= spot <= s["call_wall"]
    assert s["flip"] is None or 0.9 * spot < s["flip"] < 1.1 * spot
    assert s["skew25"] > 0                                   # les puts sont plus chers : skew positif
    assert set(s["greeks"]) == {"delta_bn", "gamma_bn_per_1pct", "vega_musd_per_volpt",
                                "theta_musd_per_day", "rho_musd_per_pct"}
    assert abs(s["gex_bn"] - s["gex_calls_bn"] - s["gex_puts_bn"]) < 1e-6
    assert len(s["profile"]) > 5 and len(s["term"]) >= 2


def test_black_scholes_put_call_parity_and_missing_greeks_are_recomputed():
    S, K, T, iv = 7500.0, 7500.0, 0.25, 0.2
    dc, gc, vc, tc, rc = od.bs_greeks(S, K, T, iv, True)
    dp, gp, *_ = od.bs_greeks(S, K, T, iv, False)
    assert np.isclose(dc - dp, np.exp(-od.DIV * T))          # delta call - delta put
    assert np.isclose(gc, gp) and vc > 0 and tc < 0 and rc > 0
    payload = {"data": {"current_price": S, "options": [
        {"option": "SPXW261231C07500000", "iv": 0.2, "open_interest": 1000},
        {"option": "SPXW261231P07500000", "iv": 0.2, "open_interest": 1000, "gamma": 0, "delta": 0},
        {"option": "garbage", "iv": 0.2, "open_interest": 5}]}}
    _, ch = od.parse_chain(payload, NOW)
    assert len(ch) == 2 and (ch["gamma"] > 0).all() and ch.loc[ch["is_call"], "delta"].iloc[0] > 0


def test_empty_chain_is_a_clean_error():
    with pytest.raises(ValueError):
        od.parse_chain({"data": {"current_price": 7500, "options": []}}, NOW)


def test_fetch_options_snapshot_history_and_failure_is_not_fatal(tmp_path):
    rng = np.random.default_rng(2)
    payload = synthetic_cboe_payload(7500.0, 18.0, NOW, rng)
    h = Health()
    path = tmp_path / "hist.csv"
    out = sources.fetch_options(NOW, 7555.0, path, h, fetch_json=lambda u: payload)
    assert out["basis"] == 55.0 and out["call_wall_es"] == out["call_wall"] + 55.0
    sources.fetch_options(NOW, 7555.0, path, h, fetch_json=lambda u: payload)    # même jour : remplacé
    assert len(pd.read_csv(path)) == 1
    feats = od.load_history_features(path)
    assert {"x_gex_bn", "x_flip_dist", "x_skew25"} <= set(feats.columns)

    def boom(u):
        raise RuntimeError("403")
    h2 = Health()
    assert sources.fetch_options(NOW, 7555.0, path, h2, fetch_json=boom) is None
    assert h2.to_list()[0]["status"] == "missing"


def test_extras_merge_options_history_and_are_shifted(tmp_path):
    p = tmp_path / "hist.csv"
    pd.DataFrame({"date": ["2026-12-10", "2026-12-11"], "spot": [7500, 7510], "gex_bn": [1.0, 2.0],
                  "flip": [7400, 7400], "call_wall": [7600, 7600], "put_wall": [7400, 7400],
                  "atm_iv": [.18, .19], "skew25": [.04, .05], "pcr_oi": [1.2, 1.3]}).to_csv(p, index=False)
    ex = data.load_extras(path=tmp_path / "none.csv", options_path=p)
    assert ex.loc["2026-12-11", "x_gex_bn"] == 1.0           # la valeur du 10 n'est visible que le 11


def test_yahoo_calendar_parsing_is_tolerant():
    raw = pd.DataFrame({"Event": ["Nonfarm Payrolls", "Weekly Jobless Claims", "Japan CPI", "Random thing"],
                        "Region": ["US", "US", "JP", "US"],
                        "Event Time": ["2026-12-18T13:30:00Z", "2026-12-17T13:30:00Z",
                                       "2026-12-18T01:30:00Z", "2026-12-18T15:00:00Z"]})
    ev = events.parse_yahoo_calendar(raw)
    assert list(ev["name"]) == ["Nonfarm Payrolls", "Weekly Jobless Claims", "Random thing"]   # hors États-Unis écarté
    assert list(ev["impact"]) == ["high", "medium", "low"]
    assert ev["time"].iloc[0].hour == 14 and ev["time"].iloc[0].minute == 30                    # Paris
    assert len(events.parse_yahoo_calendar(pd.DataFrame({"x": [1]}))) == 0


def test_rule_events_dst_and_fomc(tmp_path):
    ev = events.rule_events(pd.Timestamp("2026-03-01", tz="Europe/Paris"), pd.Timestamp("2026-04-30", tz="Europe/Paris"))
    nfp = ev[ev["name"].str.contains("NFP")]
    hours = {t.strftime("%Y-%m-%d"): t.hour for t in nfp["time"]}
    assert hours["2026-03-06"] == 14 and hours["2026-04-03"] == 14      # 8h30 New York = 14h30 Paris
    fomc = ev[ev["name"].str.contains("FOMC")]
    assert fomc["time"].iloc[0].strftime("%Y-%m-%d %H") == "2026-03-18 19"   # DST US déjà actif, Europe pas encore
    assert events.nfp_release_day(2025, 7).isoformat() == "2025-08-01"
    assert events.is_fomc_day(pd.Timestamp("2026-12-09")) == 1


def test_build_events_merges_cache_and_survives_fetch_failure(tmp_path):
    cache = tmp_path / "cal.csv"
    fetched = pd.DataFrame({"time": [pd.Timestamp("2026-12-15 14:30", tz="Europe/Paris")],
                            "name": ["CPI (Yahoo)"], "impact": ["high"], "source": ["yahoo"]})
    h = Health()
    ev = events.build_events(NOW - pd.Timedelta(days=60), NOW + pd.Timedelta(days=30), cache_path=cache,
                             macro_path=tmp_path / "m.csv", fetcher=lambda a, b: fetched, health=h)
    assert (ev["name"] == "CPI (Yahoo)").any() and cache.exists()
    def boom(a, b):
        raise RuntimeError("hors ligne")
    h2 = Health()
    ev2 = events.build_events(NOW - pd.Timedelta(days=60), NOW + pd.Timedelta(days=30), cache_path=cache,
                              macro_path=tmp_path / "m.csv", fetcher=boom, health=h2)
    assert (ev2["name"] == "CPI (Yahoo)").any()                       # le cache reste utilisé
    assert h2.to_list()[0]["status"] == "degraded"
    up = events.upcoming(ev2, pd.Timestamp("2026-12-15 08:00", tz="Europe/Paris"), 24)
    assert any(e["name"] == "CPI (Yahoo)" for e in up)


def test_cboe_refused_falls_back_to_yahoo_with_recomputed_greeks(tmp_path):
    def refused(u):
        raise RuntimeError("HTTP Error 403: Forbidden")
    yahoo_chain = {"data": {"current_price": 7500.0, "options": [
        {"option": f"SPXW261231{cp}{k:08d}", "iv": 0.17 + 0.00002 * abs(k - 7500000) / 1000,
         "open_interest": 800, "volume": 5, "bid": 10.0, "ask": 11.0}
        for cp in "CP" for k in range(7200000, 7800001, 25000)]}}
    s = od.fetch_summary(NOW, fetch_json=refused, yahoo=lambda: yahoo_chain)
    assert s["source"] == "Yahoo" and "403" in s["fallback_errors"][0]
    assert s["greeks_source"].startswith("Black-Scholes")
    assert set(s["greeks"]) == {"delta_bn", "gamma_bn_per_1pct", "vega_musd_per_volpt",
                                "theta_musd_per_day", "rho_musd_per_pct"}
    assert all(np.isfinite(v) for v in s["greeks"].values())
    h = Health()
    out = sources.fetch_options(NOW, 7555.0, str(tmp_path / "h.csv"), h, fetch_json=refused,
                                yahoo=lambda: yahoo_chain)
    assert out["source"] == "Yahoo" and h.to_list()[0]["status"] == "degraded"


def test_both_sources_fail_gives_one_combined_error():
    def refused(u):
        raise RuntimeError("403")
    def yahoo():
        raise RuntimeError("429")
    with pytest.raises(RuntimeError) as e:
        od.fetch_summary(NOW, fetch_json=refused, yahoo=yahoo)
    assert "CBOE" in str(e.value) and "Yahoo" in str(e.value)


def test_black76_cross_check_agrees_when_carry_assumptions_hold():
    rng = np.random.default_rng(3)
    payload = synthetic_cboe_payload(7500.0, 18.0, NOW, rng)
    spot, ch = od.parse_chain(payload, NOW)
    k = od.cross_check(spot, ch)
    assert k["verdict"] in {"cohérent", "écart modéré", "écart fort : hypothèses de taux/dividende à revoir"}
    assert np.isfinite(k["gex_gap_pct"]) and k["gex_gap_pct"] < 25
    d, g, v = od.black76_greeks(7500.0, 7500.0, 0.25, 0.2, True)
    assert 0 < d < 1 and g > 0 and v > 0


def test_black_scholes_matches_independent_analytic_values():
    """Valeurs de référence recalculées à part avec scipy.stats.norm (pas avec ndtr du module)."""
    from scipy.stats import norm
    S, K, T, iv = 100.0, 100.0, 1.0, 0.20
    r, q = od.RATE, od.DIV
    d1 = (np.log(S / K) + (r - q + iv ** 2 / 2) * T) / (iv * np.sqrt(T))
    d2 = d1 - iv * np.sqrt(T)
    delta, gamma, vega, theta, rho = od.bs_greeks(S, K, T, iv, True)
    assert np.isclose(delta, np.exp(-q * T) * norm.cdf(d1))
    assert np.isclose(gamma, np.exp(-q * T) * norm.pdf(d1) / (S * iv * np.sqrt(T)))
    assert np.isclose(vega, S * np.exp(-q * T) * norm.pdf(d1) * np.sqrt(T) / 100)
    assert np.isclose(rho, K * T * np.exp(-r * T) * norm.cdf(d2) / 100)
    # valeur connue : call à la monnaie, r=0, q=0, iv=20 %, T=1 -> delta = N(0.1) = 0.5398
    od_r, od_q = od.RATE, od.DIV
    od.RATE = od.DIV = 0.0
    try:
        d, g, *_ = od.bs_greeks(100.0, 100.0, 1.0, 0.2, True)
    finally:
        od.RATE, od.DIV = od_r, od_q
    assert abs(d - 0.5398) < 1e-3 and abs(g - 0.01985) < 1e-4
    # theta par jour négatif pour un call à la monnaie, vega positif
    assert theta < 0 and vega > 0
