"""
Collecte des étiquettes énergie (DPE) par commune : ADEME, jeu « DPE Logements existants (depuis juillet 2021) ».

Source : API ouverte data.ademe.fr, sans clé, Licence Ouverte 2.0. Le jeu complet compte plus de 16 millions de lignes ;
on demande à l'API les nombres de DPE par commune et par étiquette, un département à la fois (environ 100 requêtes).
Les DPE d'immeuble entier sont exclus : leurs appartements ont souvent leur propre DPE.

Sortie : data/lac/bronze/socio_eco/dpe/dpe_communes.jsonl, une ligne par département (réponse brute de l'API),
remplacé en entier à chaque exécution. Une réponse incomplète ou en erreur arrête la collecte, sans rien écrire.

Usage : python scraping/ademe/collecte.py
"""

import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

LAC = Path(__file__).resolve().parents[2] / "data" / "lac"
API = "https://data.ademe.fr/data-fair/api/v1/datasets/dpe03existant/values_agg"
SORTIE = LAC / "bronze" / "socio_eco" / "dpe" / "dpe_communes.jsonl"
PAUSE_S = 1.0
MAX_COMMUNES = 1000  # au-delà, total_other > 0 : la collecte s'arrête au lieu de perdre des communes


def departements():
    referentiel = LAC / "bronze/referentiel/communes.csv"
    if not referentiel.exists():
        raise SystemExit(f"{referentiel} absent : lancer d'abord python db/ovh.py envoyer --local")
    with referentiel.open(encoding="utf-8") as f:
        return sorted({r["code_departement"] for r in csv.DictReader(f) if r["code_departement"]})


def demander(session, departement):
    parametres = {"field": "code_insee_ban;etiquette_dpe", "agg_size": f"{MAX_COMMUNES};10",
                  "qs": f'code_departement_ban:"{departement}" AND NOT type_batiment:"immeuble"'}
    for pause in (0, 10, 30):
        time.sleep(PAUSE_S + pause)
        r = session.get(API, params=parametres, timeout=120)
        if r.status_code == 200:
            reponse = r.json()
            if reponse["total_other"] or any(c["total_other"] for c in reponse["aggs"]):
                raise SystemExit(f"{departement} : réponse tronquée par l'API, augmenter agg_size")
            return reponse
        print(f"  {departement} : HTTP {r.status_code} {r.text[:120]}", flush=True)
    raise SystemExit(f"{departement} : trois échecs, arrêt")


def main():
    session = requests.Session()
    session.headers["User-Agent"] = "collecte-donnees-ouvertes/1.0 (projet etudiant)"
    collecte = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lignes = []
    for d in departements():
        reponse = demander(session, d)
        lignes.append(json.dumps({"code_departement": d, "_date_collecte": collecte, "reponse": reponse},
                                 ensure_ascii=False))
        print(f"{d} : {reponse['total']} DPE, {len(reponse['aggs'])} communes", flush=True)
    SORTIE.parent.mkdir(parents=True, exist_ok=True)
    SORTIE.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    print(f"{len(lignes)} départements écrits dans {SORTIE}")


if __name__ == "__main__":
    main()
