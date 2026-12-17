"""Amélioration continue sans régression : champion en place, challengers, bascule avec marge.

Principe : à chaque calcul, plusieurs candidats sont évalués sur les MÊMES créneaux hors-échantillon
(validation walk-forward purgée). Le champion en place n'est remplacé que si un challenger
  1. fait mieux d'au moins `margin` (1 % par défaut) sur la mesure globale, ET
  2. fait mieux sur au moins `min_win_frac` des blocs de validation (pas seulement en moyenne).
Sinon le champion reste. Quand l'historique grandit, de nouveaux candidats peuvent donc passer, mais
jamais une régression mesurée. L'état et les scores sont conservés dans data/model_state.json.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd


def load_state(path) -> dict:
    p = Path(path) if path else None
    if p and p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {"active": None, "history": []}


def save_state(path, state: dict) -> None:
    if not path:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def pick(scores: dict[str, float], folds: dict[str, np.ndarray], champion: str | None, default: str,
         margin: float = 0.01, min_win_frac: float = 0.6) -> tuple[str, str]:
    """Retourne (candidat retenu, explication). `scores` : erreur globale (plus bas = mieux) ;
    `folds` : erreur par bloc de validation, même longueur pour tous les candidats."""
    cands = [c for c, v in scores.items() if v is not None and np.isfinite(v)]
    if not cands:
        return default, "aucun candidat évaluable : valeur par défaut"
    champ = champion if champion in cands else (default if default in cands else cands[0])
    best = min(cands, key=lambda c: scores[c])
    if best == champ:
        return champ, f"{champ} reste le meilleur ({scores[champ]:.1f})"
    gain = scores[best] / scores[champ] - 1
    fb, fc = np.asarray(folds.get(best, [])), np.asarray(folds.get(champ, []))
    if len(fb) == 0 or len(fb) != len(fc):
        wins, n = 0, 0
    else:
        wins, n = int((fb < fc).sum()), len(fb)
    need = int(np.ceil(min_win_frac * n)) if n else 0
    if gain <= -margin and n and wins >= need:
        return best, f"{best} remplace {champ} : {gain * 100:+.1f} % d'erreur, meilleur sur {wins}/{n} blocs"
    return champ, (f"{champ} conservé : {best} fait {gain * 100:+.1f} % mais "
                   + (f"seulement {wins}/{n} blocs gagnés" if gain <= -margin else f"sous la marge de {margin * 100:.0f} %"))


def record(path, key: str, active: str, why: str, scores: dict, now: pd.Timestamp | None) -> list[dict]:
    """Enregistre l'état d'une famille de candidats ; l'historique ne grossit qu'en cas de changement."""
    if not path:
        return []
    state = load_state(path)
    sec = state.setdefault(key, {"active": None, "history": []})
    if sec.get("active") != active:
        sec["history"].append({"at": (now or pd.Timestamp.now(tz="Europe/Paris")).isoformat(),
                               "from": sec.get("active"), "to": active, "reason": why, "scores": scores})
        sec["active"] = active
        save_state(path, state)
    return sec["history"][-8:]


def current(path, key: str) -> str | None:
    return load_state(path).get(key, {}).get("active") if path else None
