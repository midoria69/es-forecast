"""Pipeline complet : données -> variables -> validation -> modèle final -> prévisions -> fichiers du site."""
from __future__ import annotations

import time
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from . import backtest as bt
from . import evaluate as ev
from . import events as ev_mod
from . import risk as rk
from . import tiers as tr
from .config import DISCLAIMER, MODEL_VERSION, TZ, WINDOWS
from . import excursion as exc_mod
from . import passage as ps
from . import rangeengines as reng
from .data import Bundle, DataError, data_warnings, load_csv, load_live, validate_es
from .features import at_hour, build_dataset, feature_columns, window_features
from .models import ForecastModel
from .publish import (history_summary, load_log, resolve_log, upsert_forecasts,
                      write_outputs)
from .synthetic import make_synthetic


def _say(msg: str, verbose: bool) -> None:
    if verbose:
        print(msg, flush=True)


def next_window_start(now: pd.Timestamp, win) -> pd.Timestamp:
    """Prochain début de créneau (heure de Paris), week-ends exclus."""
    day = pd.Timestamp(now.tz_convert(TZ).date())  # minuit naïf, jour calendaire
    t0 = at_hour(day, win.h0)
    while t0 < now or t0.dayofweek >= 5:
        day = day + pd.Timedelta(days=1)
        t0 = at_hour(day, win.h0)
    return t0


def market_closed(now: pd.Timestamp) -> bool:
    """ES : fermé du vendredi 23h au dimanche 00h (heure de Paris), à peu de chose près."""
    n = now.tz_convert(TZ)
    return n.dayofweek == 5 or (n.dayofweek == 4 and n.hour >= 23)


def pick_reference_price(bundle: Bundle, es: pd.DataFrame, now: pd.Timestamp, manual: float | None,
                         max_age_min: float = 90.0) -> dict:
    """Prix de départ des fourchettes : manuel > dernière cotation fraîche > dernière barre 1 h.

    Les modèles sont entraînés avec le prix à l'ouverture du créneau comme référence ; la dernière
    clôture horaire peut dater de plusieurs heures (nuit, week-end), d'où ce choix explicite."""
    bar_px, bar_t = float(es["close"].iloc[-1]), es.index[-1] + pd.Timedelta(hours=1)
    if manual is not None:
        return {"price": float(manual), "time": now.isoformat(), "source": "prix saisi", "age_min": 0.0,
                "bar_price": bar_px, "gap_pts": float(manual) - bar_px, "fresh": True}
    q = bundle.last_quote
    if q is not None:
        qt = pd.Timestamp(q["time"]).tz_convert(TZ)
        age = (now - qt).total_seconds() / 60
        if age <= max_age_min or (market_closed(now) and age < 72 * 60):
            return {"price": float(q["price"]), "time": qt.isoformat(), "source": q["source"],
                    "age_min": float(max(age, 0)), "bar_price": bar_px,
                    "gap_pts": float(q["price"]) - bar_px, "fresh": age <= max_age_min or market_closed(now)}
    age = (now - bar_t).total_seconds() / 60
    return {"price": bar_px, "time": bar_t.isoformat(), "source": "dernière barre 1 h",
            "age_min": float(max(age, 0)), "bar_price": bar_px, "gap_pts": 0.0,
            "fresh": age <= max_age_min or market_closed(now)}


def _term_block(bundle: Bundle) -> dict | None:
    c = bundle.ctx
    if c is None or "vix" not in c or c["vix"].dropna().empty:
        return None
    last = c.dropna(subset=["vix"]).iloc[-1]
    vix = float(last["vix"])
    pts = []
    for label, days, col in (("VIX 9 jours", 9, "ts_9d"), ("VIX 30 jours", 30, None),
                             ("VIX 3 mois", 93, "ts_3m"), ("VIX 6 mois", 186, "ts_6m")):
        if col is None:
            pts.append({"label": label, "days": days, "value": vix})
        elif col in last.index and pd.notna(last[col]):
            pts.append({"label": label, "days": days, "value": vix * (1 + float(last[col]))})
    ser = c.dropna(subset=["vix"]).tail(90)
    hist = [{"d": str(i.date()), "vix": float(r["vix"]),
             "ts_3m": (None if "ts_3m" not in c or pd.isna(r.get("ts_3m")) else float(r["ts_3m"]))}
            for i, r in ser.iterrows()]
    slope = None
    if len(pts) >= 3 and pts[0]["value"]:
        slope = (pts[2]["value"] / pts[1]["value"] - 1) if len(pts) > 2 else None
    return {"asof": str(c.dropna(subset=["vix"]).index[-1].date()), "points": pts, "history": hist,
            "vvix": float(last["vvix"]) if "vvix" in last.index and pd.notna(last.get("vvix")) else None,
            "skew": float(last["skew_idx"]) if "skew_idx" in last.index and pd.notna(last.get("skew_idx")) else None,
            "slope_3m_1m": slope,
            "shape": None if slope is None else ("contango (marché calme)" if slope > 0.02 else
                                                 "backwardation (stress)" if slope < -0.02 else "plate")}


def load_bundle(source: str, days: int = 520, momentum: float = 0.0, es_csv=None,
                ctx_csv=None, nq_csv=None, end: str | None = None) -> Bundle:
    if source == "synthetic":
        kw = {"end": end} if end else {}
        return make_synthetic(days=days, momentum=momentum, **kw)
    if source == "live":
        return load_live()
    if source == "csv":
        if not es_csv:
            raise DataError("--es-csv est requis avec --source csv")
        return load_csv(es_csv, ctx_csv, nq_csv)
    raise DataError(f"source inconnue : {source}")


def run(source: str = "synthetic", out_dir: str = "site/data", log_path: str = "data/forecast_log.csv",
        price: float | None = None, now: pd.Timestamp | None = None, seed: int = 0,
        n_splits: int = 5, days: int = 520, momentum: float = 0.0, es_csv=None,
        ctx_csv=None, nq_csv=None, verbose: bool = True, end: str | None = None,
        tier: int | None = None, min_windows: dict | None = None,
        state_path: str | None = "data/model_state.json",
        risk_cfg: rk.RiskConfig | None = None) -> dict:
    t_start = time.time()
    cfg = risk_cfg or rk.RiskConfig()
    _say(f"[1/7] Chargement des données ({source})", verbose)
    bundle = load_bundle(source, days, momentum, es_csv, ctx_csv, nq_csv, end)
    issues = validate_es(bundle.es)
    if issues:
        raise DataError("données invalides : " + " ; ".join(issues))
    if source != "synthetic":
        for w_ in data_warnings(bundle.es):
            bundle.health.append({"id": "ticks", "label": "Qualité des prix ES", "status": "degraded",
                                  "detail": w_[:200], "rows": None, "asof": None, "fallback": None})
    now_given = now is not None
    now = now if now is not None else (
        pd.Timestamp.now(tz=TZ) if source != "synthetic" else bundle.es.index[-1] + pd.Timedelta(hours=1))
    now = now.tz_convert(TZ) if now.tzinfo else now.tz_localize(TZ)
    if source != "synthetic":
        # La barre horaire en cours n'est pas terminée : à l'entraînement, la dernière barre l'est toujours.
        bundle.es = bundle.es[bundle.es.index + pd.Timedelta(hours=1) <= now]
        if len(bundle.es) < 500:
            raise DataError("historique insuffisant après retrait de la barre en cours")
    es = bundle.es
    last_bar = es.index[-1]
    last_bar_end = last_bar + pd.Timedelta(hours=1)

    _say("[2/7] Construction des variables et des cibles", verbose)
    ds = build_dataset(bundle)
    all_features = feature_columns(ds)
    usable, feature_status = tr.usable_features(ds, all_features)
    _say(f"      {len(ds)} créneaux, {len(usable)}/{len(all_features)} variables exploitables", verbose)

    _say("[3/7] Relais des modèles et validation walk-forward purgée", verbose)
    decision = tr.choose_tier(ds, usable, n_splits=n_splits, seed=seed, min_windows=min_windows,
                              state_path=state_path if not tier and source == "live" else None,
                              force=tier, now=now)
    active = decision["active"]
    features = tr.feature_set(active, usable)
    pred = decision["preds"][active]
    _say(f"      niveau actif : {active} « {decision['active_name']} » ({decision['why']})", verbose)
    sp = state_path if not tier and source == "live" else None
    sel = reng.select(ds, pred, n_splits=n_splits, state_path=sp, now=now)
    log0 = load_log(log_path)
    guard = reng.live_guard(log0[log0["source"] == source] if len(log0) else log0, sel["scores"][sel["active"]])
    sel = reng.apply_guard(sel, guard, sp, now)
    pred = sel["pred"]
    _say(f"      moteur d'amplitude : {sel['active']} ({sel['why']})", verbose)
    exc = exc_mod.select(ds, features, n_splits=n_splits, state_path=sp, now=now)
    _say(f"      excursions haut/bas : {exc['active']} ({exc['why']})", verbose)
    cal = ps.fit_sigma_scale(ds, pred)
    metrics = ev.evaluate(ds, pred)
    gate_list = ev.gates(metrics)
    backtest = bt.backtest(ds, pred)
    backtest_risk = rk.simulate(ds, pred, es, cfg)
    backtest_risk_ev = rk.simulate(ds, pred, es, cfg, ev_filter=True, sigma_scale=cal["sigma_scale"])
    reliable = ev.direction_reliable(gate_list)
    vol_ok = next(g["passed"] for g in gate_list if g["id"] == "vol")

    _say("[4/7] Entraînement du modèle final", verbose)
    final = ForecastModel(features, seed=seed, tier=active).fit(ds[features], ds)

    _say("[5/7] Prévisions des prochains créneaux", verbose)
    ref = pick_reference_price(bundle, es, now, price)
    ref_price = ref["price"]
    age_h = (now - last_bar_end).total_seconds() / 3600
    stale = source != "synthetic" and age_h > 3 and not market_closed(now)
    events_next = ev_mod.upcoming(bundle.events, now, hours=168, windows=WINDOWS)
    opt = bundle.options
    forecasts, log_rows = [], []
    for win in WINDOWS.values():
        t0 = next_window_start(now, win)
        res = window_features(bundle, t0, win)
        if res is None:
            raise DataError(f"variables impossibles à construire pour le créneau {win.id}")
        feats, levels = res
        p = final.predict(pd.DataFrame([feats]).reindex(columns=features)).iloc[0]
        xrow = pd.DataFrame([feats]).reindex(columns=all_features)
        rng_frac = reng.predict_live(sel, xrow, float(p["range"]))
        t1 = at_hour(t0, win.h1)
        p_model = float(p["p_up"])
        # Sans avantage directionnel démontré, on publie le taux de base historique du créneau
        # (et non la sortie brute du modèle) pour ne pas suggérer un signal qui n'existe pas.
        base = float(ds.loc[ds["window"] == win.id, "y_up"].tail(250).mean())
        p_pub = p_model if reliable else base
        q10_pts, q90_pts = ref_price * float(p["q10"]), ref_price * float(p["q90"])
        range_pts = ref_price * rng_frac
        excursions = exc_mod.predict_row(exc, xrow, ref_price)
        excursions["source"] = "modèle" if exc["use_model"] else "référence historique"
        passage = ps.plan_levels(ref_price, p_pub, reliable, range_pts, cal["sigma_scale"], cfg,
                                 rk.stop_points(range_pts, cfg))
        plan = rk.build_plan(ref_price, p_pub, range_pts, q10_pts, q90_pts, reliable, cfg, passage)
        lv = {k: v for k, v in levels.items()}
        if opt:
            for k in ("flip", "call_wall", "put_wall"):
                v = opt.get(k + "_es")
                if v is not None:
                    lv["gex_" + k] = float(v)
        in_win = [e for e in events_next if e["window"] == win.id and
                  t0 <= pd.Timestamp(e["time"]) < t1]
        f = {
            "id": win.id, "label": win.label, "start": t0.isoformat(), "end": t1.isoformat(),
            "price_ref": ref_price,
            "p_up": p_pub, "p_down": 1 - p_pub, "p_up_model": p_model,
            "p_up_is_model": bool(reliable), "base_rate_up": base,
            "median_target": ref_price * (1 + float(p["q50"])),
            "low80": ref_price * (1 + float(p["q10"])),
            "high80": ref_price * (1 + float(p["q90"])),
            "expected_range_pts": range_pts, "excursions": excursions, "range_engine": sel["active"],
            "p_highvol": float(p["p_highvol"]),
            "levels": lv, "plan": plan, "events": in_win,
            "context": {
                "vix": feats["vix"], "vix_move_pts": ref_price * feats["vix_move"],
                "vix1d": None if pd.isna(feats.get("vix1d")) else float(feats["vix1d"]),
                "vix1d_move_pts": None if pd.isna(feats.get("vix1d_move")) else ref_price * float(feats["vix1d_move"]),
                "implied_move_pts": (opt.get("implied") or {}).get("pts") if opt else None,
                "implied_move_days": (opt.get("implied") or {}).get("days") if opt else None,
                "realized_vol_pts": ref_price * feats["rv_d"],
                "macro_in_window": bool(feats["macro_win"]), "macro_today": bool(feats["macro_day"]),
                "macro_hi_today": bool(feats["macro_hi_day"]), "fomc_day": bool(feats["fomc_day"]),
                "trend": "haussière" if feats["trend_slow"] > 0 else "baissière",
                "flow_imbalance_24h": None if pd.isna(feats.get("m_imb24")) else float(feats["m_imb24"]),
                "ts_3m": None if pd.isna(feats.get("ts_3m")) else float(feats["ts_3m"]),
            },
        }
        forecasts.append(f)
        log_rows.append({
            "generated_at": now.isoformat(), "window": win.id, "t0": t0.isoformat(),
            "t_end": t1.isoformat(), "price_ref": ref_price, "p_up": p_model,
            "q10": float(p["q10"]), "q50": float(p["q50"]), "q90": float(p["q90"]),
            "range": float(rng_frac), "source": source, "model_version": MODEL_VERSION,
            "tier": active, "action": plan["action"], "engine": sel["active"],
        })
    forecasts.sort(key=lambda x: x["start"])

    _say("[6/7] Archivage", verbose)
    log = resolve_log(load_log(log_path), es, now)
    log = upsert_forecasts(log, log_rows)
    log = resolve_log(log, es, now)
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    log.to_csv(log_path, index=False)

    _say("[7/7] Publication", verbose)
    tier_txt = f"Niveau {active} « {decision['active_name']} »"
    message = (
        "Signal directionnel significatif hors-échantillon : à confirmer en démo avant tout usage."
        if reliable else
        "Aucun avantage directionnel démontré hors-échantillon : la probabilité de hausse reste "
        "proche de 50 % et ne doit pas servir de signal. "
        + ("La fourchette et l'amplitude battent le benchmark VIX et restent exploitables."
           if vol_ok else "L'amplitude ne bat pas non plus le benchmark VIX : utiliser le VIX seul.")
    )
    generated = pd.Timestamp.now(tz=TZ)
    latest = {
        "schema": 2, "generated_at": generated.isoformat(), "source": source,
        "is_demo": source == "synthetic", "model_version": MODEL_VERSION,
        "model_tier": {"active": active, "name": decision["active_name"], "label": tier_txt,
                       "why": decision["why"]},
        "range_engine": {"active": sel["active"], "why": sel["why"], "excursions": exc["active"]},
        "data_through": last_bar_end.isoformat(), "data_age_hours": age_h, "stale": stale,
        "market_closed": market_closed(now),
        "price_ref": ref_price, "ref": ref, "disclaimer": DISCLAIMER,
        "risk": {k: v for k, v in asdict(cfg).items()} | {
            "max_loss_trade_usd": cfg.max_loss_trade_usd, "max_stop_pts": cfg.max_stop_pts},
        "reliability": {"direction_reliable": reliable, "range_reliable": vol_ok, "message": message},
        "windows": forecasts,
    }
    log_src = log[log["source"] == source]
    tail = log_src.sort_values("t0", ascending=False).head(60)
    history = {"generated_at": generated.isoformat(), "summary": history_summary(log_src),
               "rows": tail.to_dict(orient="records")}
    tiers_pub = {k: v for k, v in decision.items() if k not in ("preds", "features")}
    n_tiers = sum(1 for r in decision.get("table", []) if r.get("eligible")) or 1
    n_tests = len(gate_list) * n_tiers
    multiplicity = {
        "n_gates": len(gate_list), "n_tiers_examined": n_tiers, "n_tests": n_tests,
        "alpha_adjusted": 0.05 / n_tests,
        "message": (f"{n_tests} comparaisons ont été faites ({len(gate_list)} critères × {n_tiers} niveau(x) de modèle). "
                    f"Avec autant d'essais, un critère peut être franchi par chance : un résultat n'est crédible que s'il "
                    f"reste franchi sur la durée, et il faudrait un seuil de {0.05 / n_tests:.3f} pour garder 5 % de risque "
                    f"d'erreur global."),
    }
    performance = {
        "generated_at": generated.isoformat(), "source": source, "n_samples": int(len(ds)),
        "features": features, "metrics": metrics, "gates": gate_list, "backtest": backtest,
        "backtest_risk": backtest_risk, "tiers": tiers_pub, "feature_status": feature_status,
        "multiplicity": multiplicity,
        "engines": {"active": sel["active"], "why": sel["why"], "table": sel["table"], "history": sel["history"],
                    "guard": guard, "vix_benchmark_bp": metrics.get("mae_range_vix_bp"),
                    "vix1d_benchmark_bp": metrics.get("mae_range_vix1d_bp")},
        "excursion": {"active": exc["active"], "why": exc["why"], "use_model": exc["use_model"],
                      "scores": exc["scores"], "coverage": exc["coverage"], "n": exc["n"],
                      "skill": exc["skill"], "history": exc["history"]},
        "passage": cal, "backtest_risk_ev": backtest_risk_ev,
    }
    market = {
        "generated_at": generated.isoformat(), "is_demo": source == "synthetic",
        "options": opt, "term": _term_block(bundle), "events": events_next,
        "health": bundle.health,
    }
    # --- couche Direction (v1.4.0) : isolée, une panne n'affecte pas les autres sorties
    try:
        from .direction import run as dir_run
        dpaths = dir_run.paths_for(log_path, state_path if not tier and source == "live" else None)
        direction = dir_run.compute(
            bundle, ds, now,
            [{"id": f["id"], "t0": f["start"], "ref": f["price_ref"], "ref_source": ref["source"]} for f in forecasts],
            dpaths, MODEL_VERSION, is_demo=(source == "synthetic"))
    except Exception as e:  # noqa: BLE001 - l'échec est publié, jamais masqué
        direction = {"error": f"{type(e).__name__}: {e}"[:300], "generated_at": generated.isoformat()}
        _say(f"      Direction : ÉCHEC ({direction['error']})", verbose)
    paths = write_outputs(out_dir, latest, performance, history, market, extra={"direction": direction})
    _say(f"Terminé en {time.time() - t_start:.1f} s -> {out_dir}", verbose)
    _ = now_given
    return {"paths": paths, "latest": latest, "performance": performance,
            "gates": gate_list, "reliable": reliable, "tier": active}
