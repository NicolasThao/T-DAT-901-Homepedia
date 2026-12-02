"""
Reconnaissance des forums Routard (Discourse) avant la collecte : combien de
fils parlent d'habiter / vivre quelque part en France, et peut-on les
rattacher a un territoire ?

Methode :
  - liste toutes les sous-categories de la categorie "france" (une par
    region touristique) puis tous leurs fils via l'API JSON publique de
    Discourse (/forums/c/<slug>/<id>/l/latest.json?page=N)
  - filtre les titres sur un vocabulaire "vivre / habiter / quartier..."
  - rattachement :
      region  -> par la sous-categorie (table CATEGORIE_REGION, codes INSEE)
      commune -> nom de commune du referentiel geo.api.gouv.fr trouve dans
                 le titre (noms ambigus ou trop courts ignores)
  - lit un echantillon de fils retenus pour mesurer le texte (messages,
    mots, dates)

robots.txt : /forums/t/* et les listes de categories ne sont pas interdits
(seuls /forum/*, /forums/u/*, /forums/search* et les tris par posts/vues le
sont). User-Agent identifiable, ~1 requete/s, arret si erreurs en serie.

Usage :
    python explore.py [--echantillon 15] [--out data/fils.jsonl]
"""

import argparse
import json
import random
import re
import statistics
import time
import unicodedata
from collections import Counter
from pathlib import Path

import requests

USER_AGENT = "T-DAT-901-Epitech (usage pedagogique, projet Homepedia)"
BASE = "https://www.routard.com/forums"
GEO_API = "https://geo.api.gouv.fr/communes?fields=nom,code,population&format=json"
RATE_LIMIT_S = 1.0
JITTER_S = 0.3
MAX_ERREURS_CONSECUTIVES = 5

MOTS_VIVRE = re.compile(
    r"\b(vivre|habiter|habite|installer|installation|instal|d[ée]m[ée]nag\w*|emm[ée]nag\w*|"
    r"quartiers?|s'installer|mutation|mut[ée]e?s?|logement|louer|location à l'année|"
    r"r[ée]sider|retraite|s'expatrier|où vivre|ou vivre)\b",
    re.IGNORECASE,
)
# Faux positifs touristiques frequents
MOTS_TOURISME = re.compile(r"\b(nuit|week-?end|séjour|sejour|vacances|hôtel|hotel|camping|gîte|gite)\b",
                           re.IGNORECASE)

# Sous-categorie Routard -> region INSEE (None si a cheval sur plusieurs regions)
CATEGORIE_REGION = {
    "aquitaine-bordelais-landes": "75", "alpes": None, "alsace": "44", "champagne-ardenne": "44",
    "ardeche-drome": "84", "auvergne": "84", "bourgogne": "27", "bretagne": "53",
    "chateaux-de-la-loire": "24", "corse": "94", "lorraine": "44", "cote-dazur": "93",
    "franche-comte": "27", "languedoc-roussillon": "76", "limousin": "75",
    "lyon-et-ses-environs": "84", "midi-toulousain-occitanie": "76", "picardie": "32",
    "nord-pas-de-calais": "32", "normandie": "28", "paris-et-lile-de-france": "11",
    "pays-basque-et-bearn": "75", "pays-de-la-loire": "52", "poitou-charentes": "75",
    "provence": "93",
}


def sans_accents(s: str) -> str:
    """minuscules, sans accents, tirets/apostrophes -> espaces ("Aix-en-Provence" = "aix en provence")."""
    s = "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[-'’]", " ", s)).strip()


# Noms de communes qui sont surtout autre chose dans un titre (region, mot courant)
NOMS_AMBIGUS = {
    "bretagne", "normandie", "provence", "corse", "alsace", "lorraine", "bourgogne", "auvergne",
    "savoie", "vendee", "france", "paris plage", "le parc", "la plage", "le port", "la montagne",
    "le lac", "la foret", "la gare", "le bourg", "le quartier", "landes", "les landes", "centre", "sud", "nord", "est", "ouest",
    # mots courants qui sont aussi des communes (Ville 60, Montagne 33, Campagne 24, Sens 89...)
    "ville", "villes", "montagne", "campagne", "plage", "port", "bois", "cours", "sens", "aime", "plan", "faux",
    "mars", "avril", "juillet", "vivre", "loue", "louer", "bonne", "belle", "calme", "prix", "pres", "lieu",
}


class Client:
    def __init__(self) -> None:
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        self.erreurs = 0

    def json(self, url: str) -> dict | None:
        time.sleep(RATE_LIMIT_S + random.uniform(0, JITTER_S))
        try:
            r = self.s.get(url, timeout=30)
            r.raise_for_status()
            self.erreurs = 0
            return r.json()
        except (requests.RequestException, ValueError) as e:
            self.erreurs += 1
            print(f"  ERREUR {url} : {e}")
            if self.erreurs >= MAX_ERREURS_CONSECUTIVES:
                raise SystemExit("Trop d'erreurs consecutives : arret (blocage probable).")
            return None


def index_communes() -> dict[str, tuple[str, str]]:
    """nom normalise -> (code INSEE, nom). Les homonymes gardent la plus peuplee
    (Saint-Denis 93 plutot que Saint-Denis 974...) ; noms < 4 lettres ignores."""
    communes = requests.get(GEO_API, headers={"User-Agent": USER_AGENT}, timeout=60).json()
    communes.sort(key=lambda c: c.get("population") or 0)
    index = {}
    for c in communes:  # la plus peuplee ecrase les homonymes
        cle = sans_accents(c["nom"])
        if len(cle) >= 4 and cle not in NOMS_AMBIGUS:
            index[cle] = (c["code"], c["nom"])
    return index


def sans_accents_meme_longueur(s: str) -> str:
    """Comme sans_accents, casse gardée et un caractère pour un : les positions restent celles du titre."""
    return "".join(" " if c in "-'’" else unicodedata.normalize("NFD", c)[0] for c in s)


def commune_du_titre(titre: str, index: dict, re_noms: re.Pattern) -> tuple[str, str] | None:
    """Commune la plus longue citée dans le titre, écrite avec une majuscule (« Quelle ville » n'est pas Ville)."""
    norm = sans_accents_meme_longueur(titre)
    noms = [m.group(1) for m in re_noms.finditer(norm.lower()) if norm[m.start()].isupper()]
    if not noms:
        return None
    return index[max(noms, key=len)]  # "aix-en-provence" plutot que "aix"


def lister_fils(cli: Client, slug: str, cat_id: int) -> list[dict]:
    fils = []
    for page in range(200):
        j = cli.json(f"{BASE}/c/france/{slug}/{cat_id}/l/latest.json?page={page}")
        topics = (j or {}).get("topic_list", {}).get("topics", [])
        if not topics:
            break
        fils += topics
    return fils


def lire_fil(cli: Client, fil_id: int) -> list[dict]:
    j = cli.json(f"{BASE}/t/{fil_id}.json")
    if not j:
        return []
    return [{"date": p["created_at"][:10],
             "mots": len(re.sub(r"<[^>]+>", " ", p.get("cooked", "")).split())}
            for p in j.get("post_stream", {}).get("posts", [])]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--echantillon", type=int, default=15, help="fils retenus lus en entier")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", type=Path, help="JSONL des fils retenus (optionnel)")
    args = p.parse_args()

    print("Referentiel des communes (geo.api.gouv.fr)...")
    index = index_communes()
    re_noms = re.compile(r"\b(" + "|".join(sorted(map(re.escape, index), key=len, reverse=True)) + r")\b")
    print(f"  {len(index)} noms de communes indexes")

    cli = Client()
    cats = cli.json(f"{BASE}/categories.json?include_subcategories=true")
    france = next(c for c in cats["category_list"]["categories"] if c["slug"] == "france")
    sous_cats = [(c["slug"], c["id"]) for c in france.get("subcategory_list", [])]
    print(f"{len(sous_cats)} sous-categories France\n")

    retenus, total = [], 0
    for slug, cat_id in sous_cats:
        fils = lister_fils(cli, slug, cat_id)
        total += len(fils)
        ok = [f for f in fils if MOTS_VIVRE.search(f["title"]) and not MOTS_TOURISME.search(f["title"])]
        for f in ok:
            commune = commune_du_titre(f["title"], index, re_noms)
            retenus.append({
                "fil_id": f["id"], "titre": f["title"], "nb_messages": f["posts_count"],
                "cree_le": f["created_at"][:10], "dernier_message": (f.get("last_posted_at") or "")[:10],
                "categorie": slug, "code_region": CATEGORIE_REGION.get(slug),
                "code_insee": commune[0] if commune else None, "commune": commune[1] if commune else None,
                "url": f"{BASE}/t/{f['slug']}/{f['id']}",
            })
        print(f"  {slug:<28} fils={len(fils):5d}  retenus={len(ok):4d}  "
              f"messages={sum(f['posts_count'] for f in ok):5d}")

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w", encoding="utf-8") as out:
            for r in retenus:
                out.write(json.dumps(r, ensure_ascii=False) + "\n")

    print("\n" + "=" * 70 + "\nRAPPORT\n" + "=" * 70)
    nb_msg = sum(r["nb_messages"] for r in retenus)
    print(f"Fils France : {total}   retenus (vivre/habiter) : {len(retenus)}   messages : {nb_msg}")
    if not retenus:
        return
    print(f"  rattaches a une region   : {sum(r['code_region'] is not None for r in retenus)}/{len(retenus)}")
    print(f"  commune trouvee au titre : {sum(r['code_insee'] is not None for r in retenus)}/{len(retenus)}")
    decennies = Counter(r["cree_le"][:3] + "0s" for r in retenus)
    print("  fils par decennie : " + ", ".join(f"{d}: {n}" for d, n in sorted(decennies.items())))
    print("  communes les plus citees : " + ", ".join(
        f"{c} ({n})" for c, n in Counter(r["commune"] for r in retenus if r["commune"]).most_common(10)))
    print("\n  Exemples de titres retenus :")
    for r in random.Random(args.seed).sample(retenus, min(12, len(retenus))):
        print(f"    [{r['categorie']}] {r['titre']} -> {r['commune']} ({r['nb_messages']} msg)")

    ech = random.Random(args.seed).sample(retenus, min(args.echantillon, len(retenus)))
    messages = [m for r in ech for m in lire_fil(cli, r["fil_id"])]
    if messages:
        mots = [m["mots"] for m in messages]
        print(f"\nEchantillon lu : {len(ech)} fils, {len(messages)} messages")
        print(f"  mots / message : mediane {statistics.median(mots)}  moyenne {statistics.mean(mots):.0f}  max {max(mots)}")
        print(f"  => texte estime : ~{statistics.mean(mots) * nb_msg:,.0f} mots au total")


if __name__ == "__main__":
    main()
