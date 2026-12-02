"""
Collecte des fils "vivre / habiter" des forums Routard -> couche bronze du
domaine avis.

Une ligne JSONL = un fil complet : metadonnees (titre, sous-categorie,
region, commune trouvee dans le titre, cf. explore.py) + tous ses messages
(id, numero, date, auteur, reponse a, HTML "cooked" tel que servi, texte).

Discourse renvoie les 20 premiers messages dans /t/<id>.json ; les suivants
sont demandes par paquets de 20 via /t/<id>/posts.json?post_ids[]=...

Regles : memes que explore.py (robots.txt respecte, User-Agent identifiable,
~1 requete/s, arret apres 5 erreurs consecutives). Reprise : les fils deja
presents dans le fichier de sortie sont sautes.

Usage :
    python collecte.py [--limite 50]
Sortie par defaut : data/lac/bronze/avis/routard/fils.jsonl
"""

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup

from explore import (BASE, CATEGORIE_REGION, MOTS_TOURISME, MOTS_VIVRE, Client, commune_du_titre,
                     index_communes, lister_fils)

RACINE = Path(__file__).resolve().parents[2]
SORTIE_DEFAUT = RACINE / "data/lac/bronze/avis/routard/fils.jsonl"
PAQUET = 20


def deja_collectes(sortie: Path) -> set[int]:
    if not sortie.exists():
        return set()
    with sortie.open(encoding="utf-8") as f:
        return {json.loads(l)["fil_id"] for l in f if l.strip()}


def message(p: dict) -> dict:
    cooked = p.get("cooked") or ""
    soup = BeautifulSoup(cooked, "lxml")
    for citation in soup.find_all("aside", class_="quote"):  # le texte cite appartient a un autre message
        citation.decompose()
    return {
        "post_id": p["id"],
        "numero": p.get("post_number"),
        "date": p.get("created_at"),
        "auteur": p.get("username"),
        "reponse_a": p.get("reply_to_post_number"),
        "cooked": cooked,
        "texte": soup.get_text("\n", strip=True),
    }


def lire_fil_complet(cli: Client, fil_id: int) -> list[dict] | None:
    j = cli.json(f"{BASE}/t/{fil_id}.json")
    if not j:
        return None
    flux = j["post_stream"]
    posts = {p["id"]: p for p in flux["posts"]}
    manquants = [pid for pid in flux.get("stream", []) if pid not in posts]
    for i in range(0, len(manquants), PAQUET):
        ids = "&".join(f"post_ids[]={pid}" for pid in manquants[i:i + PAQUET])
        suite = cli.json(f"{BASE}/t/{fil_id}/posts.json?{ids}")
        if suite is None:
            # Paquet en échec (503...) : le fil n'est pas écrit, la prochaine reprise le recollectera en entier
            print(f"  fil {fil_id} incomplet, non enregistré")
            return None
        for p in suite.get("post_stream", {}).get("posts", []):
            posts[p["id"]] = p
    return [message(p) for p in sorted(posts.values(), key=lambda p: p.get("post_number") or 0)]


def rattacher(sortie: Path, index: dict, re_noms: re.Pattern) -> None:
    """Réécrit code_insee_titre / commune_titre avec la règle actuelle de commune_du_titre (fichier temporaire puis
    remplacement : le fichier d'origine reste intact en cas d'erreur)."""
    tmp = sortie.with_suffix(".jsonl.tmp")
    changes = total = 0
    with sortie.open(encoding="utf-8") as f, tmp.open("w", encoding="utf-8") as out:
        for l in f:
            if not l.strip():
                continue
            fil = json.loads(l)
            commune = commune_du_titre(fil["titre"], index, re_noms)
            code = commune[0] if commune else None
            changes += code != fil.get("code_insee_titre")
            total += 1
            fil.update(code_insee_titre=code, commune_titre=commune[1] if commune else None)
            out.write(json.dumps(fil, ensure_ascii=False) + "\n")
    tmp.replace(sortie)
    print(f"{changes}/{total} fils rattaches differemment : {sortie}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--limite", type=int, help="nombre max de fils a collecter dans ce lancement")
    p.add_argument("--out", type=Path, default=SORTIE_DEFAUT)
    p.add_argument("--rattacher", action="store_true",
                   help="recalcule seulement la commune du titre des fils deja collectes (pas de collecte)")
    args = p.parse_args()

    index = index_communes()
    re_noms = re.compile(r"\b(" + "|".join(sorted(map(re.escape, index), key=len, reverse=True)) + r")\b")
    if args.rattacher:
        rattacher(args.out, index, re_noms)
        return
    cli = Client()
    cats = cli.json(f"{BASE}/categories.json?include_subcategories=true")
    france = next(c for c in cats["category_list"]["categories"] if c["slug"] == "france")

    retenus = []
    for sc in france.get("subcategory_list", []):
        for f in lister_fils(cli, sc["slug"], sc["id"]):
            if MOTS_VIVRE.search(f["title"]) and not MOTS_TOURISME.search(f["title"]):
                retenus.append((sc["slug"], f))
    faits = deja_collectes(args.out)
    a_faire = [(slug, f) for slug, f in retenus if f["id"] not in faits][: args.limite]
    print(f"{len(retenus)} fils retenus, {len(faits)} deja collectes, {len(a_faire)} a faire")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    batch_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    nb_msg = 0
    with args.out.open("a", encoding="utf-8") as out:
        for i, (slug, f) in enumerate(a_faire, 1):
            messages = lire_fil_complet(cli, f["id"])
            if messages is None:
                continue
            commune = commune_du_titre(f["title"], index, re_noms)
            out.write(json.dumps({
                "fil_id": f["id"], "titre": f["title"], "url": f"{BASE}/t/{f['slug']}/{f['id']}",
                "categorie": slug, "code_region": CATEGORIE_REGION.get(slug),
                "code_insee_titre": commune[0] if commune else None,
                "commune_titre": commune[1] if commune else None,
                "cree_le": f.get("created_at"), "nb_messages_annonce": f.get("posts_count"),
                "messages": messages,
                "_source": "routard.com/forums", "_batch_id": batch_id,
                "_date_collecte": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }, ensure_ascii=False) + "\n")
            out.flush()
            nb_msg += len(messages)
            if i % 25 == 0 or i == len(a_faire):
                print(f"[{i}/{len(a_faire)}] {nb_msg} messages")
    print(f"Termine : {args.out}")


if __name__ == "__main__":
    main()
