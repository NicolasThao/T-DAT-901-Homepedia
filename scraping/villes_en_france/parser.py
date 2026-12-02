"""
Parse une fiche commune de villes-en-france.fr
(https://villes-en-france.fr/villes/ville-<nom>-<code postal>.html).

Ce qui est extrait :
  - code INSEE (JSON-LD schema.org City, identifier propertyID=INSEE),
    nom, code postal, departement, population
  - note globale /5 et nombre d'avis (notes seules + commentaires)
  - notes moyennes par critere /5 (barres "criteria-bar", largeur en %)
  - la liste des commentaires detailles : id, auteur, date, note /5
    (optionnelle), texte, "Ce que j'aime", "Ce que je n'aime pas"

Tous les commentaires sont sur la page (pas de pagination).
"""

import json
import re

from bs4 import BeautifulSoup

RE_NOMBRE = re.compile(r"\d[\d\s  ]*")
RE_NOTE = re.compile(r"(\d+(?:,\d+)?)\s*/\s*5")
RE_LARGEUR = re.compile(r"width:\s*([\d.]+)%")


def _entier(texte: str | None) -> int | None:
    if not texte:
        return None
    m = RE_NOMBRE.search(texte)
    return int(re.sub(r"\D", "", m.group())) if m else None


def _note(texte: str | None) -> float | None:
    if not texte:
        return None
    m = RE_NOTE.search(texte)
    return float(m.group(1).replace(",", ".")) if m else None


def _texte(el) -> str | None:
    if el is None:
        return None
    for b in el.find_all("button"):
        b.decompose()
    t = el.get_text("\n", strip=True)
    return t or None


def _bloc_libelle(el, classe_libelle: str) -> str | None:
    """Texte d'un bloc avis-pros / avis-cons sans son libelle."""
    if el is None:
        return None
    lib = el.find(class_=classe_libelle)
    if lib:
        lib.decompose()
    return _texte(el)


def _ville_jsonld(soup: BeautifulSoup) -> dict:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except json.JSONDecodeError:
            continue
        noeuds = data.get("@graph", [data]) if isinstance(data, dict) else data
        for n in noeuds:
            if isinstance(n, dict) and n.get("@type") == "City":
                return n
    return {}


def parse_avis(article) -> dict:
    full = article.find(class_="avis-text-full")
    bloc = full if full is not None else article.find(class_="avis-text-short")
    texte = _texte(bloc.find("p", class_="avis-text")) if bloc else None
    note_el = article.find(class_="avis-rating-value")
    return {
        "avis_id": article.get("id", "").removeprefix("avis-") or None,
        "auteur": _texte(article.find(class_="avis-author-name")),
        "date": _texte(article.find(class_="avis-author-meta")),  # JJ/MM/AAAA
        "note": _note(note_el.get_text() if note_el else None),
        "texte": texte,
        "points_positifs": _bloc_libelle(
            full.find(class_="avis-pros") if full else None, "avis-pros-label"),
        "points_negatifs": _bloc_libelle(
            full.find(class_="avis-cons") if full else None, "avis-cons-label"),
    }


def parse_commune(html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    ville = _ville_jsonld(soup)
    ident = ville.get("identifier") or {}
    adresse = ville.get("address") or {}
    dept = (ville.get("containedInPlace") or {}).get("name")

    population = None
    for stat in soup.find_all(class_="key-stat"):
        lib = stat.find(class_="key-stat-label")
        if lib and lib.get_text(strip=True) == "Population":
            population = _entier(stat.find(class_="key-stat-value").get_text())
            break

    criteres = {}
    for barre in soup.find_all(class_="criteria-bar"):
        lib = barre.find(class_="criteria-bar-label")
        rempl = barre.find(class_="criteria-bar-fill")
        m = RE_LARGEUR.search(rempl.get("style", "")) if rempl else None
        if lib and m:
            criteres[lib.get_text(strip=True)] = round(float(m.group(1)) / 20, 2)

    note_el = soup.find(class_="global-rating-number") or soup.find(class_="hero-rating-value")
    nb_el = soup.find(class_="global-rating-count") or soup.find(class_="hero-rating-meta")

    return {
        "code_insee": ident.get("value") if ident.get("propertyID") == "INSEE" else None,
        "nom": ville.get("name"),
        "code_postal": adresse.get("postalCode"),
        "departement": dept,
        "population": population,
        "note_globale": _note(note_el.get_text(" ") if note_el else None),
        "nb_avis": _entier(nb_el.get_text() if nb_el else None) or 0,
        "notes_criteres": criteres,
        "commentaires": [parse_avis(a) for a in soup.find_all("article", class_="avis-item")],
    }
