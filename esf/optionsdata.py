"""Options SPX : chaîne CBOE (retardée de 15 min, gratuite) -> Gamma, Delta, Vega, Theta, Rho, murs.

Source : https://cdn.cboe.com/api/global/delayed_quotes/options/_SPX.json
Format attendu : {"data": {"current_price": ..., "options": [{"option": "SPXW261218C07000000",
"iv": ..., "delta": ..., "gamma": ..., "vega": ..., "theta": ..., "rho": ..., "open_interest": ...,
"volume": ...}, ...]}}. L'analyse est tolérante : un champ absent est recalculé (Black-Scholes)
quand c'est possible.

Convention d'exposition (celle des « GEX » publics) : les teneurs de marché sont supposés long des
calls et short des puts. L'intérêt ouvert ne dit PAS qui est acheteur : c'est une hypothèse, donc un
indicateur de contexte et non une mesure. Les niveaux sont ceux du SPX ; ils sont convertis en
niveaux ES par la base (ES - SPX) au moment du calcul.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import ndtr

from .config import TZ

CBOE_URL = "https://cdn.cboe.com/api/global/delayed_quotes/options/_SPX.json"
OCC = re.compile(r"^(?P<root>[A-Z]+)\s*(?P<yy>\d{2})(?P<mm>\d{2})(?P<dd>\d{2})(?P<cp>[CP])(?P<k>\d{8})$")
RATE, DIV = 0.04, 0.012
HIST_COLUMNS = ["date", "spot", "gex_bn", "flip", "call_wall", "put_wall", "atm_iv", "skew25", "pcr_oi"]


def _bs_d1(S, K, T, iv):
    return (np.log(S / K) + (RATE - DIV + 0.5 * iv ** 2) * T) / (iv * np.sqrt(T))


def bs_greeks(S, K, T, iv, is_call):
    """Grecques Black-Scholes (S, K, T en années, iv en décimal). Retourne delta, gamma, vega
    (par point de volatilité), theta (par jour), rho (par point de taux)."""
    S, K, T, iv = (np.asarray(x, dtype=float) for x in (S, K, T, iv))
    d1 = _bs_d1(S, K, T, iv)
    d2 = d1 - iv * np.sqrt(T)
    pdf = np.exp(-0.5 * d1 ** 2) / np.sqrt(2 * np.pi)
    eq, er = np.exp(-DIV * T), np.exp(-RATE * T)
    cp = np.where(is_call, 1.0, -1.0)
    delta = cp * eq * ndtr(cp * d1)
    gamma = eq * pdf / (S * iv * np.sqrt(T))
    vega = S * eq * pdf * np.sqrt(T) / 100
    theta = (-(S * eq * pdf * iv) / (2 * np.sqrt(T))
             - cp * RATE * K * er * ndtr(cp * d2) + cp * DIV * S * eq * ndtr(cp * d1)) / 365
    rho = cp * K * T * er * ndtr(cp * d2) / 100
    return delta, gamma, vega, theta, rho


def parse_chain(payload: dict, now: pd.Timestamp) -> tuple[float, pd.DataFrame]:
    data = payload.get("data", payload)
    spot = float(data.get("current_price") or data.get("close") or data.get("prev_day_close") or np.nan)
    rows = []
    for o in data.get("options", []):
        m = OCC.match(str(o.get("option", "")).strip())
        if not m:
            continue
        exp = pd.Timestamp(2000 + int(m["yy"]), int(m["mm"]), int(m["dd"]), 16, 0, tz="America/New_York")
        rows.append({
            "expiry": exp.tz_convert(TZ), "is_call": m["cp"] == "C", "strike": int(m["k"]) / 1000.0,
            "iv": o.get("iv"), "delta": o.get("delta"), "gamma": o.get("gamma"), "vega": o.get("vega"),
            "theta": o.get("theta"), "rho": o.get("rho"),
            "oi": o.get("open_interest"), "volume": o.get("volume"),
            "bid": o.get("bid"), "ask": o.get("ask"),
        })
    if not rows:
        raise ValueError("chaîne d'options vide ou format inconnu")
    ch = pd.DataFrame(rows)
    for c in ["iv", "delta", "gamma", "vega", "theta", "rho", "oi", "volume", "bid", "ask"]:
        ch[c] = pd.to_numeric(ch[c], errors="coerce")
    if not np.isfinite(spot):
        raise ValueError("prix du sous-jacent absent de la chaîne")
    ch["T"] = np.maximum((ch["expiry"] - now).dt.total_seconds() / (365 * 86400), 0.5 / 365)
    ch = ch[(ch["expiry"] > now - pd.Timedelta(hours=8)) & (ch["oi"].fillna(0) > 0)].copy()
    ch = ch[(ch["iv"] > 0.01) & (ch["iv"] < 3.0)]
    if ch.empty:
        raise ValueError("aucune option exploitable (intérêt ouvert ou volatilité implicite absents)")
    # Grecques du fournisseur quand elles existent, sinon Black-Scholes.
    bs = bs_greeks(spot, ch["strike"].to_numpy(), ch["T"].to_numpy(), ch["iv"].to_numpy(),
                   ch["is_call"].to_numpy())
    for name, arr in zip(["delta", "gamma", "vega", "theta", "rho"], bs):
        bad = ch[name].isna() | ((ch[name] == 0) & (name != "rho"))
        ch.loc[bad, name] = arr[bad.to_numpy()]
    return spot, ch.reset_index(drop=True)


def _gex_at(ch: pd.DataFrame, S: float) -> float:
    g = bs_greeks(S, ch["strike"].to_numpy(), ch["T"].to_numpy(), ch["iv"].to_numpy(),
                  ch["is_call"].to_numpy())[1]
    sign = np.where(ch["is_call"], 1.0, -1.0)
    return float((sign * g * ch["oi"].to_numpy() * 100 * S * S * 0.01).sum()) / 1e9


def gamma_flip(ch: pd.DataFrame, spot: float) -> float | None:
    """Niveau du sous-jacent où l'exposition gamma nette change de signe (balayage ±8 %)."""
    grid = np.linspace(spot * 0.92, spot * 1.08, 65)
    vals = np.array([_gex_at(ch, s) for s in grid])
    sgn = np.sign(vals)
    idx = np.where(np.diff(sgn) != 0)[0]
    if len(idx) == 0:
        return None
    # le croisement le plus proche du prix actuel
    cands = []
    for i in idx:
        x0, x1, y0, y1 = grid[i], grid[i + 1], vals[i], vals[i + 1]
        cands.append(x0 - y0 * (x1 - x0) / (y1 - y0) if y1 != y0 else x0)
    return float(min(cands, key=lambda x: abs(x - spot)))


def summarize_chain(spot: float, ch: pd.DataFrame, now: pd.Timestamp, bin_pts: float = 25.0) -> dict:
    sign = np.where(ch["is_call"], 1.0, -1.0)
    oi = ch["oi"].to_numpy()
    gex = sign * ch["gamma"].to_numpy() * oi * 100 * spot * spot * 0.01 / 1e9   # Md$ par 1 %
    ch = ch.assign(gex=gex, call_gex=np.where(ch["is_call"], gex, 0.0), put_gex=np.where(~ch["is_call"], gex, 0.0))
    byk = ch.groupby("strike").agg(call_gex=("call_gex", "sum"), put_gex=("put_gex", "sum"),
                                   gex=("gex", "sum")).reset_index()
    oik = ch.pivot_table(index="strike", columns="is_call", values="oi", aggfunc="sum").fillna(0)
    byk["oi_call"] = byk["strike"].map(oik.get(True, pd.Series(dtype=float))).fillna(0)
    byk["oi_put"] = byk["strike"].map(oik.get(False, pd.Series(dtype=float))).fillna(0)

    above, below = byk[byk["strike"] >= spot], byk[byk["strike"] <= spot]
    call_wall = float(above.loc[above["call_gex"].idxmax(), "strike"]) if len(above) and above["call_gex"].max() > 0 else None
    put_wall = float(below.loc[below["put_gex"].idxmin(), "strike"]) if len(below) and below["put_gex"].min() < 0 else None
    flip = gamma_flip(ch, spot)

    # profil par tranches de `bin_pts` points, ±6 % autour du prix (graphique du site)
    near = byk[(byk["strike"] >= spot * 0.94) & (byk["strike"] <= spot * 1.06)].copy()
    near["bin"] = (near["strike"] / bin_pts).round() * bin_pts
    prof = near.groupby("bin").agg(call_gex=("call_gex", "sum"), put_gex=("put_gex", "sum"),
                                   net=("gex", "sum"), oi_call=("oi_call", "sum"),
                                   oi_put=("oi_put", "sum")).reset_index().rename(columns={"bin": "strike"})

    # IV ATM et skew 25 delta sur l'échéance la plus proche de 30 jours (au moins 5 jours)
    days = (ch["expiry"] - now).dt.total_seconds() / 86400
    ch = ch.assign(days=days)
    exps = ch.groupby("expiry")["days"].first()
    cand = exps[exps >= 5]
    exp30 = (cand - 30).abs().idxmin() if len(cand) else exps.idxmax()
    e30 = ch[ch["expiry"] == exp30]

    def atm_iv(df):
        d = df.loc[(df["strike"] - spot).abs().nsmallest(4).index]
        return float(d["iv"].mean())

    skew25 = None
    c25 = e30[e30["is_call"] & e30["delta"].between(0.10, 0.45)]
    p25 = e30[~e30["is_call"] & e30["delta"].between(-0.45, -0.10)]
    if len(c25) and len(p25):
        ic = c25.loc[(c25["delta"] - 0.25).abs().idxmin(), "iv"]
        ip = p25.loc[(p25["delta"] + 0.25).abs().idxmin(), "iv"]
        skew25 = float(ip - ic)
    term = []
    for d_t in (7, 30, 60, 90):
        c = exps[exps >= min(d_t, exps.max())]
        if not len(c):
            continue
        e = (c - d_t).abs().idxmin()
        term.append({"days": round(float(exps[e]), 1), "atm_iv": atm_iv(ch[ch["expiry"] == e])})
    term = sorted({t["days"]: t for t in term}.values(), key=lambda t: t["days"])

    greeks = {
        "delta_bn": float((sign * ch["delta"].to_numpy() * oi * 100 * spot).sum() / 1e9),
        "gamma_bn_per_1pct": float(gex.sum()),
        "vega_musd_per_volpt": float((sign * ch["vega"].to_numpy() * oi * 100).sum() / 1e6),
        "theta_musd_per_day": float((sign * ch["theta"].to_numpy() * oi * 100).sum() / 1e6),
        "rho_musd_per_pct": float((sign * ch["rho"].to_numpy() * oi * 100).sum() / 1e6),
    }
    call_oi, put_oi = ch.loc[ch["is_call"], "oi"].sum(), ch.loc[~ch["is_call"], "oi"].sum()
    today_end = now.normalize() + pd.Timedelta(days=1)
    odte = ch[ch["expiry"] <= today_end]["oi"].sum() / max(ch["oi"].sum(), 1.0)
    top = byk.assign(abs_g=byk["gex"].abs()).nlargest(6, "abs_g")[["strike", "gex"]]
    return {
        "spot": float(spot), "asof": now.isoformat(), "n_options": int(len(ch)),
        "gex_bn": float(gex.sum()), "gex_calls_bn": float(byk["call_gex"].sum()),
        "gex_puts_bn": float(byk["put_gex"].sum()),
        "regime": "gamma positif : mouvements amortis" if gex.sum() > 0 else "gamma négatif : mouvements amplifiés",
        "flip": flip, "call_wall": call_wall, "put_wall": put_wall,
        "atm_iv": atm_iv(e30), "skew25": skew25, "pcr_oi": float(put_oi / max(call_oi, 1.0)),
        "odte_share_oi": float(odte), "greeks": greeks, "term": term,
        "top_strikes": top.to_dict(orient="records"), "profile": prof.to_dict(orient="records"),
        "convention": "teneurs de marché supposés long calls / short puts (hypothèse)",
    }


def fetch_summary(now: pd.Timestamp, fetch_json=None) -> dict:
    if fetch_json is None:
        from .net import fetch_json as fetch_json
    payload = fetch_json(CBOE_URL)
    spot, ch = parse_chain(payload, now)
    return summarize_chain(spot, ch, now)


# ------------------------------------------------------------------ historique quotidien (instantanés)
def append_snapshot(path, summary: dict, day: pd.Timestamp) -> None:
    """Un instantané par jour dans data/options_history.csv : c'est ainsi que l'historique
    d'options, payant chez les fournisseurs, se construit gratuitement avec le temps."""
    p = Path(path)
    row = {"date": pd.Timestamp(day).strftime("%Y-%m-%d"), "spot": summary["spot"],
           "gex_bn": summary["gex_bn"], "flip": summary["flip"], "call_wall": summary["call_wall"],
           "put_wall": summary["put_wall"], "atm_iv": summary["atm_iv"],
           "skew25": summary["skew25"], "pcr_oi": summary["pcr_oi"]}
    p.parent.mkdir(parents=True, exist_ok=True)
    old = pd.read_csv(p) if p.exists() else pd.DataFrame(columns=HIST_COLUMNS)
    old = old[old["date"] != row["date"]]
    pd.concat([old, pd.DataFrame([row])], ignore_index=True).sort_values("date").to_csv(p, index=False)


def load_history_features(path) -> pd.DataFrame | None:
    """Variables quotidiennes dérivées des instantanés (distances relatives au SPX du jour)."""
    p = Path(path)
    if not p.exists():
        return None
    try:
        d = pd.read_csv(p, parse_dates=["date"]).set_index("date").sort_index()
    except Exception:  # noqa: BLE001
        return None
    if d.empty:
        return None
    out = pd.DataFrame(index=pd.DatetimeIndex(d.index).normalize())
    out["x_gex_bn"] = d["gex_bn"].to_numpy()
    out["x_flip_dist"] = (d["flip"] / d["spot"] - 1).to_numpy()
    out["x_callwall_dist"] = (d["call_wall"] / d["spot"] - 1).to_numpy()
    out["x_putwall_dist"] = (d["put_wall"] / d["spot"] - 1).to_numpy()
    out["x_atm_iv"] = d["atm_iv"].to_numpy()
    out["x_skew25"] = d["skew25"].to_numpy()
    out["x_pcr_oi"] = d["pcr_oi"].to_numpy()
    return out
