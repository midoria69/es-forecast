"""Apprentissage : réentraînement conditionnel, conservation de la version précédente, retour arrière.

État dans data/model_state.json, clé « direction » (comme les autres modèles du projet).
Les modèles appris sont sauvegardés dans un dossier (current/ et previous/) pour pouvoir revenir en arrière.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import joblib
import pandas as pd

from ..champion import load_state, save_state
from . import config as C
from .models import fit_all


def should_retrain(state: dict, n_history: int) -> tuple[bool, str]:
    """Réentraîner seulement au-delà de RETRAIN_MIN_HISTORY créneaux, puis tous les RETRAIN_EVERY nouveaux créneaux."""
    if n_history < C.RETRAIN_MIN_HISTORY:
        return False, (f"{n_history} créneaux d'historique : il en faut plus de {C.RETRAIN_MIN_HISTORY} "
                       f"avant d'apprendre un modèle")
    last = state.get("n_train")
    if not last:
        return True, "premier entraînement"
    new = n_history - int(last)
    if new >= C.RETRAIN_EVERY:
        return True, f"{new} nouveaux créneaux depuis le dernier entraînement (seuil {C.RETRAIN_EVERY})"
    return False, f"{new} nouveaux créneaux depuis le dernier entraînement (seuil {C.RETRAIN_EVERY})"


def _dump(models: dict, folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    joblib.dump(models, folder / "models.joblib")


def load_models(models_dir) -> dict | None:
    f = Path(models_dir) / "current" / "models.joblib"
    try:
        return joblib.load(f) if f.exists() else None
    except Exception:          # version de scikit-learn différente, fichier abîmé : on ré-entraîne
        return None


def train_and_save(X: pd.DataFrame, y, models_dir, state_path, now: pd.Timestamp, n_history: int, reason: str) -> dict:
    """Entraîne les 4 modèles, déplace current -> previous, écrit le nouvel état."""
    models = fit_all(X, y)
    if models_dir:
        base = Path(models_dir)
        cur, prev = base / "current", base / "previous"
        if cur.exists():
            if prev.exists():
                shutil.rmtree(prev)
            shutil.move(str(cur), str(prev))
        _dump(models, cur)
    if state_path:
        st = load_state(state_path)
        d = st.get("direction", {"history": []})
        d["history"] = (d.get("history", []) + [{"trained_at": now.isoformat(), "n_train": int(n_history),
                                                  "reason": reason}])[-20:]
        d.update({"n_train": int(n_history), "trained_at": now.isoformat(), "version": int(d.get("version", 0)) + 1})
        st["direction"] = d
        save_state(state_path, st)
    return models


def rollback(models_dir, state_path) -> str:
    """Revient à la version précédente des modèles (previous -> current). Renvoie un message."""
    base = Path(models_dir)
    cur, prev = base / "current", base / "previous"
    if not prev.exists():
        return "aucune version précédente conservée : rien à restaurer"
    spare = base / "rolled_back"
    if spare.exists():
        shutil.rmtree(spare)
    if cur.exists():
        shutil.move(str(cur), str(spare))
    shutil.move(str(prev), str(cur))
    if state_path:
        st = load_state(state_path)
        d = st.get("direction", {"history": []})
        d["history"] = d.get("history", []) + [{"trained_at": pd.Timestamp.now(tz="UTC").isoformat(),
                                                  "reason": "retour arrière manuel"}]
        d["n_train"] = None      # force un nouvel entraînement au prochain calcul seulement si l'utilisateur le souhaite
        d["rolled_back"] = True
        st["direction"] = d
        save_state(state_path, st)
    return "version précédente restaurée"
