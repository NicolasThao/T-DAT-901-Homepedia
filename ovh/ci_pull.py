"""Pull de `master` dans le dépôt d'actions DPE d'un projet Data Platform, sans déployer (pas de Play).

Équivaut à la flèche ↓ du panneau Versions de la console. Le code arrive dans la version en édition
(« HEAD ») ; la version déployée, celle qu'exécutent les jobs, ne change pas : chacun clique Play quand il veut.

Entrées (variables d'environnement) :
    DP_URL        https://<sous-domaine>.eu.dataplatform.ovh.net
    DP_REPO_ID    id du dépôt d'actions (URL de la console : ...actions?repositoryActive=<id>)
    DP_KEY        clé API d'un compte de service du projet
    DP_SECRET     secret associé

Routes :
    POST /iam/login                         documentée (developers-api-authentication)
    GET  /dpe/v3/repositories/<id>/versions NON documentée, lue dans le code de la console le 2026-12-04
    POST /dpe/v3/repositories/<id>/pull     NON documentée, idem ; corps {"repository_version": <id de HEAD>}
OVHcloud peut les changer sans préavis : en cas d'échec, refaire le pull à la main (flèche ↓).

⚠️ Un pull efface les changements non commités du dépôt sur la plateforme : on ne modifie jamais le code
des actions dans la console, seulement dans Git.
"""

import json
import os
import sys
import urllib.error
import urllib.request


def appel(methode, url, corps=None, jeton=None):
    donnees = json.dumps(corps).encode() if corps is not None else None
    req = urllib.request.Request(url, data=donnees, method=methode)
    req.add_header("Content-Type", "application/json")
    if jeton:
        req.add_header("Authorization", f"Bearer {jeton}")
    try:
        with urllib.request.urlopen(req, timeout=120) as rep:
            texte = rep.read().decode() or "null"
    except urllib.error.HTTPError as e:
        sys.exit(f"{methode} {url} -> HTTP {e.code} : {e.read().decode()[:500]}")
    return json.loads(texte)


def version_head(reponse):
    """La version en édition d'un dépôt relié à Git s'appelle « HEAD » (code de la console)."""
    versions = reponse.get("versions", reponse) if isinstance(reponse, dict) else reponse
    for v in versions or []:
        if v.get("name") == "HEAD" or v.get("display_name") == "HEAD":
            return v["_id"]
    noms = [v.get("name") or v.get("display_name") for v in versions or []]
    sys.exit(f"pas de version HEAD dans le dépôt (versions : {noms}) ; dépôt bien relié à Git ?")


def main():
    url = os.environ["DP_URL"].rstrip("/")
    depot = os.environ["DP_REPO_ID"]

    login = appel("POST", f"{url}/iam/login", {
        "auth_mode": "apikey",
        "apikey": os.environ["DP_KEY"],
        "secretkey": os.environ["DP_SECRET"],
        "app_id": "forepaas",
    })
    jeton = login.get("token") or sys.exit("pas de jeton dans la réponse de /iam/login")

    head = version_head(appel("GET", f"{url}/dpe/v3/repositories/{depot}/versions", jeton=jeton))
    appel("POST", f"{url}/dpe/v3/repositories/{depot}/pull", {"repository_version": head}, jeton=jeton)
    print(f"pull OK : dépôt {depot} sur {url} (version en édition {head}). Rien n'est déployé : Play à faire.")


if __name__ == "__main__":
    main()
