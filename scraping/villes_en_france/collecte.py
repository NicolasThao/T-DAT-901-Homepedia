"""
Collecte villes-en-france.fr -> couche bronze du domaine avis.

Une ligne JSONL = une fiche commune parsee (parser.parse_commune) + url +
date de collecte : notes agregees (globale, par critere), nombre d'avis et
commentaires rediges (au plus 30 par fiche : c'est tout ce que la page
affiche, l'API du site est interdite par robots.txt).

Regles (cf. docs/point_equipe.md, sources d'avis) :
  - robots.txt respecte (/villes/ autorise), User-Agent identifiable
  - 1 requete toutes les ~1,5 s, pas de parallelisme, pas de retry en boucle
  - arret immediat apres 5 erreurs consecutives (blocage probable)
  - reprise : les URL deja presentes dans le fichier de sortie sont sautees,
    on peut donc interrompre et relancer (34 932 fiches ~ 15 h)

Usage :
    python collecte.py                          # toutes les communes
    python collecte.py --departements 35,44     # un sous-ensemble (code postal)
    python collecte.py --limite 200
    python collecte.py --echantillon 500 --seed 42   # tirage aleatoire + 20 grandes villes
Sortie par defaut : data/lac/bronze/avis/villes_en_france/fiches.jsonl
"""

import argparse
import json
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from explore import BASE, GRANDES_VILLES, SITEMAP_URL, charger_sitemap, session
from parser import parse_commune

RACINE = Path(__file__).resolve().parents[2]
SORTIE_DEFAUT = RACINE / "data/lac/bronze/avis/villes_en_france/fiches.jsonl"
RATE_LIMIT_S = 1.5
JITTER_S = 0.5
MAX_ERREURS_CONSECUTIVES = 5
RE_CP = re.compile(r"-(\d{5})\.html$")


def deja_collectees(sortie: Path) -> set[str]:
    if not sortie.exists():
        return set()
    with sortie.open(encoding="utf-8") as f:
        return {json.loads(l)["url"] for l in f if l.strip()}


# Corse : codes postaux en 20 ; 200xx-201xx pour la Corse-du-Sud, 202xx-206xx pour la Haute-Corse
PREFIXES_CORSE = {"2A": ("200", "201"), "2B": ("202", "203", "204", "205", "206")}


def filtrer(urls: list[str], departements: set[str] | None) -> list[str]:
    if not departements:
        return urls
    prefixes = tuple(p for d in departements for p in PREFIXES_CORSE.get(d.upper(), (d,)))
    garder = []
    for u in urls:
        m = RE_CP.search(u)
        if m and m.group(1).startswith(prefixes):
            garder.append(u)
    if not garder:
        raise SystemExit(f"aucune fiche pour --departements {sorted(departements)} (prefixes {prefixes})")
    return garder


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--departements", help="prefixes de code postal separes par des virgules (ex. 35,44,2A)")
    p.add_argument("--limite", type=int, help="nombre max de fiches a collecter dans ce lancement")
    p.add_argument("--echantillon", type=int,
                   help="tirage aleatoire de N fiches (reproductible avec --seed) + les 20 plus grandes villes")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", type=Path, default=SORTIE_DEFAUT)
    args = p.parse_args()

    s = session()
    urls = filtrer(charger_sitemap(s), set(args.departements.split(",")) if args.departements else None)
    if args.echantillon:
        grandes = [f"{BASE}{g}.html" for g in GRANDES_VILLES]
        reste = sorted(set(urls) - set(grandes))
        urls = grandes + random.Random(args.seed).sample(reste, min(args.echantillon, len(reste)))
    faites = deja_collectees(args.out)
    a_faire = [u for u in urls if u not in faites][: args.limite]
    print(f"{SITEMAP_URL} : {len(urls)} fiches retenues, {len(faites)} deja collectees, {len(a_faire)} a faire")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    batch_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    erreurs, ok, nb_comm = 0, 0, 0
    with args.out.open("a", encoding="utf-8") as out:
        for i, url in enumerate(a_faire, 1):
            try:
                r = s.get(url, timeout=20)
                r.raise_for_status()
                fiche = parse_commune(r.text)
            except (requests.RequestException, AttributeError) as e:
                erreurs += 1
                print(f"[{i}/{len(a_faire)}] ERREUR {url} : {e}")
                if erreurs >= MAX_ERREURS_CONSECUTIVES:
                    print("Trop d'erreurs consecutives : arret (blocage probable). Relancer plus tard reprend ici.")
                    break
                continue
            erreurs = 0
            fiche.update(url=url, _source="villes-en-france.fr", _batch_id=batch_id,
                         _date_collecte=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            out.write(json.dumps(fiche, ensure_ascii=False) + "\n")
            out.flush()
            ok += 1
            nb_comm += len(fiche["commentaires"])
            if i % 50 == 0 or i == len(a_faire):
                print(f"[{i}/{len(a_faire)}] {ok} fiches, {nb_comm} commentaires")
            time.sleep(RATE_LIMIT_S + random.uniform(0, JITTER_S))
    print(f"Termine : {ok} fiches ajoutees a {args.out}")


if __name__ == "__main__":
    main()
