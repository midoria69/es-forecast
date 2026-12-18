"""Archivage des prévisions, rapprochement avec le réel et écriture des fichiers du site."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .config import SCHEMA_VERSION, TZ, WINDOWS
from .features import window_targets

LOG_COLUMNS = [
    "generated_at", "window", "t0", "t_end", "price_ref", "p_up", "q10", "q50", "q90",
    "range", "source", "model_version", "realized_ret", "realized_up", "realized_range",
    "in_band", "resolved_at", "tier", "action", "engine",
]


def clean(obj):
    """Rend un objet sérialisable en JSON (numpy -> python, NaN -> null, arrondis)."""
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        f = float(obj)
        return None if math.isnan(f) or math.isinf(f) else round(f, 6)
    if isinstance(obj, pd.Timestamp):
        return obj.isoformat()
    return obj


# ------------------------------------------------------------------ journal
TEXT_COLUMNS = ["generated_at", "window", "t0", "t_end", "source", "model_version", "resolved_at", "action", "engine"]


def _typed(log: pd.DataFrame) -> pd.DataFrame:
    """Colonnes textuelles en `object`, même quand elles sont vides.

    Relu depuis un CSV, `resolved_at` est entièrement vide à la première exécution et pandas
    le lit en float64 : y écrire une date lèverait une TypeError au deuxième lancement."""
    log = log.copy()
    for c in TEXT_COLUMNS:
        log[c] = log[c].astype(object)
    return log


def load_log(path: str | Path) -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=LOG_COLUMNS)
    return _typed(pd.read_csv(p).reindex(columns=LOG_COLUMNS))


def upsert_forecasts(log: pd.DataFrame, rows: list[dict]) -> pd.DataFrame:
    """Ajoute les nouvelles prévisions ; une re-génération du même créneau remplace l'ancienne
    tant qu'elle n'est pas rapprochée du réel."""
    new = pd.DataFrame(rows).reindex(columns=LOG_COLUMNS)
    if log.empty:
        return new
    key_new = set(zip(new["window"], new["t0"], new["source"]))
    keep = [not (k in key_new and pd.isna(r)) for k, r in
            zip(zip(log["window"], log["t0"], log["source"]), log["realized_ret"])]
    return pd.concat([log[keep], new], ignore_index=True)


def resolve_log(log: pd.DataFrame, es: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """Remplit le résultat réel des créneaux terminés et présents dans les données."""
    log = _typed(log)
    for i in log.index[log["realized_ret"].isna()]:
        row = log.loc[i]
        win = WINDOWS.get(row["window"])
        if win is None:
            continue
        tg = window_targets(es, pd.Timestamp(row["t0"]), win)
        if tg is None:
            continue
        log.loc[i, ["realized_ret", "realized_up", "realized_range"]] = [
            tg["y_ret"], tg["y_up"], tg["y_range"]]
        log.loc[i, "in_band"] = int(row["q10"] <= tg["y_ret"] <= row["q90"])
        log.loc[i, "resolved_at"] = now.isoformat()
    return log


def history_summary(log: pd.DataFrame) -> dict:
    r = log.dropna(subset=["realized_ret"])
    if r.empty:
        return {"n_resolved": 0, "n_pending": int(len(log))}
    y = r["realized_up"].astype(float)
    p = r["p_up"].astype(float)
    return {
        "n_resolved": int(len(r)), "n_pending": int(len(log) - len(r)),
        "hit_rate": float(((p > 0.5) == (y > 0.5)).mean()),
        "coverage_10_90": float(r["in_band"].astype(float).mean()),
        "brier": float(((p - y) ** 2).mean()),
        "mean_abs_range_error_bp": float((r["range"].astype(float) - r["realized_range"].astype(float)).abs().mean() * 1e4),
    }


# ------------------------------------------------------------------ fichiers du site
def write_outputs(out_dir: str | Path, latest: dict, performance: dict, history: dict,
                  market: dict | None = None, extra: dict | None = None) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    payload = {"latest": clean(latest), "performance": clean(performance), "history": clean(history),
               "market": clean(market or {})}
    for name, data in (extra or {}).items():     # fichiers optionnels (ex. direction.json)
        payload[name] = clean(data)
    for d in payload.values():
        d["schema_version"] = SCHEMA_VERSION
    paths = {}
    for name, data in payload.items():
        p = out / f"{name}.json"
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        paths[name] = str(p)
    # Même contenu en script : le site fonctionne aussi ouvert directement (file://).
    bundle = out / "bundle.js"
    bundle.write_text("window.ESF = " + json.dumps(payload, ensure_ascii=False) + ";\n",
                      encoding="utf-8")
    paths["bundle"] = str(bundle)
    return paths
