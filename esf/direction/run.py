"""Orchestration de la couche Direction : évaluation, apprentissage, prévisions du jour, journal, publication.

Appelée une seule fois par pipeline.run, dans un try/except : une panne ici ne casse jamais les autres sorties
(l'échec est alors publié tel quel dans direction.json).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ..config import DISCLAIMER, TZ, WINDOWS
from ..features import window_features
from . import config as C
from . import evaluate as dev
from . import importer, log as dlog, state as dstate, trades as dtrades
from .features import build_frame, extra_features
from .models import predict_all
from .target import add_targets
from .vote import NO_SIGNAL, vote

DOC_REF = ("Historique : prix de référence = dernière cotation avant le début du créneau (la clôture de la barre 1 h "
           "qui se termine à t0 est la dernière cotation 5 min). Usage réel : le prix que vous saisissez peut différer de "
           "quelques ticks ; le journal indique la source de chaque prix.")


def paths_for(log_path, state_path) -> dict:
    lp = Path(log_path)
    name = lp.name.replace("forecast_log", "direction_log") if "forecast_log" in lp.name else "direction_" + lp.name
    d = lp.parent
    return {"log": str(d / name), "user_ref": str(d / "user_ref_prices.csv"), "user_trades": str(d / "user_trades.csv"),
            "imported": str(d / "imported" / "es_5m.csv.gz"), "import_report": str(d / "imported" / "report.json"),
            "models": str(d / "direction_models") if state_path else None, "state": state_path}


def load_user_refs(path) -> dict:
    """{(date, créneau): prix} depuis data/user_ref_prices.csv (colonnes date, window, price)."""
    try:
        df = pd.read_csv(path, dtype=str)
        return {(str(r["date"]).strip(), str(r["window"]).strip().upper()): float(r["price"])
                for _, r in df.iterrows() if str(r.get("price", "")).strip()}
    except (FileNotFoundError, pd.errors.EmptyDataError, KeyError, ValueError):
        return {}


def _pool(oos: pd.DataFrame, y: pd.Series, move: pd.Series, live: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series, pd.Series, dict]:
    """Historique hors-échantillon + créneaux archivés avant leur déroulement (ces derniers priment à date égale)."""
    hist = oos.copy()
    hist["y"], hist["move"] = y.loc[oos.index], move.loc[oos.index]
    n_live = 0
    if len(live):
        live = live.copy()
        live.index = live.index.tz_convert(TZ)
        hist = hist[~hist.index.isin(live.index)]
        live = live[hist.columns.intersection(live.columns).tolist()]
        hist = pd.concat([hist, live]).sort_index()
        n_live = len(live)
    return hist[list(oos.columns)], hist["y"], hist["move"], {"n_history_oos": int(len(hist) - n_live), "n_live": int(n_live)}


def compute(bundle, ds: pd.DataFrame, now: pd.Timestamp, next_windows: list[dict], paths: dict,
            version: str, is_demo: bool = False) -> dict:
    """next_windows : [{'id','t0','ref','ref_source'}] ; retourne le contenu de direction.json."""
    es = bundle.es
    imported = importer.load_imported(paths["imported"])
    bars5 = importer.merge_bars(bundle.bars5, imported)
    tg = add_targets(ds)
    X = build_frame(ds, es, bars5)
    valid = tg["d_target"].notna().to_numpy()
    n_ties = int((~valid).sum())
    Xv, yv, mv = X[valid], tg.loc[valid, "d_target"], tg.loc[valid, "d_move"]
    n_hist = int(len(Xv))
    messages, ready = [], n_hist >= C.RETRAIN_MIN_HISTORY
    log_df = dlog.load(paths["log"])
    log_df = dlog.resolve(log_df, es, now)
    trades = dtrades.evaluate(dtrades.load(paths["user_trades"]))

    stats = {k: {"id": k, "n": 0, "criteria": [], "retained": False, "reason": "historique insuffisant",
                 "calibration": []} for k in C.MODEL_IDS}
    pooled_info = {"n_history_oos": 0, "n_live": 0}
    models, oos = None, None
    retrain_note = None
    if not ready:
        messages.append(f"Historique insuffisant : {n_hist} créneaux exploitables, {C.RETRAIN_MIN_HISTORY} requis avant "
                        f"d'apprendre les modèles. Direction : « {NO_SIGNAL} ».")
    else:
        try:
            oos = dev.walk_forward(Xv, yv.to_numpy())
            live_ev = dlog.live_evidence(log_df)
            po, py, pm, pooled_info = _pool(oos, yv, mv, live_ev)
            stats = dev.evaluate_all(po, py, pm)
        except ValueError as e:
            messages.append(f"Évaluation impossible : {e}. Direction : « {NO_SIGNAL} ».")
            ready = False
    if ready:
        st = dstate.load_state(paths["state"]) if paths["state"] else {}
        go, why = dstate.should_retrain(st.get("direction", {}), n_hist)
        models = dstate.load_models(paths["models"]) if paths["models"] else None
        if models is None or (go and paths["state"]):
            models = dstate.train_and_save(Xv, yv.to_numpy(), paths["models"], paths["state"], now, n_hist,
                                           why if go else "modèle absent ou illisible : réentraîné")
            retrain_note = why if go else "modèle absent ou illisible : réentraîné"
        else:
            retrain_note = why
    for k in C.MODEL_IDS:
        if k != "m4" and not ready:
            stats[k]["reason"] = "historique insuffisant"
    retained = {k for k in C.MODEL_IDS if stats[k].get("retained")} if ready else set()

    # ------------------------------------------------------------ créneaux à venir
    refs = load_user_refs(paths["user_ref"])
    today, rows = [], []
    for nw in next_windows:
        win, t0 = WINDOWS[nw["id"]], pd.Timestamp(nw["t0"])
        ref, src = float(nw["ref"]), nw["ref_source"]
        manual = refs.get((str(t0.date()), nw["id"]))
        if manual is not None:
            ref, src = manual, "saisi"
        probs, info = {k: None for k in C.MODEL_IDS}, {}
        res = window_features(bundle, t0, win)
        if res is None:
            for k in C.MODEL_IDS:
                info[k] = {"status": "données insuffisantes", "reason": "variables du créneau impossibles à construire"}
        else:
            feats, _ = res
            ex = extra_features(es, bars5, t0, ref)
            m3_reason = ex.pop("m3_reason")
            profile = ex.pop("_profile", None)
            row = {**feats, **ex, "window": nw["id"]}
            Xr = pd.DataFrame([row], index=[t0])
            Xr["m3_ok"] = Xr["m3_ok"].astype(bool)
            if models is not None:
                P = predict_all(models, Xr).iloc[0]
                for k in C.MODEL_IDS:
                    v = P[k]
                    probs[k] = None if not np.isfinite(v) else float(v)
            else:       # modèles non appris : seul le taux de base (comptage) est disponible
                from .models import Model4
                m4 = Model4().fit(Xv[["window"]], yv.to_numpy()) if n_hist else None
                if m4 is not None:
                    probs["m4"] = float(m4.predict(Xr)[0])
            for k in C.MODEL_IDS:
                if probs[k] is not None:
                    info[k] = {"status": "ok", "reason": ""}
                elif k == "m3" and models is not None:
                    info[k] = {"status": "données insuffisantes", "reason": m3_reason or "modèle 3 non appris (trop peu de barres 5 min)"}
                else:
                    info[k] = {"status": "historique insuffisant", "reason": f"moins de {C.RETRAIN_MIN_HISTORY} créneaux"}
            info["_profile"] = profile
        vr = vote({k: probs[k] for k in C.MODEL_IDS}, retained)
        today.append({"id": nw["id"], "label": win.label, "start": t0.isoformat(),
                      "exit_hour_paris": C.EXIT_HOUR[nw["id"]], "ref_price": ref, "ref_source": src,
                      "volume_profile": info.pop("_profile", None),
                      "models": {k: {"p_up": probs[k], "decision": None if probs[k] is None else int(probs[k] >= 0.5),
                                     "retained": k in retained, **info.get(k, {})} for k in C.MODEL_IDS},
                      "vote": vr})
        rows.append(dlog.make_row(nw["id"], t0, ref, src, probs, retained, vr, version))
    log_df = dlog.upsert(log_df, rows, now)
    log_df = dlog.resolve(log_df, es, now)
    log_df = dlog.merge_trades(log_df, trades)
    dlog.save(log_df, paths["log"])

    # ------------------------------------------------------------ bilan jour par jour
    record = log_df.sort_values("t0", ascending=False).head(60)
    record_src = "journal archivé avant les créneaux"
    rec_rows = [{k: (None if pd.isna(v) else v) for k, v in r.items()} for r in record.to_dict(orient="records")]
    recon = []
    if oos is not None:
        tail = oos.tail(40)
        for t, r in tail.iloc[::-1].iterrows():
            tgt = tg.loc[t, "d_target"]
            recon.append({"date": str(t.date()), "window": ds.loc[t, "window"], "ref_price": float(tg.loc[t, "d_ref"]),
                          "exit_price": float(tg.loc[t, "d_exit"]),
                          "result": "hausse" if tgt == 1 else "baisse",
                          **{f"p_{k}": (None if not np.isfinite(r[k]) else float(r[k])) for k in C.MODEL_IDS},
                          **{f"v_{k}": ("sans signal" if not np.isfinite(r[k]) else
                                        ("succès" if int(r[k] >= 0.5) == int(tgt) else "échec")) for k in C.MODEL_IDS}})
    imp_rep = None
    try:
        import json
        imp_rep = json.loads(Path(paths["import_report"]).read_text(encoding="utf-8"))
    except Exception:
        pass
    n5 = int(len(bars5)) if bars5 is not None else 0
    m3_rows = int(X["m3_ok"].astype(bool).sum())
    if m3_rows < C.M3_MIN_ROWS:
        messages.append(f"Modèle 3 : {m3_rows} créneaux historiques avec profil de volume complet, {C.M3_MIN_ROWS} requis. "
                        f"Importez plus d'historique 5 min (CSV) pour l'activer.")
    return {
        "generated_at": now.isoformat(), "model_version": version, "is_demo": is_demo,
        "disclaimer": DISCLAIMER, "reference_doc": DOC_REF, "repo_url": C.REPO_URL,
        "config": {"exit_hour": C.EXIT_HOUR, "bucket_pts": C.BUCKET_PTS, "gate_auc": C.GATE_AUC,
                   "gate_auc_ci_low": C.GATE_AUC_CI_LOW, "gate_ece": C.GATE_ECE, "gate_t": C.GATE_T,
                   "min_windows": C.MIN_WINDOWS, "cost_pts": C.COST_PTS, "point_value": C.POINT_VALUE,
                   "max_contracts_window": C.MAX_CONTRACTS_WINDOW, "max_contracts_day": C.MAX_CONTRACTS_DAY,
                   "max_loss_day_usd": C.MAX_LOSS_DAY_USD, "retrain_min_history": C.RETRAIN_MIN_HISTORY,
                   "retrain_every": C.RETRAIN_EVERY},
        "status": {"ready": bool(ready), "n_history": n_hist, "n_ties_excluded": n_ties, "messages": messages,
                   "evidence": pooled_info, "n_bars_5m": n5, "n_m3_rows": m3_rows, "retrain": retrain_note,
                   "retained": sorted(retained),
                   "note_m4": "Le modèle 4 est la référence : il ne peut pas se battre lui-même et n'est jamais retenu."},
        "model_names": C.MODEL_NAMES, "today": today, "stats": stats,
        "record": {"source": record_src, "rows": rec_rows, "reconstructed_source":
                   "reconstitution hors-échantillon (validation walk-forward), pas des prévisions archivées",
                   "reconstructed": recon},
        "trades": trades, "import_report": imp_rep,
    }
