"""
Charge la couche or du pipeline socio-éco (lac local data/lac) dans PostgreSQL :
  - or/indicateurs_socio_eco/ -> table indicateurs_socio_eco, seulement si or/controles_socio_eco est entièrement
                                 PASS et porte sur ce même lot (sinon : message, table inchangée)

Rejouable : remplacement complet en une transaction (TRUNCATE + COPY).

Usage : python db/load_socio_eco.py [--lac data/lac]
"""

import argparse
import csv
from pathlib import Path

from config import DB_DIR, postgres

LAC_DEFAUT = DB_DIR.parent / "data" / "lac"


def lire_csv_spark(dossier: Path) -> list[dict]:
    parts = sorted(dossier.glob("part-*.csv")) if dossier.exists() else []
    lignes = []
    for f in parts:
        with f.open(encoding="utf-8", newline="") as h:
            lignes += list(csv.DictReader(h))
    return lignes


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--lac", type=Path, default=LAC_DEFAUT)
    args = p.parse_args()

    rapport = lire_csv_spark(args.lac / "or" / "controles_socio_eco")
    indicateurs = lire_csv_spark(args.lac / "or" / "indicateurs_socio_eco")
    if not rapport or not indicateurs:
        raise SystemExit("or/indicateurs_socio_eco ou or/controles_socio_eco absent : lancer "
                         "pipelines/socio_eco/argent_vers_or.py puis controles.py")
    echecs = [r["controle"] for r in rapport if r["ok"].lower() != "true"]
    lots, lots_rapport = {r["_batch_id"] for r in indicateurs}, {r["_batch_id"] for r in rapport}
    if echecs or len(lots) != 1 or lots != lots_rapport:
        raise SystemExit(f"lot or refusé, indicateurs_socio_eco inchangée : contrôles en échec {echecs}, "
                         f"lot {lots}, contrôlé {lots_rapport}")
    colonnes = list(indicateurs[0].keys())
    with postgres() as conn:
        conn.execute((DB_DIR / "postgres" / "schema.sql").read_text(encoding="utf-8"))
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("TRUNCATE indicateurs_socio_eco")
            with cur.copy(f"COPY indicateurs_socio_eco ({', '.join(colonnes)}) FROM STDIN") as copy:
                for r in indicateurs:
                    copy.write_row([r[c] if r[c] != "" else None for c in colonnes])
            compte = dict(cur.execute("SELECT niveau_geo, count(*) FROM indicateurs_socio_eco GROUP BY 1").fetchall())
    print(f"PostgreSQL : indicateurs_socio_eco {compte} (lot {lots.pop()}, {len(rapport)} contrôles PASS)")


if __name__ == "__main__":
    main()
