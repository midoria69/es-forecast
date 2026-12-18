"""Journal data/direction_log.csv : une ligne par créneau.

Une ligne est écrite AVANT le créneau. Une fois le créneau commencé, les prévisions de la ligne ne sont
plus jamais modifiées (on ne réécrit pas le passé) ; seuls le résultat et le journal de trades sont ajoutés.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..config import TZ, WINDOWS
from ..features import at_hour
from . import config as C
from .target import direction_target, success
from .vote import decision

BASE = ["date", "window", "t0", "ref_price", "ref_source", "model_version"]
PROB = [f"p_{k}" for k in C.MODEL_IDS]
DEC = [f"d_{k}" for k in C.MODEL_IDS]
VERD = [f"v_{k}" for k in C.MODEL_IDS]
FORE = ["retained", "vote", "vote_decision"]
RES = ["exit_price", "result"]
TRADE = ["trade_side", "trade_entry_time", "trade_entry", "trade_exit_time", "trade_exit",
         "trade_contracts", "trade_net_usd", "trade_success"]
COLUMNS = BASE + PROB + DEC + FORE + RES + VERD + ["v_vote"] + TRADE
TEXT = {"date", "window", "t0", "ref_source", "model_version", "retained", "vote", "result",
        "v_vote", "trade_side", "trade_entry_time", "trade_exit_time", "trade_success"} | set(VERD)


def _typed(df: pd.DataFrame) -> pd.DataFrame:
    """Colonnes texte en type « object » (une colonne vide lue comme nombres refuserait du texte)."""
    df = df.copy()
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = None
        if c in TEXT:
            df[c] = df[c].astype(object)
    return df


def load(path) -> pd.DataFrame:
    try:
        df = pd.read_csv(path, dtype={c: str for c in TEXT})
    except (FileNotFoundError, pd.errors.EmptyDataError):
        df = pd.DataFrame(columns=COLUMNS)
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = pd.Series(dtype=object if c in TEXT else float)
    return df[COLUMNS]


def save(df: pd.DataFrame, path) -> None:
    from pathlib import Path
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    df[COLUMNS].to_csv(path, index=False)


def make_row(win_id: str, t0: pd.Timestamp, ref: float, ref_source: str, probs: dict, retained, vote_res: dict,
             version: str) -> dict:
    row = {"date": str(pd.Timestamp(t0).date()), "window": win_id, "t0": pd.Timestamp(t0).isoformat(),
           "ref_price": float(ref), "ref_source": ref_source, "model_version": version,
           "retained": ",".join(sorted(retained)), "vote": vote_res["verdict"],
           "vote_decision": vote_res["decision"]}
    for k in C.MODEL_IDS:
        p = probs.get(k)
        row[f"p_{k}"] = None if p is None or not np.isfinite(p) else float(p)
        d = decision(p)
        row[f"d_{k}"] = d
    return row


def upsert(df: pd.DataFrame, rows: list[dict], now: pd.Timestamp) -> pd.DataFrame:
    """Ajoute ou remplace les prévisions des créneaux À VENIR ; une ligne dont le créneau a commencé est conservée telle quelle."""
    df = df.copy()
    for r in rows:
        m = (df["t0"] == r["t0"])
        if m.any():
            if now >= pd.Timestamp(r["t0"]):
                continue
            df = df[~m]
        df = pd.concat([df, pd.DataFrame([r])], ignore_index=True)
    return df.sort_values("t0").reset_index(drop=True)


def resolve(df: pd.DataFrame, es: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """Renseigne prix de sortie, résultat et verdict de chaque modèle pour les créneaux terminés."""
    df = _typed(df)
    for i, r in df.iterrows():
        if pd.notna(r["exit_price"]) or r["window"] not in WINDOWS:
            continue
        t0 = pd.Timestamp(r["t0"])
        t1 = at_hour(t0, C.EXIT_HOUR[r["window"]])
        if now < t1:
            continue
        k = es.index.searchsorted(t1 - pd.Timedelta(hours=1))
        if k >= len(es) or es.index[k] != t1 - pd.Timedelta(hours=1):
            continue                                   # barre de sortie absente : on ne devine pas
        ex = float(es["close"].iloc[k])
        tgt = direction_target(float(r["ref_price"]), ex)
        df.at[i, "exit_price"] = ex
        df.at[i, "result"] = "hausse" if tgt == 1 else "baisse" if tgt == 0 else "égalité (exclu)"
        for m in C.MODEL_IDS:
            d = r[f"d_{m}"]
            df.at[i, f"v_{m}"] = success(None if pd.isna(d) else int(d), tgt)
        vd = r["vote_decision"]
        df.at[i, "v_vote"] = success(None if pd.isna(vd) else int(vd), tgt)
    return df


def merge_trades(df: pd.DataFrame, trades: dict) -> pd.DataFrame:
    """Recopie le premier trade saisi de chaque créneau dans le journal (information, sans effet sur les modèles)."""
    df = _typed(df)
    for t in trades.get("rows", []):
        m = (df["date"] == str(t["date"])) & (df["window"] == t["window"])
        if not m.any():
            continue
        i = df.index[m][0]
        for a, b in (("trade_side", "side"), ("trade_entry_time", "entry_time"), ("trade_entry", "entry_price"),
                     ("trade_exit_time", "exit_time"), ("trade_exit", "exit_price"),
                     ("trade_contracts", "contracts"), ("trade_net_usd", "net_usd")):
            df.at[i, a] = t[b]
        df.at[i, "trade_success"] = "oui" if t["success"] else "non"
    return df


def live_evidence(df: pd.DataFrame) -> pd.DataFrame:
    """Créneaux archivés avant leur déroulement ET résolus : probabilités, cible, mouvement en points."""
    d = df[df["exit_price"].notna()].copy()
    if d.empty:
        return pd.DataFrame(columns=PROB + ["y", "move"])
    d["y"] = [direction_target(r, e) for r, e in zip(d["ref_price"], d["exit_price"])]
    d["move"] = d["exit_price"] - d["ref_price"]
    d = d[d["y"].notna()]
    d.index = pd.DatetimeIndex([pd.Timestamp(t) for t in d["t0"]])
    out = d[PROB + ["y", "move"]].copy()
    out.columns = [c.replace("p_", "") if c.startswith("p_") else c for c in out.columns]
    return out
