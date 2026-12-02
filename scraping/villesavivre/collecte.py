"""
Collecte villesavivre.fr -> couche bronze du domaine avis.

1. pages departement (sitemap) : chaque page liste les communes du departement avec leur nombre d'avis ;
2. pages commune, seulement pour les communes qui ont au moins un avis (evite ~30 000 pages vides).

Une ligne JSONL = une commune (code INSEE, nom, population, nombre d'avis annonce) + ses avis parses
(parser.page_commune). Si la page affiche moins d'avis que total_reviews, c'est journalise (pagination
non geree : jamais observee a l'exploration).

Regles : robots.txt respecte (seuls /api/ et /post-avis/ sont interdits ; on ne lit que les pages HTML),
User-Agent identifiable, ~1 requete toutes les 1,5 s, arret apres 5 erreurs consecutives, reprise : les
communes deja presentes dans le fichier de sortie sont sautees.

Usage :
    python collecte.py [--departements loire-atlantique,gironde] [--limite 50]
Sortie par defaut : data/lac/bronze/avis/villesavivre/communes.jsonl
"""

import argparse
import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from parser import communes_du_departement, page_commune

USER_AGENT = "T-DAT-901-Epitech (usage pedagogique, projet Homepedia)"
BASE = "https://www.villesavivre.fr"
SITEMAP_URL = f"{BASE}/sitemap.xml"
RACINE = Path(__file__).resolve().parents[2]
SORTIE_DEFAUT = RACINE / "data/lac/bronze/avis/villesavivre/communes.jsonl"
RATE_LIMIT_S = 1.5
JITTER_S = 0.5
MAX_ERREURS_CONSECUTIVES = 5


class Client:
    def __init__(self) -> None:
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        self.erreurs = 0

    def get(self, url: str) -> str | None:
        time.sleep(RATE_LIMIT_S + random.uniform(0, JITTER_S))
        try:
            r = self.s.get(url, timeout=30)
            r.raise_for_status()
            self.erreurs = 0
            return r.text
        except requests.RequestException as e:
            self.erreurs += 1
            print(f"  ERREUR {url} : {e}")
            if self.erreurs >= MAX_ERREURS_CONSECUTIVES:
                raise SystemExit("Trop d'erreurs consecutives : arret (blocage probable). Relancer reprend ici.")
            return None


def pages_departement(cli: Client) -> list[str]:
    xml = cli.get(SITEMAP_URL)
    locs = [l.text.strip() for l in BeautifulSoup(xml or "", "xml").find_all("loc")]
    return sorted(u for u in locs if "/departements/" in u)


def deja_collectees(sortie: Path) -> set[str]:
    if not sortie.exists():
        return set()
    with sortie.open(encoding="utf-8") as f:
        return {json.loads(l)["insee_code"] for l in f if l.strip()}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--departements", help="slugs de departement separes par des virgules (ex. loire-atlantique)")
    p.add_argument("--limite", type=int, help="nombre max de communes a collecter dans ce lancement")
    p.add_argument("--out", type=Path, default=SORTIE_DEFAUT)
    args = p.parse_args()

    cli = Client()
    deps = pages_departement(cli)
    if args.departements:
        voulus = set(args.departements.split(","))
        deps = [u for u in deps if u.rstrip("/").rsplit("/", 1)[-1] in voulus]
    print(f"{len(deps)} pages departement")

    avec_avis = {}
    for i, u in enumerate(deps, 1):
        html = cli.get(u)
        if html is None:
            continue
        try:
            communes = communes_du_departement(html)
        except ValueError as e:
            print(f"  page departement illisible {u} : {e}")
            continue
        for c in communes:
            if (c["total_reviews"] or 0) > 0:
                avec_avis[c["insee_code"]] = c
        print(f"  [{i}/{len(deps)}] {u.rstrip('/').rsplit('/', 1)[-1]} : "
              f"{sum(1 for c in communes if (c['total_reviews'] or 0) > 0)} communes avec avis")
    total_annonce = sum(c["total_reviews"] for c in avec_avis.values())
    faites = deja_collectees(args.out)
    a_faire = [c for code, c in sorted(avec_avis.items()) if code not in faites][: args.limite]
    print(f"{len(avec_avis)} communes avec avis ({total_annonce} avis annonces), {len(faites)} deja collectees, "
          f"{len(a_faire)} a faire")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    batch_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    nb_avis = 0
    with args.out.open("a", encoding="utf-8") as out:
        for i, c in enumerate(a_faire, 1):
            url = f"{BASE}/{c['slug']}/"
            html = cli.get(url)
            if html is None:
                continue
            try:
                page = page_commune(html)
            except ValueError as e:
                print(f"  page commune illisible {url} : {e}")
                continue
            if len(page["avis"]) < (page["total_reviews"] or 0):
                print(f"  {page['full_name']} : {len(page['avis'])} avis affiches sur {page['total_reviews']}")
            page.update(url=url, _source="villesavivre.fr", _batch_id=batch_id,
                        _date_collecte=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            out.write(json.dumps(page, ensure_ascii=False) + "\n")
            out.flush()
            nb_avis += len(page["avis"])
            if i % 50 == 0 or i == len(a_faire):
                print(f"[{i}/{len(a_faire)}] {nb_avis} avis")
    print(f"Termine : {args.out}")


if __name__ == "__main__":
    main()
