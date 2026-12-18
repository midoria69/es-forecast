"""Vote à la majorité des modèles retenus."""
from __future__ import annotations

import math

NO_SIGNAL = "Pas de signal"


def decision(p) -> int | None:
    """1 si p >= 0,5 sinon 0 ; None si le modèle ne vote pas."""
    if p is None or (isinstance(p, float) and math.isnan(p)):
        return None
    return 1 if p >= 0.5 else 0


def vote(probs: dict, retained) -> dict:
    """probs : {modèle: p(hausse) ou None}. retained : ensemble des modèles qui ont passé les critères.

    Retourne {'verdict': 'haussier' | 'baissier' | 'Pas de signal', 'decision': 1 | 0 | None,
              'up': n, 'down': n, 'voters': [...], 'reason': str}."""
    voters = [k for k in sorted(retained) if decision(probs.get(k)) is not None]
    if not voters:
        return {"verdict": NO_SIGNAL, "decision": None, "up": 0, "down": 0, "voters": [],
                "reason": "aucun modèle retenu : aucun n'a franchi tous les critères hors-échantillon"}
    up = sum(decision(probs[k]) == 1 for k in voters)
    down = len(voters) - up
    if up == down:
        return {"verdict": NO_SIGNAL, "decision": None, "up": up, "down": down, "voters": voters,
                "reason": f"égalité {up}-{down} entre modèles retenus"}
    d = 1 if up > down else 0
    return {"verdict": "haussier" if d else "baissier", "decision": d, "up": up, "down": down,
            "voters": voters, "reason": f"majorité {max(up, down)} contre {min(up, down)}"}
