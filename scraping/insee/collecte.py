"""
Collecte INSEE (API Melodi) -> couche bronze du domaine socio-éco.

Source : API Melodi de l'INSEE (https://api.insee.fr/melodi), ouverte, sans clé. On n'utilise pas les fichiers
complets (/melodi/file : 30 à 120 Mo par jeu, toutes années et tous zonages, ~50 Ko/s mesurés) mais l'API de
données filtrée (/melodi/data/<jeu>) : communes demandées par paquets, dernière année seulement, total des deux
sexes quand le jeu a cette dimension.

Jeux (JEUX) : revenus et pauvreté (Filosofi 2023), population, activité et chômage, logement, diplômes
(recensement 2023), équipements (BPE 2025), population de 2017 (pour la croissance).

Une ligne JSONL = une réponse de l'API telle que reçue (observations brutes) + jeu, niveau, codes demandés,
filtres, date de collecte, lot. L'aplatissement et le choix des mesures se font à l'étape argent.

Niveaux : commune par défaut. Les effectifs du recensement et de la BPE s'additionnent des communes vers le
département et la région ; pas les médianes ni les taux de pauvreté de Filosofi, collectés donc aussi
directement aux niveaux département et région (--niveau departement / region, fichier <jeu>_<niveau>.jsonl).

Règles : ~1 requête toutes les 2 s (quota anonyme de l'API), pas de parallélisme, pauses croissantes en cas
d'erreur, arrêt après 5 échecs consécutifs. Reprise : les (jeu, commune) déjà collectés sont sautés.

Usage :
    python collecte.py --echantillon 500 [--seed 42]   # tirage aléatoire + communes qui ont des avis
    python collecte.py                                 # toutes les communes du référentiel (~35 000)
    python collecte.py --jeux DS_FILOSOFI_CC --communes 44109,35238
    python collecte.py --jeux DS_FILOSOFI_CC --niveau departement   # puis --niveau region
Sortie par défaut : data/lac/bronze/socio_eco/insee/<jeu>.jsonl (communes), <jeu>_<niveau>.jsonl sinon
"""

import argparse
import csv
import json
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

RACINE = Path(__file__).resolve().parents[2]
LAC = RACINE / "data" / "lac"
API = "https://api.insee.fr/melodi/data"
USER_AGENT = "Homepedia/1.0 (projet etudiant Epitech, collecte INSEE Melodi)"
PAUSE_S = 2.0
PAUSES_ESSAIS = [0, 10, 30, 60]  # secondes avant chaque essai
MAX_ERREURS_CONSECUTIVES = 5
# Territoires par requête, selon le nombre d'observations par commune et par jeu (mesuré sur l'échantillon) : une
# réponse sous MAX_RESULTATS évite la pagination ; 200 codes au plus (longueur de l'URL)
CODES_PAR_REQUETE = {"DS_FILOSOFI_CC": 200, "DS_RP_POPULATION_PRINC": 200, "DS_RP_DIPLOMES_PRINC": 200,
                     "DS_BPE": 100, "DS_RP_EMPLOI_LR_PRINC": 80, "DS_RP_LOGEMENT_PRINC": 80,
                     "DS_RP_POPULATION_2017": 200}
PREFIXE_GEO = {"commune": "COM", "departement": "DEP", "region": "REG"}
RE_CODES = re.compile(r'"(?:codes|communes)": \[([^\]]*)\]')
RE_INCONNU = re.compile(r"Aucun territoire trouv\S* pour [A-Z]+-([0-9AB]+)")


def est_arrondissement(code: str) -> bool:
    """Arrondissements municipaux de Paris, Lyon, Marseille : dans le référentiel (DVF les utilise), mais pas des
    communes pour l'INSEE (la commune entière, 75056 / 69123 / 13055, est collectée)."""
    return ("75101" <= code <= "75120") or ("69381" <= code <= "69389") or ("13201" <= code <= "13216")
MAX_RESULTATS = 10000

# jeu -> filtres fixes (dernière année ; SEX=_T si le jeu a cette dimension)
JEUX = {
    "DS_FILOSOFI_CC": {"TIME_PERIOD": "2023"},
    "DS_RP_POPULATION_PRINC": {"TIME_PERIOD": "2023", "SEX": "_T"},
    "DS_RP_EMPLOI_LR_PRINC": {"TIME_PERIOD": "2023", "SEX": "_T"},
    "DS_RP_LOGEMENT_PRINC": {"TIME_PERIOD": "2023"},
    "DS_RP_DIPLOMES_PRINC": {"TIME_PERIOD": "2023", "SEX": "_T"},
    "DS_BPE": {"TIME_PERIOD": "2025"},
    # Population totale au recensement de 2017, sur les communes actuelles : croissance 2017-2023
    "DS_RP_POPULATION_2017": {"TIME_PERIOD": "2017", "SEX": "_T", "AGE": "_T"},
}
# Nom du jeu dans l'API quand il diffère du nôtre (même jeu, autre année)
JEU_API = {"DS_RP_POPULATION_2017": "DS_RP_POPULATION_PRINC"}


class Client:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        self.erreurs = 0

    def get(self, url, params=None) -> dict | None:
        """Réponse JSON ; {"inconnu": code} si l'API ne connaît pas un territoire demandé ; None après échecs."""
        for essai, pause in enumerate(PAUSES_ESSAIS):
            time.sleep(PAUSE_S + pause)
            try:
                r = self.s.get(url, params=params, timeout=120)
                if r.status_code == 200:
                    self.erreurs = 0
                    return r.json()
                m = RE_INCONNU.search(r.text) if r.status_code == 400 else None
                if m:
                    return {"inconnu": m.group(1)}
                erreur = f"HTTP {r.status_code} {r.text[:120]}"
            except (requests.RequestException, ValueError) as e:
                erreur = repr(e)[:160]
            print(f"  essai {essai + 1}/{len(PAUSES_ESSAIS)} : {erreur}")
        self.erreurs += 1
        if self.erreurs >= MAX_ERREURS_CONSECUTIVES:
            raise SystemExit("Trop d'erreurs consécutives : arrêt. Relancer reprend ici.")
        return None


def codes_referentiel(colonne: str = "code_insee") -> list[str]:
    with (LAC / "bronze/referentiel/communes.csv").open(encoding="utf-8") as f:
        return sorted({r[colonne] for r in csv.DictReader(f) if r[colonne]})


def communes_avec_avis() -> list[str]:
    """Communes rattachées par la couche argent des avis (pour croiser avis et socio-éco) ; vide si absente."""
    dossier = LAC / "argent/avis"
    if not dossier.exists():
        return []
    import pandas as pd
    a = pd.read_parquet(dossier, columns=["niveau_geo", "code_insee"])
    return sorted(a.loc[a["niveau_geo"] == "commune", "code_insee"].dropna().unique())


def deja_collectees(fichier: Path) -> set[str]:
    """Codes déjà collectés ; ligne par ligne, seuls les codes sont gardés (fichiers de plusieurs centaines de Mo)."""
    faits = set()
    if not fichier.exists():
        return faits
    with fichier.open(encoding="utf-8") as f:
        for l in f:
            # Ligne tronquée par un arrêt en cours d'écriture (pas de « } » final) : ses codes seront redemandés
            if not l.rstrip().endswith("}"):
                print(f"  {fichier.name} : ligne incomplète ignorée")
                continue
            m = RE_CODES.search(l, 0, 20000)  # les codes sont en tête de ligne ; « communes » : lots du 03/12/2026
            faits.update(json.loads(f"[{m.group(1)}]") if m else [])
    return faits


def collecter(cli: Client, jeu: str, niveau: str, codes: list[str], out, batch_id: str) -> tuple[int, int]:
    """(observations, requêtes en échec) pour un paquet de codes géographiques, pages suivies."""
    url, n, page = f"{API}/{JEU_API.get(jeu, jeu)}", 0, 1
    while True:
        params = ([("GEO", f"{PREFIXE_GEO[niveau]}-{c}") for c in codes] + list(JEUX[jeu].items())
                  + [("maxResult", MAX_RESULTATS), ("page", page)])
        j = cli.get(url, params)
        if j is None:
            return n, 1
        if "inconnu" in j:  # territoire inconnu de l'API (autre millésime du COG) : retiré, paquet redemandé
            print(f"  {j['inconnu']} inconnu de l'API {jeu} : retiré du paquet")
            codes = [c for c in codes if c != j["inconnu"]]
            if not codes:
                return n, 0
            continue
        obs = j.get("observations") or []
        out.write(json.dumps({"jeu": jeu, "niveau": niveau, "codes": codes, "filtres": JEUX[jeu], "page": page,
                              "observations": obs, "_source": "insee-melodi",
                              "_date_collecte": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "_batch_id": batch_id}, ensure_ascii=False) + "\n")
        out.flush()
        n += len(obs)
        if len(obs) < MAX_RESULTATS:
            return n, 0
        page += 1


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--echantillon", type=int, help="tirage aléatoire de N communes (+ communes qui ont des avis)")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--communes", help="codes INSEE séparés par des virgules (remplace le tirage)")
    p.add_argument("--jeux", default=",".join(JEUX), help="jeux Melodi séparés par des virgules")
    p.add_argument("--niveau", choices=list(PREFIXE_GEO), default="commune")
    p.add_argument("--out", type=Path, default=LAC / "bronze/socio_eco/insee")
    args = p.parse_args()

    if args.communes:
        communes = args.communes.split(",")
    elif args.niveau != "commune":
        communes = codes_referentiel({"departement": "code_departement", "region": "code_region"}[args.niveau])
    else:
        communes = [c for c in codes_referentiel() if not est_arrondissement(c)]
        if args.echantillon:
            avis = [c for c in communes_avec_avis() if c in set(communes)]
            reste = sorted(set(communes) - set(avis))
            communes = avis + sorted(random.Random(args.seed).sample(reste, min(args.echantillon, len(reste))))
            print(f"échantillon : {len(avis)} communes avec avis + {min(args.echantillon, len(reste))} tirées")
    jeux = args.jeux.split(",")
    inconnus = set(jeux) - set(JEUX)
    if inconnus:
        raise SystemExit(f"jeux inconnus : {inconnus} (connus : {list(JEUX)})")

    args.out.mkdir(parents=True, exist_ok=True)
    batch_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cli, echecs = Client(), []
    for jeu in jeux:
        fichier = args.out / (f"{jeu}.jsonl" if args.niveau == "commune" else f"{jeu}_{args.niveau}.jsonl")
        faites = deja_collectees(fichier)
        a_faire = [c for c in communes if c not in faites]
        print(f"{jeu} ({args.niveau}) : {len(communes)} codes, {len(faites)} déjà collectés, {len(a_faire)} à faire")
        total = 0
        with fichier.open("a", encoding="utf-8") as out:
            taille = CODES_PAR_REQUETE[jeu]
            for i in range(0, len(a_faire), taille):
                paquet = a_faire[i:i + taille]
                n, ko = collecter(cli, jeu, args.niveau, paquet, out, batch_id)
                total += n
                echecs += [(jeu, paquet[0])] if ko else []
                print(f"  {min(i + taille, len(a_faire))}/{len(a_faire)} codes, {total} obs", flush=True)
    if echecs:
        print(f"{len(echecs)} paquets en échec (relancer reprend) : {echecs[:5]}")


if __name__ == "__main__":
    main()
