"""
Collecte de l'exposition des maisons au retrait-gonflement des argiles, par commune : SDES (ministère de la Transition
écologique), fichier « Exposition au RGA 2019 » (zonage BRGM 2019, maisons Fideli 2017, traitement 2021), Licence Ouverte.
Un zonage plus récent est annoncé pour 2026 ; aucun fichier officiel par commune n'a été trouvé (2026-12-31).

Sortie : data/lac/bronze/socio_eco/argiles/sdes_rga_2021.xlsx (9 Mo), le fichier tel que publié.
Usage : python scraping/sdes/collecte.py
"""

from pathlib import Path

import requests

URL = "https://www.statistiques.developpement-durable.gouv.fr/media/4553/download?inline"
SORTIE = Path(__file__).resolve().parents[2] / "data/lac/bronze/socio_eco/argiles/sdes_rga_2021.xlsx"


def main():
    r = requests.get(URL, timeout=120, headers={"User-Agent": "collecte-donnees-ouvertes/1.0 (projet etudiant)"})
    r.raise_for_status()
    if not r.content.startswith(b"PK"):  # un xlsx est une archive zip ; sinon, page d'erreur en HTML
        raise SystemExit(f"réponse inattendue : {r.headers.get('content-type')}, rien écrit")
    SORTIE.parent.mkdir(parents=True, exist_ok=True)
    SORTIE.write_bytes(r.content)
    print(f"{len(r.content) / 1e6:.1f} Mo écrits dans {SORTIE}")


if __name__ == "__main__":
    main()
