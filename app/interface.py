"""Éléments communs aux écrans : lectures en cache, sélection à comparer, mention « exemple », exports."""

import base64
from html import escape

import pandas as pd
import streamlit as st

import donnees
import indicateurs
from carte_svg import cadre
from fiche_avis import MIN_AVIS_THEME
from mots import compter
from scores import classes

RAMPE = ["#DDE7F4", "#B7CCEA", "#88A9DA", "#5880C4", "#2F59A8", "#163A82"]
EXEMPLE = '<span class="exemple">exemple</span>'
MAX_SELECTION = 5

tableau = st.cache_data(ttl=3600, show_spinner="Chargement des données…")(indicateurs.tableau)
zones = st.cache_data(ttl=3600, show_spinner="Chargement de la carte…")(donnees.territoires)
series_prix = st.cache_data(ttl=3600)(indicateurs.series_prix)
prix_par_pieces = st.cache_data(ttl=3600)(indicateurs.prix_par_pieces)
zones_sentiment = st.cache_data(ttl=3600)(donnees.zones_sentiment)


@st.cache_data(ttl=3600, show_spinner="Lecture des avis…")
def mots_avis(code):
    """(mots cités par au moins MIN_AVIS_THEME avis du département, nombre d'avis lus)."""
    avis = donnees.textes_avis(code)
    return [m for m in compter(avis) if m["avis"] >= MIN_AVIS_THEME], len(avis)


# --- État partagé par les écrans ------------------------------------------------------------------

def selection():
    return st.session_state.setdefault("selection", [])


def garder(code):
    """Ajoute la zone à la sélection, ou l'en retire. Au-delà de cinq, la plus ancienne sort."""
    s = selection()
    st.session_state.selection = [c for c in s if c != code] if code in s else [*s, code][-MAX_SELECTION:]


def departement():
    """Département courant : celui de la fiche, de la carte et de « Où agir »."""
    return st.session_state.setdefault("departement_courant", "34")


def choisir_departement(code):
    st.session_state.departement_courant = code


def ouvrir_fiche(code):
    choisir_departement(code)
    st.session_state.aller_fiche = True  # lu par main.py : st.switch_page est sans effet dans un on_click


def liste_zones(cle, label, noms, choisie, choisir, **options):
    """Liste déroulante liée à la zone affichée : équivalent au clavier du clic sur la carte."""
    st.session_state[cle] = choisie
    st.selectbox(label, list(noms), key=cle, format_func=noms.get, on_change=lambda: choisir(st.session_state[cle]), **options)


def liste_departements(cle, label, deps, **options):
    liste_zones(cle, label, {c: f"{c} {nom}" for c, nom in deps["nom"].items()}, departement(), choisir_departement, **options)


# --- Affichage ------------------------------------------------------------------------------------

def mention(cle, tab):
    """Étiquette « exemple » si l'indicateur est inventé, sinon rien."""
    return EXEMPLE if cle in tab.exemples else ""


def bulle(titre, texte, lecture, cote=""):
    """Bulle « ? » d'un bloc HTML, au survol, au clavier et au toucher. `cote` : "up" l'ouvre au-dessus, "r" vers la gauche."""
    return (f'<span class="tip {cote}"><button type="button" aria-label="Explication : {escape(titre)}">?</button>'
            f'<span class="bub" role="tooltip"><em>{escape(titre)}</em>{escape(texte)}<em>{escape(lecture)}</em></span></span>')


def bulle_indicateur(cle, cote=""):
    i = indicateurs.PAR_CLE[cle]
    return bulle(i.nom, i.definition, i.lecture, cote)


def aide(cle):
    """La même explication, pour le paramètre `help` d'un élément Streamlit."""
    i = indicateurs.PAR_CLE[cle]
    return f"**{i.nom}**  \n{i.definition}\n\n{i.lecture}"


def image_zone(zone, couleur="#FFFFFF"):
    """Silhouette de la zone, en image (st.html retire les balises svg)."""
    x, y, largeur, hauteur = cadre([zone])
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x} {y} {largeur} {hauteur}">'
           f'<path d="{zone["contour"]}" fill="{couleur}"/></svg>')
    return f'<img alt="" src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}">'


def couleurs_par_classe(serie, rampe=RAMPE):
    """({code: couleur ou None}, bornes) en classes de même effectif."""
    bornes, rangs = classes(serie, len(rampe))
    # Moins de valeurs distinctes que de classes : on garde les couleurs les plus foncées
    debut = len(rampe) - len(bornes) - 1
    return {c: None if pd.isna(r) else rampe[debut + int(r)] for c, r in rangs.items()}, bornes


def legende(cases):
    """`cases` : [(couleur ou None pour les hachures, texte)]"""
    st.html('<div class="legende">' + "".join(
        f'<span><i class="{"" if c else "hachures"}"{f" style=background:{c}" if c else ""}></i>{escape(t)}</span>'
        for c, t in cases) + "</div>")


def export(label, df, fichier, **options):
    """Bouton d'export CSV (séparateur point-virgule et BOM : s'ouvre directement dans Excel en français)."""
    st.download_button(label, df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"), file_name=fichier,
                       mime="text/csv", on_click="ignore", **options)
