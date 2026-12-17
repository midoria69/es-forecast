"""Relais entre trois niveaux de modèles, selon l'historique atteint ET la preuve hors-échantillon.

Niveau 1 « Socle »      : toujours disponible, variables de base, modèles peu profonds.
Niveau 2 « Ensemble »   : dès `min_windows` créneaux ; gradient boosting + régression logistique.
Niveau 3 « Empilement » : dès `min_windows` créneaux ; + forêt d'arbres extrêmes, amplitude à deux
                          modèles, et variables d'options / de 5 minutes une fois assez remplies.

Un niveau supérieur ne prend la main que s'il a assez de créneaux ET s'il fait mieux que le
niveau en place sur la validation walk-forward purgée (marge exigée, pour éviter les bascules dues
au bruit). Sinon le niveau précédent reste en service : c'est un relais, pas un remplacement aveugle.
Chaque décision est conservée dans `data/model_state.json`.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from . import evaluate as ev
from .models import CORE_FEATURES

TIERS = {
    1: {"name": "Socle", "min_windows": 0,
        "desc": "Régression logistique et arbres peu profonds sur les variables de base."},
    2: {"name": "Ensemble", "min_windows": 600,
        "desc": "Gradient boosting + régression logistique, calendrier, microstructure estimée, VIX à terme."},
    3: {"name": "Empilement", "min_windows": 1500,
        "desc": "Ajoute une forêt d'arbres extrêmes, une amplitude à deux modèles, options et barres de 5 minutes."},
}
SPARSE_PREFIXES = ("x_", "m5_")        # variables dont l'historique se construit avec le temps
MIN_ROWS_SPARSE = 300                  # créneaux renseignés minimum pour activer une variable rare
MIN_COVERAGE = 0.6                     # sinon une variable ordinaire est écartée
GROUP_LABELS = {"x_": "Options et valorisation", "m5_": "Microstructure 5 min", "m_": "Microstructure 1 h",
                "ts_": "Structure du VIX", "vvix": "Structure du VIX", "skew_idx": "Structure du VIX",
                "macro_": "Calendrier", "fomc_": "Calendrier"}


def _group(col: str) -> str:
    for p, label in GROUP_LABELS.items():
        if col.startswith(p) or col == p:
            return label
    return "Prix et volatilité"


def usable_features(ds: pd.DataFrame, all_features: list[str]) -> tuple[list[str], list[dict]]:
    """Variables exploitables et état de chaque groupe (pour le site)."""
    n = len(ds)
    keep, rows = [], {}
    for c in all_features:
        nn = int(ds[c].notna().sum())
        sparse = c.startswith(SPARSE_PREFIXES)
        ok = nn >= MIN_ROWS_SPARSE if sparse else nn >= MIN_COVERAGE * n
        if ok:
            keep.append(c)
        g = _group(c)
        r = rows.setdefault(g, {"group": g, "n_features": 0, "n_active": 0, "min_rows": n, "sparse": False})
        r["n_features"] += 1
        r["n_active"] += int(ok)
        r["min_rows"] = min(r["min_rows"], nn) if nn else r["min_rows"]
        r["max_rows"] = max(r.get("max_rows", 0), nn)
        r["sparse"] = r["sparse"] or sparse
    status = []
    for r in rows.values():
        status.append({"group": r["group"], "n_features": r["n_features"], "n_active": r["n_active"],
                       "rows": r.get("max_rows", 0), "needed": MIN_ROWS_SPARSE if r["sparse"] else None,
                       "n_windows": n})
    return keep, status


def feature_set(tier: int, usable: list[str]) -> list[str]:
    if tier == 1:
        core = [f for f in usable if f in CORE_FEATURES]
        return core or usable
    if tier == 2:
        return [f for f in usable if not f.startswith(SPARSE_PREFIXES)]
    return list(usable)


def _beats(ch: dict, champ: dict) -> tuple[bool, str]:
    """Le challenger fait-il mieux, avec marge, que le niveau en place ?"""
    d_mae = ch["mae_range_bp"] / champ["mae_range_bp"] - 1
    d_brier = ch["brier"] - champ["brier"]
    if d_mae <= -0.01 and d_brier <= 0.0005:
        return True, f"amplitude {d_mae * 100:+.1f} % sans dégrader le Brier"
    # Un gain de Brier ne compte que si le modèle bat déjà la prévision naïve : sinon c'est du bruit.
    if d_brier <= -0.001 and d_mae <= 0.01 and ch["brier"] < ch["brier_naive"]:
        return True, f"Brier {d_brier:+.4f} sans dégrader l'amplitude"
    return False, f"pas d'amélioration nette (amplitude {d_mae * 100:+.1f} %, Brier {d_brier:+.4f})"


def _light(d: pd.DataFrame, pred: pd.DataFrame) -> dict:
    m = ev._metrics_block(d, pred, ci=False)
    return {k: m[k] for k in ("n", "auc", "brier", "brier_naive", "coverage_10_90", "mae_range_bp")}


def choose_tier(ds: pd.DataFrame, usable: list[str], n_splits: int = 5, seed: int = 0,
                min_windows: dict[int, int] | None = None, state_path: str | Path | None = None,
                force: int | None = None, now: pd.Timestamp | None = None) -> dict:
    n = len(ds)
    mins = {t: (min_windows or {}).get(t, spec["min_windows"]) for t, spec in TIERS.items()}
    eligible = [t for t in sorted(TIERS) if n >= mins[t]]
    preds, results, feats = {}, {}, {}
    for t in eligible:
        feats[t] = feature_set(t, usable)
        preds[t] = ev.walk_forward(ds, feats[t], n_splits=n_splits, seed=seed, tier=t)
        results[t] = _light(ds.loc[preds[t].index], preds[t])
    active, why = eligible[0], "niveau de départ"
    reasons = {}
    for t in eligible[1:]:
        ok, reason = _beats(results[t], results[active])
        reasons[t] = reason
        if ok:
            active, why = t, f"a pris le relais du niveau {active} : {reason}"
    if force is not None:
        if force not in TIERS:
            raise ValueError(f"niveau inconnu : {force}")
        if force not in preds:
            feats[force] = feature_set(force, usable)
            preds[force] = ev.walk_forward(ds, feats[force], n_splits=n_splits, seed=seed, tier=force)
            results[force] = _light(ds.loc[preds[force].index], preds[force])
        active, why = force, "niveau imposé manuellement"

    scores = {str(t): {k: (None if r.get(k) is None else round(float(r[k]), 5))
                       for k in ("brier", "auc", "mae_range_bp", "coverage_10_90")} for t, r in results.items()}
    history = _update_state(state_path, active, why, now, scores)
    nxt = next((t for t in sorted(TIERS) if t > max(eligible)), None)
    table = []
    for t, spec in TIERS.items():
        r = results.get(t, {})
        table.append({"tier": t, "name": spec["name"], "desc": spec["desc"],
                      "min_windows": mins[t], "eligible": t in eligible, "active": t == active,
                      "n_features": len(feats[t]) if t in feats else len(feature_set(t, usable)),
                      "brier": r.get("brier"), "auc": r.get("auc"),
                      "mae_range_bp": r.get("mae_range_bp"), "coverage": r.get("coverage_10_90"),
                      "verdict": reasons.get(t)})
    return {
        "active": active, "active_name": TIERS[active]["name"], "why": why, "eligible": eligible,
        "n_windows": n, "table": table, "preds": preds, "features": feats[active] if active in feats else None,
        "next_tier": nxt, "next_min_windows": mins[nxt] if nxt else None,
        "windows_missing": max(0, mins[nxt] - n) if nxt else 0,
        "eta_trading_days": max(0, mins[nxt] - n) / 2 if nxt else 0,
        "history": history,
    }


def _update_state(path, active: int, why: str, now: pd.Timestamp | None, scores: dict | None = None) -> list[dict]:
    if path is None:
        return []
    p = Path(path)
    state = {"active": None, "history": []}
    if p.exists():
        try:
            state = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            pass
    if state.get("active") != active:
        state["history"].append({"at": (now or pd.Timestamp.now(tz="Europe/Paris")).isoformat(),
                                 "from": state.get("active"), "to": active, "reason": why,
                                 "scores": scores or {}})
        state["active"] = active
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state["history"][-8:]
