"""Import de barres ES depuis un CSV (export Tradovate, Databento ou autre) + contrôle de qualité.

FORMAT ATTENDU (une ligne par barre, séparateur « , » ou « ; », première ligne = noms de colonnes) :
    timestamp, open, high, low, close, volume
  * timestamp : date-heure ISO (« 2026-03-02 14:30:00 »), ou séparée en colonnes date + time.
    Alias acceptés : datetime, time, date, ts_event, ts, timestamp.
    Sans fuseau, l'heure est lue dans le fuseau donné par --tz (défaut UTC) : à vérifier sur votre export.
  * prix en POINTS ES (ex. 6012.25), pas en entiers Databento à 1e-9 : divisez avant l'import.
  * pas de temps : 1 min ou 5 min (les barres 1 min sont agrégées en 5 min) ; l'heure est celle du DÉBUT de la barre.
Contrôles (rapport JSON, rien n'est corrigé en silence) : doublons (supprimés), valeurs non numériques ou
prix <= 0 (lignes écartées), high < low, trous (jours ouvrés sans aucune barre ; trous > 1 h en séance),
sauts de prix > 1,5 % entre barres consécutives (suspicion de roulement de contrat : signalés, NON ajustés).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import TZ

ALIASES = {"timestamp": ["timestamp", "datetime", "ts_event", "ts", "date_time", "time", "date"],
           "open": ["open", "o"], "high": ["high", "h"], "low": ["low", "l"],
           "close": ["close", "c", "last"], "volume": ["volume", "vol", "v"]}
JUMP = 0.015


def _find(cols, key):
    low = {c.lower().strip(): c for c in cols}
    for a in ALIASES[key]:
        if a in low:
            return low[a]
    return None


def read_bars(path, tz: str = "UTC") -> tuple[pd.DataFrame, dict]:
    raw = pd.read_csv(path, sep=None, engine="python")
    cols = {k: _find(raw.columns, k) for k in ALIASES}
    low = {c.lower().strip(): c for c in raw.columns}
    if "date" in low and "time" in low:
        raw["__ts"] = raw[low["date"]].astype(str) + " " + raw[low["time"]].astype(str)
        cols["timestamp"] = "__ts"
    missing = [k for k, v in cols.items() if v is None]
    if missing:
        raise ValueError(f"colonnes manquantes : {missing}. Colonnes lues : {list(raw.columns)}")
    df = pd.DataFrame({k: raw[v] for k, v in cols.items()})
    rep = {"rows_read": int(len(df))}
    ts = pd.to_datetime(df["timestamp"], errors="coerce", utc=False)
    if ts.dt.tz is None:
        ts = ts.dt.tz_localize(tz, ambiguous="NaT", nonexistent="NaT")
    df.index = ts.dt.tz_convert(TZ)
    df = df.drop(columns="timestamp")
    bad_ts = int(df.index.isna().sum())
    df = df[~df.index.isna()]
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    bad_num = df[["open", "high", "low", "close"]].isna().any(axis=1) | (df[["open", "high", "low", "close"]] <= 0).any(axis=1)
    rep["bad_timestamps_dropped"] = bad_ts
    rep["bad_values_dropped"] = int(bad_num.sum())
    df = df[~bad_num]
    df["volume"] = df["volume"].fillna(0.0)
    dup = int(df.index.duplicated().sum())
    rep["duplicates_dropped"] = dup
    df = df[~df.index.duplicated(keep="last")].sort_index()
    rep["high_below_low"] = int((df["high"] < df["low"]).sum())
    return df, rep


def to_5m(df: pd.DataFrame) -> pd.DataFrame:
    if len(df) < 3:
        return df
    step = df.index.to_series().diff().dropna().median()
    if step >= pd.Timedelta(minutes=5):
        return df
    r = df.resample("5min", label="left", closed="left")
    out = pd.DataFrame({"open": r["open"].first(), "high": r["high"].max(), "low": r["low"].min(),
                        "close": r["close"].last(), "volume": r["volume"].sum()}).dropna(subset=["close"])
    return out


def quality(df5: pd.DataFrame) -> dict:
    q = {"bars": int(len(df5)), "start": None, "end": None, "missing_days": [], "long_gaps": [], "price_jumps": []}
    if len(df5) == 0:
        return q
    q["start"], q["end"] = df5.index[0].isoformat(), df5.index[-1].isoformat()
    days = pd.bdate_range(df5.index[0].normalize().tz_localize(None), df5.index[-1].normalize().tz_localize(None))
    have = set(df5.index.tz_localize(None).normalize())
    q["missing_days"] = [str(d.date()) for d in days if d not in have][:200]
    gap = df5.index.to_series().diff()
    big = gap[(gap > pd.Timedelta(hours=1)) & (gap < pd.Timedelta(hours=8))]       # hors fermetures nocturnes et week-ends
    q["long_gaps"] = [{"at": t.isoformat(), "hours": round(g.total_seconds() / 3600, 2)} for t, g in big.items()][:100]
    ret = df5["close"].pct_change().abs()
    jumps = ret[ret > JUMP]
    q["price_jumps"] = [{"at": t.isoformat(), "pct": round(float(v) * 100, 2)} for t, v in jumps.items()][:100]
    return q


def import_csv(path, out_path="data/imported/es_5m.csv.gz", report_path="data/imported/report.json",
               tz: str = "UTC") -> dict:
    """Lit, contrôle, agrège en 5 min et FUSIONNE avec l'import précédent (les barres du nouvel import gagnent)."""
    df, rep = read_bars(path, tz)
    df5 = to_5m(df)
    out = Path(out_path)
    if out.exists():
        old = load_imported(out)
        if old is not None:
            df5 = pd.concat([old[~old.index.isin(df5.index)], df5]).sort_index()
    out.parent.mkdir(parents=True, exist_ok=True)
    df5.to_csv(out, compression="gzip" if str(out).endswith(".gz") else None)
    rep.update(quality(df5))
    rep["file"] = str(path)
    rep["warnings"] = []
    if rep["duplicates_dropped"]:
        rep["warnings"].append(f"{rep['duplicates_dropped']} doublons supprimés")
    if rep["price_jumps"]:
        rep["warnings"].append(f"{len(rep['price_jumps'])} sauts de prix > {JUMP:.1%} : vérifier les roulements de contrat (non ajustés)")
    if rep["missing_days"]:
        rep["warnings"].append(f"{len(rep['missing_days'])} jours ouvrés sans aucune barre")
    Path(report_path).write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    return rep


def load_imported(path="data/imported/es_5m.csv.gz") -> pd.DataFrame | None:
    p = Path(path)
    if not p.exists():
        return None
    try:
        d = pd.read_csv(p, index_col=0)
        d.index = pd.to_datetime(d.index, utc=True).tz_convert(TZ)
        return d[["open", "high", "low", "close", "volume"]].sort_index()
    except Exception:
        return None


def merge_bars(primary: pd.DataFrame | None, imported: pd.DataFrame | None) -> pd.DataFrame | None:
    """Barres 5 min du pipeline en priorité ; l'import comble le reste."""
    if imported is None or len(imported) == 0:
        return primary
    if primary is None or len(primary) == 0:
        return imported
    extra = imported[~imported.index.isin(primary.index)]
    return pd.concat([extra, primary]).sort_index()
