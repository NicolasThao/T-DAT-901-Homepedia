"""Vérifie que le code de chaque action DPE (actions/*/forepaas.json, champ params.content) est identique
à un fichier source de pipelines/ ou scraping/. La plateforme exécute params.content, pas ces fichiers : un écart veut dire
qu'on déploierait l'ancien code.

La source de chaque action est trouvée automatiquement (fichier de pipelines/ ou scraping/ au contenu identique) :
ajouter une action ne demande pas de modifier ce script.

    python ovh/verif_actions.py            # code 1 si une action ne correspond à aucun fichier
"""

import difflib
import json
import pathlib
import sys

RACINE = pathlib.Path(__file__).resolve().parent.parent
# Code des actions : étapes Spark (pipelines/) et collecteurs exécutés en action Custom (scraping/)
DOSSIERS_SOURCES = ("pipelines", "scraping")


def normaliser(texte):
    return texte.replace("\r\n", "\n")


def code_action(fichier):
    """Code exécuté par l'action : params.content (actions Custom PySpark) ou, s'il est vide, le fichier
    params.filename rangé à côté de forepaas.json (actions Custom Python, constaté au push du 2026-12-04)."""
    params = json.loads(fichier.read_text(encoding="utf-8")).get("params", {})
    if params.get("content"):
        return normaliser(params["content"])
    a_cote = fichier.parent / (params.get("filename") or "")
    return normaliser(a_cote.read_text(encoding="utf-8")) if params.get("filename") and a_cote.is_file() else ""


def main():
    sources = {
        p.relative_to(RACINE).as_posix(): normaliser(p.read_text(encoding="utf-8"))
        for dossier in DOSSIERS_SOURCES for p in sorted(RACINE.glob(f"{dossier}/**/*.py"))
    }
    ecarts = []
    for fichier in sorted(RACINE.glob("actions/*/forepaas.json")):
        action = fichier.parent.name
        code = code_action(fichier)
        identiques = [chemin for chemin, texte in sources.items() if texte == code]
        if identiques:
            print(f"OK    {action} <-> {', '.join(identiques)}")
            continue
        # Aucun fichier identique : indiquer le plus proche pour aider à corriger
        proche = max(sources, key=lambda c: difflib.SequenceMatcher(None, sources[c], code).quick_ratio(),
                     default=None)
        print(f"ÉCART {action}")
        ecarts.append(f"{action} : aucun fichier de pipelines/ ou scraping/ identique au code de l'action"
                      + (f" (le plus proche : {proche} ; resynchroniser l'un ou l'autre)" if proche else ""))
    if ecarts:
        print("\n".join(["", "Écarts :"] + ecarts))
        sys.exit(1)


if __name__ == "__main__":
    main()
