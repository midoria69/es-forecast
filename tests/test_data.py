"""Qualité des données : roulement du contrat continu, cache d'historique, validation."""
import numpy as np
import pandas as pd

from esf.data import _read_cache, _write_cache, fix_roll_gaps, merge_history, validate_es
from esf.synthetic import make_synthetic


def _with_roll(es, at: str, factor: float):
    """Simule un contrat continu non ajusté : tout ce qui précède `at` est décalé de `factor`."""
    out = es.copy()
    cut = pd.Timestamp(at, tz="Europe/Paris")
    cols = ["open", "high", "low", "close"]
    out.loc[out.index < cut, cols] = out.loc[out.index < cut, cols] / factor
    return out


def test_roll_gap_is_detected_and_removed():
    clean = make_synthetic(days=260, seed=3).es
    # 3e vendredi de septembre 2026 = 18/09 : le roulement tombe une semaine avant.
    rolled = _with_roll(clean, "2026-09-10 08:00", 1.006)
    fixed, adj = fix_roll_gaps(rolled)
    assert len(adj) == 1 and adj[0]["at"].startswith("2026-09-10T08:00")
    assert np.isclose(adj[0]["ratio"], 1.006, rtol=1e-3)
    np.testing.assert_allclose(fixed["close"].to_numpy(), clean["close"].to_numpy(), rtol=2e-3)
    # le saut de 0,6 % a disparu
    gap = (fixed["open"] / fixed["close"].shift(1) - 1).abs().max()
    assert gap < 0.002


def test_no_roll_means_no_change():
    es = make_synthetic(days=260, seed=3).es
    fixed, adj = fix_roll_gaps(es)
    assert adj == []
    pd.testing.assert_frame_equal(fixed, es)


def test_small_gap_outside_threshold_is_ignored():
    es = make_synthetic(days=260, seed=3).es
    _, adj = fix_roll_gaps(_with_roll(es, "2026-09-10 08:00", 1.0005))
    assert adj == []


def test_gap_far_from_expiry_is_not_treated_as_roll():
    es = make_synthetic(days=260, seed=3).es
    _, adj = fix_roll_gaps(_with_roll(es, "2026-08-04 08:00", 1.01))  # vrai choc de marché
    assert adj == []


def test_merge_history_new_wins_and_extends():
    es = make_synthetic(days=60, seed=1).es
    old, new = es.iloc[:700], es.iloc[500:].copy()
    new.loc[new.index[0], "close"] = 1.0  # le téléchargement récent l'emporte sur le cache
    m = merge_history(old, new)
    assert len(m) == len(es) and m.index.is_monotonic_increasing and not m.index.has_duplicates
    assert m.loc[new.index[0], "close"] == 1.0
    assert len(merge_history(None, new)) == len(new)


def test_cache_roundtrip(tmp_path):
    es = make_synthetic(days=40, seed=2).es
    p = tmp_path / "cache" / "es.csv.gz"
    _write_cache(p, es)
    back = _read_cache(p)
    assert back.index.tz is not None and str(back.index.tz) == "Europe/Paris"
    np.testing.assert_allclose(back["close"].to_numpy(), es["close"].to_numpy())
    assert back.index.equals(es.index)


def test_corrupted_cache_is_ignored(tmp_path):
    p = tmp_path / "bad.csv.gz"
    p.write_text("pas,un,csv\n1,2")
    assert _read_cache(p) is None
    assert _read_cache(tmp_path / "absent.csv.gz") is None


def test_validate_flags_bad_data():
    es = make_synthetic(days=60, seed=1).es
    assert validate_es(es) == []
    bad = es.copy()
    bad.iloc[10, bad.columns.get_loc("high")] = bad.iloc[10]["low"] - 1
    assert any("high < low" in i for i in validate_es(bad))


def test_macro_csv_tolerates_timezones_and_dst_nights(tmp_path):
    from esf.data import load_macro
    p = tmp_path / "macro.csv"
    p.write_text("datetime,label\n"
                 "2026-11-06 14:30,emploi\n"           # heure de Paris sans fuseau
                 "2026-10-25 02:30,ambigu\n"           # nuit du changement d'heure : ignorée
                 "2026-03-29 02:30,inexistant\n"       # idem
                 "pas une date,erreur\n", encoding="utf-8")
    m = load_macro(p)
    assert len(m) == 1 and str(m[0]) == "2026-11-06 14:30:00+01:00"
    p.write_text("datetime\n2026-11-06T13:30:00+00:00\n", encoding="utf-8")   # export déjà en UTC
    assert str(load_macro(p)[0]) == "2026-11-06 14:30:00+01:00"
    assert len(load_macro(tmp_path / "absent.csv")) == 0
