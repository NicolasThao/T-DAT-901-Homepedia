"""
Parse les pages de villesavivre.fr (application Nuxt).

Les donnees sont dans <script id="__NUXT_DATA__"> au format "devalue" : une liste plate ou chaque objet
reference ses valeurs par leur index dans la liste. resoudre() reconstruit l'arbre ; les enveloppes
reactives de Vue (["ShallowReactive", i], ["Ref", i]...) sont remplacees par leur contenu.

  - page departement : communes du departement avec leur nombre d'avis (total_reviews)
  - page commune     : la commune (code INSEE, nom, population) + ses avis (id, pseudo, date, texte,
                       note globale et 8 notes par critere sur 5, reponses)
"""

import json
import re

RE_NUXT = re.compile(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', re.S)
ENVELOPPES = {"ShallowReactive", "Reactive", "Ref", "ShallowRef", "EmptyRef", "Set", "Map", "Date"}
CHAMPS_AVIS = ["id", "created_at", "body", "score_global", "score_culture", "score_education", "score_environment",
               "score_health", "score_security", "score_services", "score_sport", "score_transportation",
               "like_ups", "like_downs", "verification_level"]
CHAMPS_COMMUNE = ["insee_code", "full_name", "slug", "default_zipcode", "population", "total_reviews"]


def donnees_nuxt(html: str) -> list:
    m = RE_NUXT.search(html)
    if not m:
        raise ValueError("pas de __NUXT_DATA__ dans la page")
    return json.loads(m.group(1))


def resoudre(d: list, i: int, profondeur: int = 0):
    if profondeur > 40:
        raise ValueError("structure trop profonde")
    v = d[i]
    if isinstance(v, list):
        if v and isinstance(v[0], str) and v[0] in ENVELOPPES:
            return resoudre(d, v[1], profondeur + 1) if len(v) > 1 else None
        return [resoudre(d, j, profondeur + 1) for j in v]
    if isinstance(v, dict):
        return {k: resoudre(d, j, profondeur + 1) for k, j in v.items()}
    return v


def _valeur(d: list, obj: dict, cle: str):
    return resoudre(d, obj[cle]) if cle in obj else None


def communes_du_departement(html: str) -> list[dict]:
    """Communes listees sur une page departement : code INSEE, slug, nombre d'avis."""
    d = donnees_nuxt(html)
    vues, communes = set(), []
    for obj in d:
        if isinstance(obj, dict) and "total_reviews" in obj and "insee_code" in obj and "slug" in obj:
            c = {k: _valeur(d, obj, k) for k in CHAMPS_COMMUNE}
            if c["insee_code"] not in vues:
                vues.add(c["insee_code"])
                communes.append(c)
    return communes


def _avis(r: dict) -> dict:
    a = {k: r.get(k) for k in CHAMPS_AVIS}
    a["pseudo"] = r.get("pseudo") or (r.get("user") or {}).get("user_name")
    a["texte"] = re.sub(r"\s*<br\s*/?>\s*", "\n", a.pop("body") or "").replace("\r", "").strip()
    a["reponses"] = [{"id": c.get("id"), "created_at": c.get("created_at"),
                      "texte": re.sub(r"<[^>]+>", " ", c.get("body") or "").strip()}
                     for c in (r.get("comments") or []) if isinstance(c, dict)]
    return a


def page_commune(html: str) -> dict:
    d = donnees_nuxt(html)
    commune, avis = None, None
    for i, obj in enumerate(d):
        if not isinstance(obj, dict):
            continue
        if commune is None and "insee_code" in obj and "total_reviews" in obj and "full_name" in obj:
            commune = {k: _valeur(d, obj, k) for k in CHAMPS_COMMUNE}
        if avis is None and "reviews" in obj and "reviewsData" not in obj:
            r = resoudre(d, obj["reviews"])
            if isinstance(r, list):
                avis = [_avis(x) for x in r if isinstance(x, dict)]
    if commune is None:
        raise ValueError("commune introuvable dans la page")
    commune["avis"] = avis or []
    return commune
