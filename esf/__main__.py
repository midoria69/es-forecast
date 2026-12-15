"""Ligne de commande : python -m esf run|demo ..."""
import argparse
import sys

from .data import DataError
from .pipeline import run


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="esf", description="Prévision intraday ES et publication du site.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--out", default="site/data", help="dossier de sortie du site (JSON + bundle.js)")
        p.add_argument("--log", default="data/forecast_log.csv", help="journal des prévisions")
        p.add_argument("--price", type=float, default=None, help="prix de référence (sinon dernière clôture)")
        p.add_argument("--seed", type=int, default=0)
        p.add_argument("--splits", type=int, default=5, help="blocs de validation walk-forward")

    r = sub.add_parser("run", help="pipeline sur données réelles (live) ou CSV")
    common(r)
    r.add_argument("--source", choices=["live", "csv", "synthetic"], default="live")
    r.add_argument("--es-csv"), r.add_argument("--ctx-csv"), r.add_argument("--nq-csv")
    r.add_argument("--days", type=int, default=520, help="synthétique : nombre de jours")

    d = sub.add_parser("demo", help="pipeline sur données SYNTHÉTIQUES (aucun accès réseau)")
    common(d)
    d.set_defaults(log="data/forecast_log_demo.csv")  # jamais le journal des vraies prévisions
    d.add_argument("--days", type=int, default=520)
    d.add_argument("--momentum", type=float, default=0.0,
                   help="injecte un signal connu pour vérifier la détection (0 = aucun)")
    d.add_argument("--end", default=None, help="dernier jour des données synthétiques (AAAA-MM-JJ)")

    a = ap.parse_args(argv)
    try:
        if a.cmd == "demo":
            run(source="synthetic", out_dir=a.out, log_path=a.log, price=a.price, seed=a.seed,
                n_splits=a.splits, days=a.days, momentum=a.momentum, end=a.end)
        else:
            run(source=a.source, out_dir=a.out, log_path=a.log, price=a.price, seed=a.seed,
                n_splits=a.splits, days=a.days, es_csv=a.es_csv, ctx_csv=a.ctx_csv, nq_csv=a.nq_csv)
    except DataError as e:
        print(f"Erreur de données : {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
