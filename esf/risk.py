"""Gestion du risque : gabarit de position, plan de trade, simulation de la règle 2 pour 1.

Règles de l'utilisateur (modifiables dans RiskConfig) :
- au plus 1 contrat par créneau, 2 contrats par jour ;
- stop loss et take profit posés à l'entrée, rapport gain/risque de 2 pour 1 ;
- perte maximale de 1 000 $ par jour, soit 500 $ par transaction (2 par jour).

Mathématique à garder en tête : sans avantage directionnel, un 2 pour 1 gagne environ une fois
sur trois avant coûts. Après coûts, le taux de réussite nécessaire est plus élevé que 33 %.
C'est pourquoi un plan « TRADE » n'est émis que si la direction a prouvé son avantage.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from .config import WINDOWS


@dataclass(frozen=True)
class RiskConfig:
    max_contracts_window: int = 1
    max_contracts_day: int = 2
    max_daily_loss_usd: float = 1000.0
    rr: float = 2.0
    point_value: float = 50.0       # ES : 50 $ par point
    tick: float = 0.25
    cost_pts: float = 0.75          # glissement + commissions, aller-retour, en points
    stop_range_frac: float = 0.30   # stop = 30 % de l'amplitude haut-bas attendue...
    min_stop_pts: float = 3.0
    edge_threshold: float = 0.03    # écart minimal |p - 0,5| pour agir

    @property
    def max_loss_trade_usd(self) -> float:
        return self.max_daily_loss_usd / self.max_contracts_day

    @property
    def max_stop_pts(self) -> float:   # ...plafonné : stop + coûts <= perte maximale par transaction
        return self.max_loss_trade_usd / self.point_value / self.max_contracts_window - self.cost_pts


def _tick(x: float, tick: float) -> float:
    return round(x / tick) * tick


def stop_points(expected_range_pts: float, cfg: RiskConfig) -> float:
    s = cfg.stop_range_frac * expected_range_pts
    return _tick(min(max(s, cfg.min_stop_pts), cfg.max_stop_pts), cfg.tick)


def breakeven_win_rate(stop: float, cfg: RiskConfig) -> float:
    """Taux de réussite minimal pour une espérance nulle, coûts inclus."""
    return float((stop + cfg.cost_pts) / ((cfg.rr + 1) * stop))


def build_plan(price: float, p_up: float, expected_range_pts: float, q10_pts: float, q90_pts: float,
               reliable: bool, cfg: RiskConfig, passage: dict | None = None) -> dict:
    """`passage` (voir passage.plan_levels) apporte le stop optimisé et l'espérance simulée ;
    sans lui, le stop vaut une fraction de l'amplitude attendue."""
    s = float(passage["stop"]) if passage else stop_points(expected_range_pts, cfg)
    tp = _tick(cfg.rr * s, cfg.tick)
    edge = abs(p_up - 0.5)
    side = "long" if p_up >= 0.5 else "short"
    if not reliable:
        action, reason = "NO_TRADE", "Aucun avantage directionnel démontré : pas de position sur ce créneau."
    elif edge < cfg.edge_threshold:
        action, reason = "NO_TRADE", f"Écart de probabilité trop faible ({edge * 100:.1f} points sur 3 requis)."
    elif passage and passage["ev_pts"] <= 0:
        action = "NO_TRADE"
        reason = (f"Espérance nette estimée négative ({passage['ev_pts']:+.2f} pt par transaction, "
                  f"{passage['p_tp'] * 100:.0f} % de chances de toucher l'objectif contre "
                  f"{breakeven_win_rate(s, cfg) * 100:.0f} % nécessaires) : pas de trade.")
    else:
        action, reason = "TRADE", f"Signal {'haussier' if side == 'long' else 'baissier'} validé hors-échantillon."
    reach = tp / max(q90_pts if side == "long" else -q10_pts, 1e-9)
    return {
        "action": action, "reason": reason, "side": side, "contracts": cfg.max_contracts_window,
        "stop_pts": s, "tp_pts": tp,
        "risk_usd": s * cfg.point_value * cfg.max_contracts_window,
        "reward_usd": tp * cfg.point_value * cfg.max_contracts_window,
        "cost_usd": cfg.cost_pts * cfg.point_value * cfg.max_contracts_window,
        "breakeven_win_rate": breakeven_win_rate(s, cfg),
        "tp_vs_band": float(reach),   # > 1 : la cible est au-delà de la fourchette à 80 %
        "passage": passage,
        "template": {
            "long": {"stop": price - s, "tp": price + tp},
            "short": {"stop": price + s, "tp": price - tp},
        },
        "entry": price,
    }


def simulate(ds: pd.DataFrame, pred: pd.DataFrame, es: pd.DataFrame, cfg: RiskConfig,
             ev_filter: bool = False, sigma_scale: float = 1.0) -> dict:
    """Rejoue la règle sur les créneaux hors-échantillon, barre par barre.
    Si le stop et la cible tombent dans la même barre, le stop est supposé touché en premier."""
    d = ds.loc[pred.index]
    day_n: dict = {}
    day_pnl: dict = {}
    rows = []
    for t0 in d.index:
        edge = float(pred.at[t0, "p_up"]) - 0.5
        if abs(edge) < cfg.edge_threshold:
            continue
        day = t0.normalize()
        if day_n.get(day, 0) >= cfg.max_contracts_day or day_pnl.get(day, 0.0) <= -cfg.max_daily_loss_usd:
            continue
        r = d.loc[t0]
        entry = float(r["entry"])
        s = stop_points(float(pred.at[t0, "range"]) * entry, cfg)
        if ev_filter:   # même règle que le plan publié : l'espérance simulée doit être positive
            from . import passage as ps
            pl = ps.plan_levels(entry, float(pred.at[t0, "p_up"]), True, float(pred.at[t0, "range"]) * entry,
                                sigma_scale, cfg, s, n_paths=1500)
            if pl["ev_pts"] <= 0:
                continue
            s = pl["stop"]
        tp = _tick(cfg.rr * s, cfg.tick)
        side = 1 if edge > 0 else -1
        w = es.iloc[es.index.searchsorted(t0): es.index.searchsorted(r["t_end"])]
        if len(w) == 0:
            continue
        kind, gross = "temps", side * (float(w["close"].iloc[-1]) - entry)
        for hi, lo in zip(w["high"].to_numpy(), w["low"].to_numpy()):
            stop_hit = lo <= entry - s if side == 1 else hi >= entry + s
            tp_hit = hi >= entry + tp if side == 1 else lo <= entry - tp
            if stop_hit:
                kind, gross = "stop", -s
                break
            if tp_hit:
                kind, gross = "cible", tp
                break
        net = gross - cfg.cost_pts
        usd = net * cfg.point_value * cfg.max_contracts_window
        day_n[day] = day_n.get(day, 0) + 1
        day_pnl[day] = day_pnl.get(day, 0.0) + usd
        rows.append({"t": t0, "net_pts": net, "usd": usd, "kind": kind, "stop": s,
                     "be": breakeven_win_rate(s, cfg)})
    out = {"config": asdict(cfg), "n_trades": len(rows)}
    if not rows:
        out.update({"equity": [], "note": ("aucun créneau n'a une espérance simulée positive" if ev_filter
                                           else "aucun créneau au-dessus du seuil de signal")})
        return out
    df = pd.DataFrame(rows).set_index("t")
    eq = df["usd"].cumsum()
    n = len(df)
    sd = df["net_pts"].std(ddof=1)
    wins, losses = df.loc[df["usd"] > 0, "usd"].sum(), -df.loc[df["usd"] < 0, "usd"].sum()
    step = max(1, n // 200)
    out.update({
        "win_rate": float((df["usd"] > 0).mean()),
        "breakeven_win_rate": float(df["be"].mean()),
        "mean_net_pts": float(df["net_pts"].mean()),
        "total_usd": float(df["usd"].sum()),
        "max_drawdown_usd": float((eq - eq.cummax()).min()),
        "worst_day_usd": float(pd.Series(day_pnl).min()),
        "t_stat": float(df["net_pts"].mean() / sd * np.sqrt(n)) if n > 2 and sd > 0 else 0.0,
        "profit_factor": float(wins / losses) if losses > 0 else None,
        "exits": {k: float((df["kind"] == k).mean()) for k in ("cible", "stop", "temps")},
        "days_cap_hit": int(sum(v <= -cfg.max_daily_loss_usd for v in day_pnl.values())),
        "equity": [{"t": t.isoformat(), "usd": float(v)} for t, v in eq.iloc[::step].items()],
    })
    return out
