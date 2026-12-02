"""
Collecte Reddit (subreddits de villes et regions francaises) -> couche bronze du domaine avis.

Source : API publique d'Arctic Shift (https://arctic-shift.photon-reddit.com), archive des donnees publiques de
Reddit (successeur de Pushshift). Pas de scraping de reddit.com.

1. posts : tous les posts de chaque subreddit, pagines par date (100 par requete) ;
2. commentaires : seulement pour les posts qui parlent de cadre de vie (MOTS_CADRE_DE_VIE dans le titre ou le
   texte) et ont au moins --min-commentaires commentaires ; l'arbre complet d'un post en une requete
   (/api/comments/tree), aplati.

Le subreddit donne la commune (SUBREDDITS : code INSEE) ou la region (code INSEE de region).

Regles : service gratuit, on reste lent (~1 requete/s) et on borne chaque requete de posts a une fenetre de
FENETRE_JOURS (requetes plus legeres pour le serveur) ; reponse "Timeout. Maybe slow down" -> pauses croissantes
(PAUSES_ESSAIS) ; un subreddit dont une page reste en echec est signale INCOMPLET (jamais pris pour la fin des
donnees) ; arret apres 5 echecs consecutifs. Reprise : posts deja collectes (par subreddit, on repart du dernier
created_utc) et commentaires deja collectes (par post) sautes : relancer complete un subreddit INCOMPLET.

Usage :
    python collecte.py --subreddits Nantes,rennes [--posts-seulement] [--min-commentaires 3]
Sortie par defaut : data/lac/bronze/avis/reddit/posts.jsonl et commentaires.jsonl
"""

import argparse
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

API = "https://arctic-shift.photon-reddit.com/api"
USER_AGENT = "T-DAT-901-Epitech (usage pedagogique, projet Homepedia)"
RACINE = Path(__file__).resolve().parents[2]
SORTIE_DEFAUT = RACINE / "data/lac/bronze/avis/reddit"
PAUSE_S = 1.0
DEBUT_REDDIT = 1104537600  # 2005-01-01 (l API refuse after=0)
FENETRE_JOURS = 90
LIMITE_PAGE = 100  # maximum de l'API par requete
PAUSES_ESSAIS = [1, 10, 30, 60, 120]  # secondes avant chaque essai
MAX_ERREURS_CONSECUTIVES = 5
CHAMPS_POST = "id,subreddit,created_utc,title,selftext,author,score,num_comments,link_flair_text"  # URL : reddit.com/r/<sub>/comments/<id>

# subreddit -> (niveau_geo, code INSEE). Volumes : docs/point_equipe.md (sources d'avis retenues)
SUBREDDITS = {
    "paris": ("commune", "75056"), "Lyon": ("commune", "69123"), "toulouse": ("commune", "31555"),
    "strasbourg": ("commune", "67482"), "lille": ("commune", "59350"), "Nantes": ("commune", "44109"),
    "montpellier": ("commune", "34172"), "bordeaux": ("commune", "33063"), "grenoble": ("commune", "38185"),
    "nicefrance": ("commune", "06088"), "rennes": ("commune", "35238"), "Caen": ("commune", "14118"),
    "Nancy": ("commune", "54395"), "Rouen": ("commune", "76540"), "Orleans": ("commune", "45234"),
    "metz": ("commune", "57463"), "Dijon": ("commune", "21231"), "annecy": ("commune", "74010"),
    "reims": ("commune", "51454"), "Limoges": ("commune", "87085"), "Toulon": ("commune", "83137"),
    "Perpignan": ("commune", "66136"), "Poitiers": ("commune", "86194"), "Besancon": ("commune", "25056"),
    "Brest": ("commune", "29019"), "angers": ("commune", "49007"), "marseille": ("commune", "13055"),
    "Bretagne": ("region", "53"), "Normandie": ("region", "28"), "Alsace": ("region", "44"),
    "Occitanie": ("region", "76"),
}

MOTS_CADRE_DE_VIE = re.compile(
    r"\b(quartiers?|habiter|habite|vivre|d[ée]m[ée]nag\w*|emm[ée]nag\w*|s'installer|installer|logements?|loyers?|"
    r"appart\w*|colocation|voisin\w*|s[ée]curit[ée]|ins[ée]curit[ée]|agression\w*|cambriol\w*|deal\w*|"
    r"bruit\w*|nuisances?|propret[ée]|sale|ambiance|tram\w*|bus|m[ée]tro|transports?|[ée]coles?|"
    r"coll[eè]ges?|lyc[ée]es?|cadre de vie|qualit[ée] de vie|o[uù] vivre|o[uù] habiter)\b",
    re.IGNORECASE,
)


class Client:
    def __init__(self) -> None:
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        self.erreurs = 0

    def json(self, chemin: str, params: dict) -> dict | None:
        for essai, pause in enumerate(PAUSES_ESSAIS):
            time.sleep(pause * PAUSE_S)
            try:
                r = self.s.get(f"{API}/{chemin}", params=params, timeout=120)
                j = r.json()
                if r.status_code == 200 and not j.get("error"):
                    self.erreurs = 0
                    return j
                erreur = j.get("error") or r.status_code
            except (requests.RequestException, ValueError) as e:
                erreur = e
            print(f"  essai {essai + 1}/{len(PAUSES_ESSAIS)} {chemin} {params} : {erreur}")
        self.erreurs += 1
        if self.erreurs >= MAX_ERREURS_CONSECUTIVES:
            raise SystemExit("Trop d'erreurs consecutives : arret. Relancer reprend ici.")
        return None


def etat_posts(fichier: Path) -> tuple[dict[str, int], list[dict]]:
    """Dernier created_utc par subreddit + posts deja collectes."""
    dernier, posts = {}, []
    if fichier.exists():
        with fichier.open(encoding="utf-8") as f:
            for l in f:
                if l.strip():
                    p = json.loads(l)
                    posts.append(p)
                    dernier[p["subreddit_demande"]] = max(dernier.get(p["subreddit_demande"], 0), p["created_utc"])
    return dernier, posts


def collecter_posts(cli: Client, sub: str, apres: int, out, batch_id: str,
                    deja_vus: set[str] = frozenset()) -> tuple[int, bool]:
    """(posts ajoutes, complet). Fenetres de FENETRE_JOURS jusqu'a maintenant ; 100 posts max par requete."""
    n, maintenant = 0, int(time.time())
    vus = set(deja_vus)
    while apres < maintenant:
        avant = min(apres + FENETRE_JOURS * 86400, maintenant)
        j = cli.json("posts/search", {"subreddit": sub, "limit": LIMITE_PAGE, "sort": "asc", "after": apres,
                                      "before": avant, "fields": CHAMPS_POST})
        if j is None:
            return n, False
        page = j.get("data") or []
        if len(page) < LIMITE_PAGE:
            suivant = avant  # fenetre epuisee : la suivante
        else:
            # Page pleine : on repart une seconde avant le dernier post, pour ne pas perdre les posts de la meme
            # seconde que after soit inclusif ou exclusif ; les doublons sont ecartes par id. Si la page n'apporte
            # rien de nouveau (plus de LIMITE_PAGE posts dans la meme seconde), on avance quand meme.
            dernier = max(p["created_utc"] for p in page)
            suivant = dernier - 1 if dernier - 1 > apres else dernier + 1
        posts = [p for p in page if p["id"] not in vus]
        vus.update(p["id"] for p in page)
        if not posts and len(page) == LIMITE_PAGE:
            suivant = max(suivant, max(p["created_utc"] for p in page) + 1)
        apres = suivant
        if not posts:
            continue
        for p in posts:
            niveau, code = SUBREDDITS[sub]
            p.update(subreddit_demande=sub, niveau_geo=niveau, code_geo=code, _source="arctic-shift",
                     _batch_id=batch_id, _date_collecte=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            out.write(json.dumps(p, ensure_ascii=False) + "\n")
        out.flush()
        n += len(posts)
        if n % 2000 < 100:
            print(f"  {sub} : {n} posts (jusqu'au {datetime.fromtimestamp(apres, timezone.utc):%Y-%m-%d})")
    return n, True


def aplatir(noeuds: list, post_id: str) -> list[dict]:
    sortie, pile = [], list(noeuds)
    while pile:
        n = pile.pop()
        if n.get("kind") != "t1":
            continue
        d = n["data"]
        sortie.append({k: d.get(k) for k in ("id", "parent_id", "created_utc", "body", "author", "score")}
                      | {"post_id": post_id})
        rep = d.get("replies")
        if isinstance(rep, dict):
            pile += rep.get("data", {}).get("children", [])
    return sortie


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--subreddits", help="liste separee par des virgules (defaut : tous ceux de SUBREDDITS)")
    p.add_argument("--posts-seulement", action="store_true")
    p.add_argument("--min-commentaires", type=int, default=3)
    p.add_argument("--out", type=Path, default=SORTIE_DEFAUT)
    args = p.parse_args()
    subs = args.subreddits.split(",") if args.subreddits else list(SUBREDDITS)
    inconnus = [s for s in subs if s not in SUBREDDITS]
    if inconnus:
        raise SystemExit(f"subreddits sans rattachement geographique : {inconnus} (completer SUBREDDITS)")

    args.out.mkdir(parents=True, exist_ok=True)
    f_posts, f_comm = args.out / "posts.jsonl", args.out / "commentaires.jsonl"
    cli = Client()
    batch_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    dernier, anciens = etat_posts(f_posts)
    # Reprise : on repart de la date du dernier post collecte, en ecartant ceux deja ecrits
    ids_par_sub = {}
    for p in anciens:
        ids_par_sub.setdefault(p["subreddit_demande"], set()).add(p["id"])
    incomplets = []
    with f_posts.open("a", encoding="utf-8") as out:
        for sub in subs:
            n, complet = collecter_posts(cli, sub, dernier.get(sub, DEBUT_REDDIT) - 1, out, batch_id,
                                         ids_par_sub.get(sub, set()))
            print(f"{sub} : {n} nouveaux posts" + ("" if complet else "  INCOMPLET (relancer pour reprendre)"))
            incomplets += [] if complet else [sub]
    if incomplets:
        print(f"INCOMPLETS : {incomplets} -> relancer la meme commande (reprise a la derniere date collectee)")
    if args.posts_seulement:
        return

    _, posts = etat_posts(f_posts)
    cibles = [p for p in posts if p["subreddit_demande"] in subs
              and (p.get("num_comments") or 0) >= args.min_commentaires
              and MOTS_CADRE_DE_VIE.search(f"{p.get('title') or ''} {p.get('selftext') or ''}")]
    faits = set()
    if f_comm.exists():
        with f_comm.open(encoding="utf-8") as f:
            faits = {json.loads(l)["post_id"] for l in f if l.strip()}
    a_faire = [p for p in cibles if p["id"] not in faits]
    print(f"{len(posts)} posts, {len(cibles)} sur le cadre de vie avec >= {args.min_commentaires} commentaires, "
          f"{len(a_faire)} arbres de commentaires a lire (~{len(a_faire) * 1.5 / 3600:.1f} h)")
    n = 0
    with f_comm.open("a", encoding="utf-8") as out:
        for i, p in enumerate(a_faire, 1):
            j = cli.json("comments/tree", {"link_id": f"t3_{p['id']}", "limit": 9999})
            if j is None:
                continue
            comms = aplatir(j.get("data") or [], p["id"])
            for c in comms:
                c.update(subreddit_demande=p["subreddit_demande"], niveau_geo=p["niveau_geo"], code_geo=p["code_geo"],
                         _source="arctic-shift", _batch_id=batch_id,
                         _date_collecte=datetime.now(timezone.utc).isoformat(timespec="seconds"))
                out.write(json.dumps(c, ensure_ascii=False) + "\n")
            if not comms:  # garde une trace pour la reprise
                out.write(json.dumps({"post_id": p["id"], "vide": True}) + "\n")
            out.flush()
            n += len(comms)
            if i % 100 == 0 or i == len(a_faire):
                print(f"  [{i}/{len(a_faire)}] {n} commentaires")
    print(f"Termine : {f_posts}, {f_comm}")


if __name__ == "__main__":
    main()
