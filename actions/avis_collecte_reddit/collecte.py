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

Local :
    python collecte.py --subreddits Nantes,rennes [--posts-seulement] [--min-commentaires 3]
    Sortie par defaut : data/lac/bronze/avis/reddit/posts.jsonl et commentaires.jsonl

OVHcloud Data Platform : action Custom (Python 3.11, requirement requests==2.34.2), entree customfunc(event).
    Un seul fichier, sans import local. Les deux fichiers vivent dans le bucket (HOMEPEDIA_BUCKET, defaut
    « homepedia ») sous bronze/avis/reddit/ : telecharges dans un dossier temporaire au debut (reprise), renvoyes au
    bucket toutes les SAUVEGARDE_S secondes et a la fin, y compris en cas d'erreur. Variables de l'action :
    REDDIT_SUBREDDITS (defaut : tous), REDDIT_POSTS_SEULEMENT (1 pour sauter les commentaires),
    REDDIT_MIN_COMMENTAIRES (defaut 3), REDDIT_DEPART_A_VIDE (1 au premier lancement seulement : bucket sans
    fichiers Reddit). Le job echoue si la collecte est incomplete (subreddit INCOMPLET, arbre de commentaires en
    echec) : le relancer reprend. Un arret brutal (timeout, memoire) perd au plus SAUVEGARDE_S de collecte,
    relue a la relance. Une seule execution a la fois (concurrent_execution false, defaut de la plateforme).
"""

import argparse
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

API = "https://arctic-shift.photon-reddit.com/api"
USER_AGENT = "T-DAT-901-Epitech (usage pedagogique, projet Homepedia)"
CLE_BRONZE = "bronze/avis/reddit"  # sous la racine du lac (local : data/lac ; OVH : bucket HOMEPEDIA_BUCKET)
PAUSE_S = 1.0
DEBUT_REDDIT = 1104537600  # 2005-01-01 (l API refuse after=0)
FENETRE_JOURS = 90
LIMITE_PAGE = 100  # maximum de l'API par requete
PAUSES_ESSAIS = [1, 10, 30, 60, 120]  # secondes avant chaque essai
MAX_ERREURS_CONSECUTIVES = 5
SAUVEGARDE_S = 300  # OVH : intervalle minimal entre deux envois d'un meme fichier au bucket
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
            print(f"  essai {essai + 1}/{len(PAUSES_ESSAIS)} {chemin} {params} : {erreur}", flush=True)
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
                    deja_vus: set[str] = frozenset(), apres_page=lambda: None) -> tuple[int, bool]:
    """(posts ajoutes, complet). Fenetres de FENETRE_JOURS jusqu'a maintenant ; 100 posts max par requete.
    apres_page() est appele apres chaque page ecrite (sauvegarde periodique sur OVH)."""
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
        apres_page()
        n += len(posts)
        if n % 2000 < 100:
            print(f"  {sub} : {n} posts (jusqu'au {datetime.fromtimestamp(apres, timezone.utc):%Y-%m-%d})", flush=True)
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


def liste_subreddits(texte: str | None) -> list[str]:
    """« Caen, rennes » -> ["Caen", "rennes"] ; vide -> tous. ValueError si un subreddit n'a pas de rattachement."""
    subs = [s.strip() for s in (texte or "").split(",") if s.strip()] or list(SUBREDDITS)
    inconnus = [s for s in subs if s not in SUBREDDITS]
    if inconnus:
        raise ValueError(f"subreddits sans rattachement geographique : {inconnus} (completer SUBREDDITS)")
    return subs


def collecter(subs: list[str], dossier: Path, posts_seulement: bool = False, min_commentaires: int = 3,
              sauvegarde=lambda fichier: None) -> list[str]:
    """Collecte dans dossier/posts.jsonl et dossier/commentaires.jsonl, en reprenant ce qu'ils contiennent deja.
    sauvegarde(fichier) est appelee apres chaque ecriture (fichier flush, lignes completes). Renvoie ce qui reste
    a reprendre (subreddits INCOMPLETS, arbres de commentaires en echec) : liste vide si la collecte est complete."""
    dossier.mkdir(parents=True, exist_ok=True)
    f_posts, f_comm = dossier / "posts.jsonl", dossier / "commentaires.jsonl"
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
                                         ids_par_sub.get(sub, set()), lambda: sauvegarde(f_posts))
            print(f"{sub} : {n} nouveaux posts" + ("" if complet else "  INCOMPLET (relancer pour reprendre)"),
                  flush=True)
            incomplets += [] if complet else [sub]
    if incomplets:
        print(f"INCOMPLETS : {incomplets} -> relancer la meme commande (reprise a la derniere date collectee)",
              flush=True)
    a_reprendre = [f"subreddit INCOMPLET {sub}" for sub in incomplets]
    if posts_seulement:
        return a_reprendre

    _, posts = etat_posts(f_posts)
    cibles = [p for p in posts if p["subreddit_demande"] in subs
              and (p.get("num_comments") or 0) >= min_commentaires
              and MOTS_CADRE_DE_VIE.search(f"{p.get('title') or ''} {p.get('selftext') or ''}")]
    faits = set()
    if f_comm.exists():
        with f_comm.open(encoding="utf-8") as f:
            faits = {json.loads(l)["post_id"] for l in f if l.strip()}
    a_faire = [p for p in cibles if p["id"] not in faits]
    print(f"{len(posts)} posts, {len(cibles)} sur le cadre de vie avec >= {min_commentaires} commentaires, "
          f"{len(a_faire)} arbres de commentaires a lire (~{len(a_faire) * 1.5 / 3600:.1f} h)", flush=True)
    n, echecs = 0, 0
    with f_comm.open("a", encoding="utf-8") as out:
        for i, p in enumerate(a_faire, 1):
            j = cli.json("comments/tree", {"link_id": f"t3_{p['id']}", "limit": 9999})
            if j is None:  # pas de trace ecrite : l'arbre sera relu a la prochaine collecte
                echecs += 1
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
            sauvegarde(f_comm)
            n += len(comms)
            if i % 100 == 0 or i == len(a_faire):
                print(f"  [{i}/{len(a_faire)}] {n} commentaires", flush=True)
    print(f"Termine : {f_posts}, {f_comm}" + (f" ({echecs} arbres de commentaires en echec)" if echecs else ""),
          flush=True)
    return a_reprendre + ([f"{echecs} arbres de commentaires en echec"] if echecs else [])


# --- OVHcloud Data Platform -------------------------------------------------------------------------------------
def parametre(nom, defaut=None):
    """Variable de l'action : sur OVH, dictionnaire PARAMS du SDK (variables d'environnement de l'action ou du
    workflow), sinon os.environ (local, conteneur). Meme bloc que les etapes de pipelines/."""
    try:
        from forepaas.core.settings import PARAMS
        if PARAMS.get(nom) not in (None, ""):
            return str(PARAMS[nom])
    except ImportError:
        pass
    return os.environ.get(nom, defaut)


class SauvegardeBucket:
    """Copie de travail locale des fichiers du bronze Reddit, synchronisee avec le bucket du projet (SDK
    forepaas.dwh, connecteur data_store : exists / fget / fput)."""

    def __init__(self, bucket, dossier: Path, intervalle_s: float = SAUVEGARDE_S):
        self.bucket, self.dossier, self.intervalle_s = bucket, dossier, intervalle_s
        self.dernier_envoi: dict[str, float] = {}
        self.modifies: set[str] = set()

    @staticmethod
    def cle(nom: str) -> str:
        return f"{CLE_BRONZE}/{nom}"

    def telecharger(self, depart_a_vide: bool) -> None:
        """Reprise : recupere les fichiers deja dans le bucket. Le fichier local est ensuite renvoye en entier par
        fput : un fichier cru absent a tort (droits, nom de bucket, exists() faux) ecraserait le bronze du bucket.
        Un fichier absent n'est donc accepte que si depart_a_vide (REDDIT_DEPART_A_VIDE=1, premier lancement
        seulement). Une erreur de lecture arrete le job."""
        absents = []
        for nom in ("posts.jsonl", "commentaires.jsonl"):
            if self.bucket.exists(self.cle(nom)):
                self.bucket.fget(self.cle(nom), str(self.dossier / nom))
                print(f"reprise : {self.cle(nom)} ({(self.dossier / nom).stat().st_size} octets)", flush=True)
            else:
                absents.append(self.cle(nom))
        if absents and not depart_a_vide:
            raise RuntimeError(f"absents du bucket : {absents}. Premier lancement ? Mettre REDDIT_DEPART_A_VIDE=1 "
                               "pour ce lancement seulement (sinon ce fichier pourrait ecraser un bronze existant)")
        for cle in absents:
            print(f"reprise : {cle} absent du bucket, depart a vide (REDDIT_DEPART_A_VIDE=1)", flush=True)

    def periodique(self, fichier: Path) -> None:
        self.modifies.add(fichier.name)
        dernier = self.dernier_envoi.get(fichier.name)
        if dernier is None or time.monotonic() - dernier >= self.intervalle_s:
            self.envoyer(fichier.name)

    def envoyer(self, nom: str) -> None:
        self.bucket.fput(self.cle(nom), str(self.dossier / nom))
        self.dernier_envoi[nom] = time.monotonic()
        self.modifies.discard(nom)
        print(f"sauvegarde : {self.cle(nom)} ({(self.dossier / nom).stat().st_size} octets)", flush=True)

    def finale(self) -> None:
        for nom in sorted(self.modifies):
            self.envoyer(nom)


def oui(nom: str) -> bool:
    return (parametre(nom) or "").strip().lower() in ("1", "true", "oui", "yes")


def customfunc(event=None):
    """Point d'entree d'une action Custom (Python) d'OVHcloud Data Platform. Toute anomalie leve une exception
    (job en echec, lisible dans le journal) ; jamais SystemExit, qui arreterait le worker."""
    from forepaas.dwh import connect

    subs = liste_subreddits(parametre("REDDIT_SUBREDDITS"))
    min_commentaires = int(parametre("REDDIT_MIN_COMMENTAIRES") or 3)
    bucket = connect(f"data_store/{parametre('HOMEPEDIA_BUCKET') or 'homepedia'}")
    with tempfile.TemporaryDirectory(prefix="reddit_") as d:
        sauvegarde = SauvegardeBucket(bucket, Path(d))
        sauvegarde.telecharger(oui("REDDIT_DEPART_A_VIDE"))
        erreur = None
        try:
            a_reprendre = collecter(subs, Path(d), oui("REDDIT_POSTS_SEULEMENT"), min_commentaires,
                                    sauvegarde=sauvegarde.periodique)
        except SystemExit as e:  # trop d'erreurs consecutives
            erreur = RuntimeError(str(e))
        except Exception as e:
            erreur = e
        try:
            sauvegarde.finale()  # ce qui est collecte est garde, meme en cas d'erreur
        except Exception as e:
            if erreur is None:
                raise
            print(f"sauvegarde finale en echec ({e!r}) ; erreur d'origine ci-dessous", flush=True)
        if erreur is not None:
            raise erreur
    if a_reprendre:
        raise RuntimeError(f"collecte a reprendre : {a_reprendre} (relancer l'action reprend)")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--subreddits", help="liste separee par des virgules (defaut : tous ceux de SUBREDDITS)")
    p.add_argument("--posts-seulement", action="store_true")
    p.add_argument("--min-commentaires", type=int, default=3)
    p.add_argument("--out", type=Path, help="defaut : data/lac/bronze/avis/reddit a la racine du depot")
    args = p.parse_args()
    try:
        subs = liste_subreddits(args.subreddits)
    except ValueError as e:
        p.error(str(e))
    # Calcule ici et non au chargement du module : sur OVH le fichier n'est pas dans le depot (parents[2] absent)
    out = args.out or Path(__file__).resolve().parents[2] / "data/lac" / CLE_BRONZE
    a_reprendre = collecter(subs, out, args.posts_seulement, args.min_commentaires)
    if a_reprendre:
        raise SystemExit(f"A reprendre : {a_reprendre} -> relancer la meme commande")


if __name__ == "__main__":
    main()
