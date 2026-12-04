"""Vérifie que le code des actions DPE (actions/*/forepaas.json, champ params.content) est identique
aux fichiers sources de pipelines/. La plateforme exécute params.content, pas pipelines/ : un écart veut dire
qu'on déploierait l'ancien code.

    python ovh/verif_actions.py            # code 1 si un écart
"""

import json
import pathlib
import sys

RACINE = pathlib.Path(__file__).resolve().parent.parent

# action (dossier de actions/) -> fichier source
SOURCES = {
    "prix_bronze_argent": "pipelines/prix/bronze_vers_argent.py",
    "prix_argent_or": "pipelines/prix/argent_vers_or.py",
    "prix_controles": "pipelines/prix/controles.py",
}


def normaliser(texte):
    return texte.replace("\r\n", "\n")


def main():
    ecarts = []
    actions = sorted(p.parent.name for p in RACINE.glob("actions/*/forepaas.json"))
    for action in actions:
        source = SOURCES.get(action)
        if source is None:
            ecarts.append(f"{action} : aucune source déclarée dans SOURCES (ovh/verif_actions.py)")
            continue
        contenu = json.loads((RACINE / "actions" / action / "forepaas.json").read_text(encoding="utf-8"))
        code = contenu.get("params", {}).get("content", "")
        attendu = (RACINE / source).read_text(encoding="utf-8")
        statut = "OK" if normaliser(code) == normaliser(attendu) else "ÉCART"
        print(f"{statut:5} {action} <-> {source}")
        if statut != "OK":
            ecarts.append(f"{action} : params.content différent de {source}")
    for action in sorted(set(SOURCES) - set(actions)):
        ecarts.append(f"{action} : déclarée dans SOURCES mais absente de actions/")
    if ecarts:
        print("\n".join(["", "Écarts :"] + ecarts))
        sys.exit(1)


if __name__ == "__main__":
    main()
