"""Calendrier des événements qui font bouger l'ES.

Trois couches, de la plus fiable à la plus approximative :
1. Yahoo Finance (`yf.Calendars`, gratuit) : événements à venir, récupérés à chaque lancement
   puis accumulés dans `data/calendar_cache.csv` : l'historique réel grandit tout seul.
2. Règles : FOMC (dates publiées par la Fed), emploi mensuel (règle de la semaine de référence du
   BLS), inscriptions hebdomadaires au chômage. Elles donnent un historique d'entraînement sans
   aucun fichier. Approximation : les décalages dus aux jours fériés ne sont pas modélisés.
3. Votre fichier `macro.csv` (colonne `datetime`, heure de Paris), qui complète le tout.

Les heures sont publiées à l'heure de New York puis converties en heure de Paris : le décalage
saisonnier entre les deux villes est donc géré correctement.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd

from .config import TZ
from .health import Health

NY = "America/New_York"

# Décisions du FOMC (second jour de réunion, 14h00 New York). 2027 : dates provisoires de la Fed.
FOMC_DECISIONS = [
    "2024-01-31", "2024-03-20", "2024-05-01", "2024-06-12", "2024-07-31", "2024-09-18",
    "2024-11-07", "2024-12-18",
    "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18", "2025-07-30", "2025-09-17",
    "2025-10-29", "2025-12-10",
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16",
    "2026-10-28", "2026-12-09",
    "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15",
    "2027-10-27", "2027-11-17",
]
FOMC_DAYS = {pd.Timestamp(d).date() for d in FOMC_DECISIONS}

HIGH_KW = ("nonfarm", "non-farm", "payroll", "cpi", "consumer price", "pce", "fomc", "fed interest",
           "federal funds", "powell", "gdp", "ppi", "producer price", "retail sales",
           "unemployment rate", "ism ", "jolts", "adp")
MED_KW = ("jobless", "claims", "consumer confidence", "michigan", "housing", "durable",
          "industrial production", "philadelphia", "empire state", "treasury", "auction")

EVENT_COLUMNS = ["time", "name", "impact", "source"]


def classify(name: str) -> str:
    n = str(name).lower()
    if any(k in n for k in HIGH_KW):
        return "high"
    if any(k in n for k in MED_KW):
        return "medium"
    return "low"


def _ny(day: dt.date, hh: int, mm: int) -> pd.Timestamp:
    return pd.Timestamp(year=day.year, month=day.month, day=day.day, hour=hh, minute=mm,
                        tz=NY).tz_convert(TZ)


def nfp_release_day(year: int, month: int) -> dt.date:
    """Publication de l'emploi pour le mois `month` : 3e vendredi après la fin de la semaine
    (dimanche-samedi) qui contient le 12 du mois (règle du BLS, sans les exceptions de jours fériés)."""
    d12 = dt.date(year, month, 12)
    sat = d12 + dt.timedelta(days=(5 - d12.weekday()) % 7)
    day = sat + dt.timedelta(days=20)
    if (day.month, day.day) in {(1, 1), (7, 4), (12, 25)}:  # jour férié : décalé d'une semaine
        day += dt.timedelta(days=7)
    return day


def rule_events(start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    s, e = start.tz_convert(TZ) - pd.Timedelta(days=2), end.tz_convert(TZ) + pd.Timedelta(days=2)
    rows = []
    for y in range(s.year, e.year + 1):
        for m in range(1, 13):
            d = nfp_release_day(y, m)
            rows.append((_ny(d, 8, 30), "Emploi non agricole (NFP)", "high", "règle"))
    for d in FOMC_DECISIONS:
        rows.append((_ny(pd.Timestamp(d).date(), 14, 0), "Décision du FOMC", "high", "règle"))
    day = s.normalize().tz_localize(None)
    while day <= e.tz_localize(None):
        if day.dayofweek == 3:  # jeudi : inscriptions au chômage, 8h30 New York
            rows.append((_ny(day.date(), 8, 30), "Inscriptions hebdomadaires au chômage",
                         "medium", "règle"))
        day += pd.Timedelta(days=1)
    df = pd.DataFrame(rows, columns=EVENT_COLUMNS)
    return df[(df["time"] >= s) & (df["time"] <= e)].reset_index(drop=True)


def _pick(cols, *needles):
    for n in needles:
        for c in cols:
            if n in c.lower():
                return c
    return None


def parse_yahoo_calendar(df: pd.DataFrame) -> pd.DataFrame:
    """Normalise la sortie de `yf.Calendars.get_economic_events_calendar` (colonnes tolérantes)."""
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=EVENT_COLUMNS)
    d = df.reset_index()
    cols = list(d.columns)
    c_name = _pick(cols, "event name", "event", "name", "title")
    c_time = _pick(cols, "event time", "datetime", "time", "date")
    c_reg = _pick(cols, "region", "country")
    if c_name is None or c_time is None:
        return pd.DataFrame(columns=EVENT_COLUMNS)
    t = pd.to_datetime(d[c_time], utc=True, errors="coerce")
    out = pd.DataFrame({"time": t, "name": d[c_name].astype(str)})
    if c_reg is not None:
        reg = d[c_reg].astype(str).str.upper()
        out = out[reg.isin(["US", "USA", "UNITED STATES"]).to_numpy()]
    out = out.dropna(subset=["time"])
    out["time"] = pd.DatetimeIndex(out["time"]).tz_convert(TZ)
    out["impact"] = out["name"].map(classify)
    out["source"] = "yahoo"
    return out[EVENT_COLUMNS].reset_index(drop=True)


def fetch_yahoo_calendar(start: pd.Timestamp, end: pd.Timestamp, calendars_cls=None) -> pd.DataFrame:
    if calendars_cls is None:
        import yfinance as yf
        calendars_cls = yf.Calendars
    cal = calendars_cls(start.date().isoformat(), end.date().isoformat())
    return parse_yahoo_calendar(cal.get_economic_events_calendar(limit=100))


def _read_cache(path) -> pd.DataFrame:
    p = Path(path) if path else None
    if p is None or not p.exists():
        return pd.DataFrame(columns=EVENT_COLUMNS)
    try:
        d = pd.read_csv(p)
        d["time"] = pd.DatetimeIndex(pd.to_datetime(d["time"], utc=True)).tz_convert(TZ)
        return d[EVENT_COLUMNS]
    except Exception:  # noqa: BLE001 - un cache abîmé ne doit rien bloquer
        return pd.DataFrame(columns=EVENT_COLUMNS)


def _write_cache(path, df: pd.DataFrame) -> None:
    if not path:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(p, index=False)


def load_user_macro(path="macro.csv") -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=EVENT_COLUMNS)
    raw = pd.read_csv(p)
    t = pd.to_datetime(raw["datetime"], utc=False, errors="coerce")
    if t.dt.tz is None:
        t = t.dt.tz_localize(TZ, ambiguous="NaT", nonexistent="NaT")
    names = raw["label"].astype(str) if "label" in raw.columns else pd.Series("Publication macro", index=raw.index)
    out = pd.DataFrame({"time": t, "name": names})
    out = out.dropna(subset=["time"])
    out["time"] = pd.DatetimeIndex(out["time"]).tz_convert(TZ)
    out["impact"] = out["name"].map(lambda n: "high" if classify(n) == "high" else "medium")
    out["source"] = "fichier"
    return out[EVENT_COLUMNS].reset_index(drop=True)


def build_events(start: pd.Timestamp, end: pd.Timestamp, cache_path="data/calendar_cache.csv",
                 macro_path="macro.csv", fetcher=None, health: Health | None = None,
                 live: bool = True) -> pd.DataFrame:
    """Rassemble les événements. `fetcher(start, end)` peut être remplacé dans les tests."""
    health = health or Health()
    cache = _read_cache(cache_path)
    fetched = pd.DataFrame(columns=EVENT_COLUMNS)
    if live:
        f = fetcher or fetch_yahoo_calendar
        try:
            fetched = f(pd.Timestamp.now(tz=TZ).normalize(),
                        pd.Timestamp.now(tz=TZ).normalize() + pd.Timedelta(days=21))
            if len(fetched):
                merged = pd.concat([c for c in (cache, fetched) if len(c)])
                merged = merged.drop_duplicates(subset=["time", "name"], keep="last")
                cache = merged.sort_values("time").reset_index(drop=True)
                _write_cache(cache_path, cache)
                health.ok("calendar", "Calendrier économique", f"{len(fetched)} événements à 21 jours (Yahoo)",
                          rows=int(len(cache)))
            else:
                health.warn("calendar", "Calendrier économique",
                            "Yahoo n'a renvoyé aucun événement : règles et cache utilisés",
                            fallback="règles + cache")
        except Exception as e:  # noqa: BLE001 - source optionnelle
            health.warn("calendar", "Calendrier économique",
                        f"Yahoo indisponible ({type(e).__name__}) : règles et cache utilisés",
                        fallback="règles + cache")
    else:
        health.warn("calendar", "Calendrier économique", "règles intégrées seulement", fallback="règles")
    parts = [rule_events(start, end), cache, load_user_macro(macro_path)]
    parts = [p for p in parts if len(p)]
    allev = pd.concat(parts, ignore_index=True)
    allev["time"] = pd.to_datetime(allev["time"], utc=True).dt.tz_convert(TZ)
    # La source la plus précise l'emporte : Yahoo / fichier avant règle pour un même événement proche.
    allev["_rank"] = allev["source"].map({"fichier": 0, "yahoo": 1, "règle": 2}).fillna(3)
    allev = allev.sort_values(["time", "_rank"])
    allev["_hour"] = allev["time"].dt.floor("h")
    allev["_key"] = allev["_hour"].astype(str) + allev["name"].str.lower().str[:6]
    allev = allev.drop_duplicates(subset=["_key"], keep="first")
    return allev[EVENT_COLUMNS].sort_values("time").reset_index(drop=True)


def upcoming(events: pd.DataFrame, now: pd.Timestamp, hours: int = 72,
             windows=None) -> list[dict]:
    """Événements à venir (impact moyen ou fort), avec le créneau concerné s'il y en a un."""
    if events is None or len(events) == 0:
        return []
    e = events[(events["time"] >= now) & (events["time"] <= now + pd.Timedelta(hours=hours))
               & (events["impact"].isin(["high", "medium"]))]
    out = []
    for _, r in e.iterrows():
        t = r["time"]
        hit = None
        for w in (windows or {}).values():
            if w.h0 <= t.hour < w.h1:
                hit = w.id
        out.append({"time": t.isoformat(), "name": r["name"], "impact": r["impact"],
                    "source": r["source"], "window": hit})
    return out[:24]


def to_indexes(events: pd.DataFrame) -> tuple[pd.DatetimeIndex, pd.DatetimeIndex]:
    if events is None or len(events) == 0:
        empty = pd.DatetimeIndex([], tz=TZ)
        return empty, empty
    allx = pd.DatetimeIndex(events["time"]).sort_values()
    hi = pd.DatetimeIndex(events.loc[events["impact"] == "high", "time"]).sort_values()
    return allx, hi


def is_fomc_day(day: pd.Timestamp) -> int:
    return int(pd.Timestamp(day).date() in FOMC_DAYS)

