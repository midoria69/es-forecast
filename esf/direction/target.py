"""Cible de direction : le prix de sortie est-il strictement plus haut (1) ou plus bas (0) que la référence ?

Égalité exacte : créneau exclu (NaN), jamais compté comme succès ni comme échec.

PRIX DE RÉFÉRENCE
  * Prix saisi sur le site (data/user_ref_prices.csv) : source « saisi ».
  * Historique : dernière cotation connue avant le début du créneau. L'historique de base est en barres
    d'une heure ; la clôture de la barre qui se termine à t0 est le dernier prix échangé avant t0, donc
    identique à la dernière clôture 5 min avant t0 (source « 1h = 5 min »). Un prix saisi à la main peut
    différer de quelques ticks : c'est la seule différence entre l'historique et l'usage réel.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

TIE_EPS = 1e-9   # tolérance relative pour l'égalité (prix ES : multiples de 0,25)


def direction_target(ref: float, exit_: float):
    """1 si sortie > référence, 0 si sortie < référence, None si égalité ou donnée manquante."""
    if ref is None or exit_ is None or not np.isfinite(ref) or not np.isfinite(exit_):
        return None
    if abs(exit_ - ref) <= TIE_EPS * abs(ref):
        return None
    return 1 if exit_ > ref else 0


def add_targets(ds: pd.DataFrame) -> pd.DataFrame:
    """Colonnes d_ref, d_exit, d_target (NaN si égalité) et d_move (sortie - référence, en points)."""
    out = pd.DataFrame(index=ds.index)
    ref = ds["entry"].astype(float)
    exit_ = ref * (1 + ds["y_ret"].astype(float))
    out["d_ref"], out["d_exit"] = ref, exit_
    out["d_move"] = exit_ - ref
    out["d_target"] = [direction_target(r, e) for r, e in zip(ref, exit_)]
    out["d_target"] = out["d_target"].astype(float)
    out["d_ref_source"] = "1h = 5 min"
    return out


def success(decision, target) -> str:
    """'succès' / 'échec' / 'exclu' (égalité ou résultat inconnu) / 'sans signal'."""
    if decision is None or (isinstance(decision, float) and np.isnan(decision)):
        return "sans signal"
    if target is None or (isinstance(target, float) and np.isnan(target)):
        return "exclu"
    return "succès" if int(decision) == int(target) else "échec"
