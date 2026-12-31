"""
Charge les indicateurs du parc de logements dans PostgreSQL (table indicateurs_logement), par commune, département et
région, depuis le bronze de data/lac :
  - DPE (scraping/ademe/collecte.py) : part des passoires thermiques = étiquettes F et G / DPE de logements. Ce sont les
    logements diagnostiqués depuis juillet 2021 (ventes, locations), pas tout le parc ;
  - argiles (scraping/sdes/collecte.py) : part des maisons en exposition moyenne ou forte au retrait-gonflement.

Règles :
- département et région : effectifs sommés, y compris ceux des communes au code INSEE disparu (fusions) ;
- commune absente du référentiel : pas de ligne à cette échelle, nombre affiché ;
- Paris, Lyon, Marseille : une ligne par arrondissement si la source en a, et la commune entière = somme ;
- parts entre 0 et 1, NULL sous SEUIL logements (comptes toujours renseignés).

Pas de Spark : 35 000 lignes déjà agrégées par les sources. Rejouable : table remplacée en une transaction.
Usage : python db/load_logement.py [--lac data/lac]
"""

import argparse
import csv
import json
import re
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from config import DB_DIR, postgres

LAC_DEFAUT = DB_DIR.parent / "data" / "lac"
SEUIL = 20
COLONNES = ["nb_dpe", "nb_passoires", "nb_maisons", "nb_maisons_argiles"]
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def parent_plm(code):
    """Commune entière d'un arrondissement de Paris, Lyon ou Marseille, sinon None."""
    if "75101" <= code <= "75120":
        return "75056"
    if "69381" <= code <= "69389":
        return "69123"
    return "13055" if "13201" <= code <= "13216" else None


def lire_dpe(fichier):
    """(code commune, code département, DPE, passoires)"""
    with fichier.open(encoding="utf-8") as f:
        for ligne in map(json.loads, f):
            for c in ligne["reponse"]["aggs"]:
                etiquettes = {e["value"]: e["total"] for e in c["aggs"]}
                yield (c["value"], ligne["code_departement"], sum(etiquettes.get(e, 0) for e in "ABCDEFG"),
                       etiquettes.get("F", 0) + etiquettes.get("G", 0))


def lire_argiles(fichier):
    """(code commune, code département, maisons, maisons en exposition moyenne ou forte) ; feuille RGA_2019_commune."""
    with zipfile.ZipFile(fichier) as z:
        textes = ["".join(t.text or "" for t in si.iter(f"{NS}t"))
                  for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml"))]
        entete = None
        with z.open("xl/worksheets/sheet2.xml") as feuille:
            for _, ligne in ElementTree.iterparse(feuille):
                if ligne.tag != f"{NS}row":
                    continue
                cellules = {re.sub(r"\d", "", c.get("r")): c for c in ligne}
                valeurs = {}
                for lettre, c in cellules.items():
                    v = c.findtext(f"{NS}v")
                    valeurs[lettre] = textes[int(v)] if v is not None and c.get("t") == "s" else v
                ligne.clear()
                if entete is None:
                    entete = {nom: lettre for lettre, nom in valeurs.items()}
                    continue
                code = valeurs.get(entete["insee_com"])
                if code:
                    code = code.zfill(5)
                    yield (code, code[:3] if code.startswith("97") else code[:2],
                           int(float(valeurs.get(entete["nb_logement"]) or 0)),
                           int(float(valeurs.get(entete["nb_logement_alea_moyen_fort"]) or 0)))


def agreger(dpe, argiles, referentiel):
    """{(niveau, code): [effectifs]} et {source: (communes, logements) hors référentiel}"""
    region = {r["code_departement"]: r["code_region"] for r in referentiel if r["code_departement"]}
    communes = {r["code_insee"] for r in referentiel}
    zones, hors = defaultdict(lambda: [None] * 4), {}
    for source, lignes, rang in (("dpe", dpe, 0), ("argiles", argiles, 2)):
        hors[source] = [0, 0]
        for code, departement, total, touches in lignes:
            cibles = [("departement", departement), ("region", region.get(departement))] if departement in region else []
            if code in communes:
                cibles.append(("commune", code))
                if parent_plm(code):
                    cibles.append(("commune", parent_plm(code)))
            else:
                hors[source][0] += 1
                hors[source][1] += total
            for z in cibles:
                zones[z][rang] = (zones[z][rang] or 0) + total
                zones[z][rang + 1] = (zones[z][rang + 1] or 0) + touches
    return zones, hors


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--lac", type=Path, default=LAC_DEFAUT)
    bronze = p.parse_args().lac / "bronze"
    fichiers = [bronze / "socio_eco/dpe/dpe_communes.jsonl", bronze / "socio_eco/argiles/sdes_rga_2021.xlsx"]
    absents = [str(f) for f in [bronze / "referentiel/communes.csv", *fichiers] if not f.exists()]
    if absents:
        raise SystemExit(f"absents : {absents} (lancer, dans l'ordre, db/ovh.py envoyer --local, "
                         "scraping/ademe/collecte.py et scraping/sdes/collecte.py)")
    with (bronze / "referentiel/communes.csv").open(encoding="utf-8") as f:
        referentiel = list(csv.DictReader(f))
    zones, hors = agreger(lire_dpe(fichiers[0]), lire_argiles(fichiers[1]), referentiel)
    for source, (n, logements) in hors.items():
        print(f"{source} : {n} communes hors référentiel ({logements} logements, comptés au département et à la région)")
    lot = datetime.now(timezone.utc)
    with postgres() as conn:
        conn.execute((DB_DIR / "postgres" / "schema.sql").read_text(encoding="utf-8"))
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("TRUNCATE indicateurs_logement")
            with cur.copy(f"COPY indicateurs_logement (niveau_geo, code_geo, {', '.join(COLONNES)}, part_passoires, "
                          "part_maisons_argiles, _source, _date_ingestion, _batch_id) FROM STDIN") as copy:
                for (niveau, code), v in zones.items():
                    parts = [v[i + 1] / v[i] if v[i] and v[i] >= SEUIL else None for i in (0, 2)]
                    copy.write_row([niveau, code, *v, *parts, "ademe-dpe+sdes-rga-2019", lot,
                                    lot.strftime("%Y%m%dT%H%M%SZ")])
            print(dict(cur.execute("SELECT niveau_geo, count(*) FROM indicateurs_logement GROUP BY 1").fetchall()))


if __name__ == "__main__":
    main()
