"""
Reconnaissance de villes-en-france.fr avant la collecte : estime le volume
d'avis (notes seules et commentaires rediges) sur les 34 932 communes du
sitemap, et verifie que chaque fiche donne bien le code INSEE.

Methode :
  - echantillon aleatoire uniforme de communes du sitemap -> moyenne par
    commune x nombre de communes = estimation sans biais du total
  - les 20 plus grandes villes a part : elles concentrent les commentaires,
    on les affiche pour juger la variance (non melangees a l'extrapolation)

Respecte le robots.txt (Allow: / ; /villes/ n'est pas interdit), User-Agent
identifiable, 1 requete toutes les ~1,5 s, arret si erreurs en serie.

Usage :
    python explore.py --n 80 --seed 42 [--out data/echantillon.jsonl]
"""

import argparse
import json
import random
import statistics
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from parser import parse_commune

USER_AGENT = "T-DAT-901-Epitech (usage pedagogique, projet Homepedia)"
SITEMAP_URL = "https://villes-en-france.fr/sitemap-villes.xml"
BASE = "https://villes-en-france.fr/villes/"
RATE_LIMIT_S = 1.5
JITTER_S = 0.5
MAX_ERREURS_CONSECUTIVES = 5

GRANDES_VILLES = [
    "ville-paris-75000", "ville-marseille-13000", "ville-lyon-69000", "ville-toulouse-31000",
    "ville-nice-06000", "ville-nantes-44000", "ville-montpellier-34000", "ville-strasbourg-67000",
    "ville-bordeaux-33000", "ville-lille-59000", "ville-rennes-35000", "ville-toulon-83000",
    "ville-reims-51100", "ville-le-havre-76600", "ville-grenoble-38000", "ville-dijon-21000",
    "ville-angers-49000", "ville-nimes-30000", "ville-clermont-ferrand-63000", "ville-brest-29200",
]

TRANCHES = [(0, 2_000), (2_000, 10_000), (10_000, 50_000), (50_000, 10**9)]


def session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def charger_sitemap(s: requests.Session) -> list[str]:
    r = s.get(SITEMAP_URL, timeout=30)
    r.raise_for_status()
    return [loc.text.strip() for loc in BeautifulSoup(r.content, "xml").find_all("loc")]


def visiter(s: requests.Session, urls: list[str], out) -> list[dict]:
    resultats, erreurs = [], 0
    for i, url in enumerate(urls, 1):
        try:
            r = s.get(url, timeout=20)
            r.raise_for_status()
            d = parse_commune(r.text)
            d["url"] = url
            erreurs = 0
        except (requests.RequestException, AttributeError) as e:
            erreurs += 1
            print(f"  [{i}/{len(urls)}] ERREUR {url} : {e}")
            if erreurs >= MAX_ERREURS_CONSECUTIVES:
                print("Trop d'erreurs consecutives : arret (blocage probable).")
                break
            continue
        nb_comm = len(d["commentaires"])
        print(f"  [{i}/{len(urls)}] {d['nom']} ({d['code_insee']}) pop={d['population']} "
              f"avis={d['nb_avis']} commentaires={nb_comm}")
        resultats.append(d)
        if out:
            out.write(json.dumps(d, ensure_ascii=False) + "\n")
        time.sleep(RATE_LIMIT_S + random.uniform(0, JITTER_S))
    return resultats


def nb_mots(c: dict) -> int:
    return sum(len((c.get(k) or "").split()) for k in ("texte", "points_positifs", "points_negatifs"))


def rapport(echantillon: list[dict], grandes: list[dict], nb_communes: int) -> None:
    print("\n" + "=" * 70 + "\nRAPPORT\n" + "=" * 70)
    n = len(echantillon)
    if not n:
        print("Echantillon vide.")
        return
    sans_insee = [d["url"] for d in echantillon + grandes if not d["code_insee"]]
    print(f"Fiches sans code INSEE : {len(sans_insee)}  {sans_insee[:5]}")

    avis = [d["nb_avis"] for d in echantillon]
    comm = [len(d["commentaires"]) for d in echantillon]
    print(f"\nEchantillon aleatoire : {n} communes sur {nb_communes}")
    print(f"  communes avec >= 1 avis        : {sum(a > 0 for a in avis)}/{n}")
    print(f"  communes avec >= 1 commentaire : {sum(c > 0 for c in comm)}/{n}")
    print(f"  avis / commune   : moy {statistics.mean(avis):.1f}  mediane {statistics.median(avis)}  max {max(avis)}")
    print(f"  comm. / commune  : moy {statistics.mean(comm):.2f}  mediane {statistics.median(comm)}  max {max(comm)}")
    print(f"  => total estime : ~{statistics.mean(avis) * nb_communes:,.0f} avis (notes), "
          f"~{statistics.mean(comm) * nb_communes:,.0f} commentaires rediges")

    print("\n  Par tranche de population (echantillon) :")
    for lo, hi in TRANCHES:
        t = [d for d in echantillon if d["population"] is not None and lo <= d["population"] < hi]
        if t:
            print(f"    {lo:>7,}-{hi if hi < 10**9 else '+':>7} hab. : {len(t):3d} communes, "
                  f"avis moy {statistics.mean(d['nb_avis'] for d in t):.1f}, "
                  f"comm. moy {statistics.mean(len(d['commentaires']) for d in t):.2f}")

    if grandes:
        print("\n20 plus grandes villes :")
        for d in sorted(grandes, key=lambda d: -(d["population"] or 0)):
            print(f"    {d['nom']:<18} avis={d['nb_avis']:4d} commentaires={len(d['commentaires']):4d} "
                  f"note={d['note_globale']}")
        print(f"  total commentaires : {sum(len(d['commentaires']) for d in grandes)}")

    tous = [c for d in echantillon + grandes for c in d["commentaires"]]
    if tous:
        mots = [nb_mots(c) for c in tous]
        annees = sorted({c["date"][-4:] for c in tous if c.get("date")})
        print(f"\nCommentaires vus : {len(tous)}")
        print(f"  avec note individuelle : {sum(c['note'] is not None for c in tous)}")
        print(f"  avec points +/- : {sum(bool(c['points_positifs'] or c['points_negatifs']) for c in tous)}")
        print(f"  mots / commentaire : mediane {statistics.median(mots)}  max {max(mots)}")
        print(f"  annees : {annees[0]} -> {annees[-1]}" if annees else "")
        print(f"  criteres notes : {sorted({k for d in echantillon + grandes for k in d['notes_criteres']})}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--n", type=int, default=80, help="taille de l'echantillon aleatoire")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--sans-grandes-villes", action="store_true")
    p.add_argument("--out", type=Path, help="JSONL des fiches parsees (optionnel)")
    args = p.parse_args()

    s = session()
    urls = charger_sitemap(s)
    print(f"{len(urls)} communes dans le sitemap.")
    grandes_urls = [] if args.sans_grandes_villes else [f"{BASE}{g}.html" for g in GRANDES_VILLES]
    reste = sorted(set(urls) - set(grandes_urls))
    echantillon_urls = random.Random(args.seed).sample(reste, args.n)

    out = None
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        out = args.out.open("w", encoding="utf-8")
    try:
        print(f"\nEchantillon aleatoire ({args.n}) :")
        echantillon = visiter(s, echantillon_urls, out)
        grandes = []
        if grandes_urls:
            print(f"\nGrandes villes ({len(grandes_urls)}) :")
            grandes = visiter(s, grandes_urls, out)
    finally:
        if out:
            out.close()
    rapport(echantillon, grandes, len(urls))


if __name__ == "__main__":
    main()
