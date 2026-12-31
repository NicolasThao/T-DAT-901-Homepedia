"""
Contrôle de parité (local, pas une action OVH) : or/indicateurs_marche et or/densite_ventes sont-ils identiques, zone
par zone, à un recalcul indépendant en Python pur depuis les fichiers DVF bruts ?

mutation_dvf ne garde ni la surface des locaux d'activité ni la nature des terrains : db/check.py ne peut pas
recalculer ces médianes en SQL. Ce script relit donc le bronze, vente par vente, sans Spark ni code partagé.

  python pipelines/prix/parite_marche.py                 # table PostgreSQL contre data/lac/bronze/dvf
  python pipelines/prix/parite_marche.py --lac <dossier> # fichiers or/ d'un lac local contre son bronze
  --annees 2024,2025 : années à comparer (défaut : 2022 à 2025)
"""

import argparse
import csv
import gzip
import math
import sys
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path
from statistics import median

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE / "db"))
VEFA = "Vente en l'état futur d'achèvement"
CHAMPS = ["nb_ventes_logements", "nb_ventes_neuf", "nb_ventes_locaux", "prix_m2_locaux",
          "nb_ventes_terrains", "prix_m2_terrains"]


def nombre(texte):
    return float(texte) if texte else 0.0


def unites(lignes):
    """(nombre, surface) des locaux d'une vente ; un local est répété pour chaque nature de culture de sa parcelle."""
    par_culture, surface = Counter(), {}
    for r in lignes:
        cle = (r["id_parcelle"], r["type_local"], r["surface_reelle_bati"], r["nombre_pieces_principales"], r["lot1_numero"])
        par_culture[cle, r["code_nature_culture"]] += 1
        surface[cle] = nombre(r["surface_reelle_bati"])
    n = defaultdict(int)
    for (cle, _), k in par_culture.items():
        n[cle] = max(n[cle], k)
    return sum(n.values()), sum(k * surface[cle] for cle, k in n.items())


def recalcul(fichier, zones):
    """({(niveau, code): valeurs}, {(lon, lat): ventes}) pour une année."""
    comptes, locaux, terrains, mailles = Counter(), defaultdict(list), defaultdict(list), Counter()
    vus = set()
    with gzip.open(fichier, "rt", encoding="utf-8", newline="") as f:
        for ident, lignes in groupby(csv.DictReader(f), key=lambda r: r["id_mutation"]):
            if ident in vus:
                raise SystemExit(f"{fichier.name} : lignes de la vente {ident} non contiguës")
            vus.add(ident)
            lignes = list(lignes)
            logements = [r for r in lignes if r["type_local"] in ("Maison", "Appartement")]
            code = min(r["code_commune"] for r in (logements or lignes))
            if code not in zones:
                continue
            natures = {r["nature_mutation"] for r in lignes}
            horsmarche = natures - {"Vente", VEFA}
            nature = min(horsmarche or natures)
            types = {r["type_local"] for r in lignes} - {""}
            valeurs = [nombre(r["valeur_fonciere"]) for r in lignes if r["valeur_fonciere"]]
            valeur = min(valeurs) if valeurs else 0.0
            cles = zones[code]
            if not horsmarche and (logements or (nature == VEFA and not types)):
                for z in cles:
                    comptes[z, "logement"] += 1
                    comptes[z, "neuf"] += nature == VEFA
                points = [(float(r["longitude"]), float(r["latitude"])) for r in lignes if r["longitude"]]
                if points:
                    mailles["total"] += 1
            if not horsmarche and not logements:
                nb, surface = unites([r for r in lignes if r["type_local"].startswith("Local")])
                if nb == 1 and surface > 0 and 100 <= valeur / surface <= 30_000:
                    for z in cles:
                        locaux[z].append(valeur / surface)
            if nature in ("Vente", "Vente terrain à bâtir") and not types and all(
                    r["code_nature_culture"] == "AB" for r in lignes):
                surface = sum(s for _, s in {(r["id_parcelle"], nombre(r["surface_terrain"])) for r in lignes})
                if surface > 0 and 5 <= valeur / surface <= 3_000:
                    for z in cles:
                        terrains[z].append(valeur / surface)
    resultat = {}
    for z in {z for z, _ in comptes} | set(locaux) | set(terrains):
        resultat[z] = (comptes[z, "logement"], comptes[z, "neuf"],
                       len(locaux[z]), median(locaux[z]) if locaux[z] else None,
                       len(terrains[z]), median(terrains[z]) if terrains[z] else None)
    return resultat, mailles["total"]


def lire_lac(lac):
    def table(nom):
        for f in (lac / "or" / nom).glob("part-*.csv"):
            with f.open(encoding="utf-8", newline="") as h:
                yield from csv.DictReader(h)
    marche = [(r["niveau_geo"], r["code_geo"], int(r["periode"]), *(float(r[c]) if r[c] else None for c in CHAMPS))
              for r in table("indicateurs_marche")]
    mailles = Counter()
    for r in table("densite_ventes"):
        mailles[int(r["periode"])] += int(r["nb_ventes"])
    return marche, mailles


def lire_base():
    from config import postgres
    with postgres() as conn:
        marche = conn.execute(f"SELECT niveau_geo, code_geo, periode, {', '.join(CHAMPS)} FROM indicateurs_marche").fetchall()
        mailles = dict(conn.execute("SELECT periode, sum(nb_ventes) FROM densite_ventes GROUP BY 1").fetchall())
    return marche, mailles


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--lac", type=Path)
    p.add_argument("--annees", default="2022,2023,2024,2025")
    args = p.parse_args()
    lac = args.lac or RACINE / "data" / "lac"
    absents = [str(f) for f in [lac / "bronze/referentiel/communes.csv",
                                *(lac / f"bronze/dvf/{a}.csv.gz" for a in args.annees.split(","))] if not f.exists()]
    if absents:
        raise SystemExit(f"absents : {absents} (lancer d'abord python db/ovh.py envoyer --local)")
    marche, mailles = lire_lac(lac) if args.lac else lire_base()
    with (lac / "bronze/referentiel/communes.csv").open(encoding="utf-8") as f:
        zones = {r["code_insee"]: [("commune", r["code_insee"]), ("departement", r["code_departement"]),
                                   ("region", r["code_region"])]
                 for r in csv.DictReader(f) if r["code_departement"] and r["code_region"]}
    echecs = 0
    for annee in map(int, args.annees.split(",")):
        attendu, places = recalcul(lac / "bronze" / "dvf" / f"{annee}.csv.gz", zones)
        obtenu = {(n, c): tuple(v) for n, c, a, *v in marche if a == annee}
        egal = lambda a, b: a == b or (a is not None and b is not None and math.isclose(a, b, rel_tol=1e-6))  # noqa: E731
        ecarts = [z for z in attendu.keys() | obtenu.keys()
                  if z not in attendu or z not in obtenu or not all(map(egal, attendu[z], obtenu[z]))]
        ok = not ecarts and bool(attendu) and places == mailles.get(annee)
        echecs += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {annee} : {len(attendu)} zones, {len(ecarts)} en écart ; "
              f"ventes placées {places} / {mailles.get(annee)}", flush=True)
        for z in sorted(ecarts)[:5]:
            print(f"      {z} attendu {attendu.get(z)}, obtenu {obtenu.get(z)}")
    print(f"\n{'FAIL' if echecs else 'PASS'} — indicateurs du marché = recalcul depuis DVF brut")
    sys.exit(1 if echecs else 0)


if __name__ == "__main__":
    main()
