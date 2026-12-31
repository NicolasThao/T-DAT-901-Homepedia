"""Écran « Comparer » : jusqu'à cinq départements côte à côte."""

from html import escape

import pandas as pd
import streamlit as st

from indicateurs import INDICATEURS, texte
from interface import MAX_SELECTION, export, image_zone, mention, ouvrir_fiche, selection, tableau, zones
from scores import position

ECART_MIN = .3  # en dessous, les zones sont trop proches sur cet indicateur pour les distinguer
tab = tableau("departement")
deps = tab.valeurs

codes = selection()
with st.container(key="bandeau", horizontal=True, horizontal_alignment="distribute", vertical_alignment="bottom"):
    st.html(f"<h1>{f'{len(codes)} zones côte à côte' if len(codes) > 1 else 'Comparer des territoires'}</h1>", width="content")
    st.session_state.choix_comparer = codes
    st.multiselect("Départements à comparer, cinq au plus", list(deps.index), key="choix_comparer", width=620,
                   format_func=lambda c: f"{c} {deps.at[c, 'nom']}", max_selections=MAX_SELECTION,
                   placeholder="Ajouter un département",
                   on_change=lambda: st.session_state.update(selection=st.session_state.choix_comparer))

if len(codes) < 2:
    with st.container(key="vide"):
        st.html('<p class="phrase">Gardez au moins deux zones pour les comparer. Partez de vos critères, ou ajoutez un '
                "département ci-dessus.</p>")
        st.page_link("page_ouvrir.py", label="Trouver où ouvrir")
    st.stop()

choix = deps.loc[codes]


# --- En clair -------------------------------------------------------------------------------------
def meilleur(question, cle, sens, phrase):
    valeurs = choix[cle].dropna()
    if valeurs.empty:
        return f"<div><p>{question}</p><strong>Pas de données</strong></div>"
    code = valeurs.idxmax() if sens > 0 else valeurs.idxmin()
    return (f"<div><p>{question}</p><strong>{escape(choix.at[code, 'nom'])}</strong>"
            f"<p>{phrase(texte(cle, valeurs[code]))} {mention(cle, tab)}</p></div>")


with st.container(key="verdict"):
    st.html('<div class="quatre">'
            + meilleur("Pour ouvrir à moindre coût", "local", -1, lambda t: f"Locaux à {t}")
            + meilleur("Pour toucher le plus de clients", "pop", 1, lambda t: t)
            + meilleur("Là où le marché est le plus actif", "dens", 1, lambda t: t.replace("\u00a0pour", " ventes pour"))
            + meilleur("Pour s’appuyer sur une bonne image", "avis", 1, lambda t: f"{t} d’avis positifs") + "</div>")

# --- Tableau --------------------------------------------------------------------------------------
places = pd.DataFrame({i.cle: position(deps[i.cle]) for i in INDICATEURS}).loc[codes]
ecarts = places.max() - places.min()
complets = places.notna().all()  # une valeur absente d'un côté est une différence, pas une ressemblance
proches = [i for i in INDICATEURS if complets[i.cle] and ecarts[i.cle] < ECART_MIN]

with st.container(key="tableau_comparer"):
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        distinguer = st.checkbox(f"Ne montrer que ce qui les distingue ({len(proches)} lignes proches)", value=True,
                                 key="distinguer", persist_state="session")
        export("Télécharger le comparatif", pd.DataFrame(
            [{"Indicateur": tab.libelle(i.cle), **{choix.at[c, "nom"]: choix.at[c, i.cle] for c in codes}}
             for i in INDICATEURS]), "homepedia-comparatif.csv", type="primary")

    contours = {t["code"]: t for t in zones("departement")}
    entetes = "".join(f'<th scope="col"><div class="panneau haut">{image_zone(contours[c])}{escape(choix.at[c, "nom"])}</div></th>'
                      for c in codes)

    def cellule(i, code, meilleure):
        v = choix.at[code, i.cle]
        if pd.isna(v):
            return f'<td><div class="absent">{texte(i.cle, v)}</div></td>'
        return (f'<td><div class="{"meilleure" if v == meilleure else ""}"><strong>{texte(i.cle, v)}</strong>'
                f'<i><b style="width:{4 + 96 * places.at[code, i.cle]:.0f}%"></b></i></div></td>')

    lignes = ""
    for i in INDICATEURS:
        if distinguer and i in proches:
            continue
        meilleure = {1: choix[i.cle].max(), -1: choix[i.cle].min(), 0: None}[i.sens]
        lignes += (f'<tr><th scope="row"><strong>{i.nom} {mention(i.cle, tab)}</strong><span>{i.definition} {i.lecture}</span></th>'
                   + "".join(cellule(i, c, meilleure) for c in codes) + "</tr>")
    st.html(f'<div class="defile"><table class="comparatif"><thead><tr><th scope="col">La meilleure valeur est surlignée. La barre '
            "situe la zone parmi les départements : vide pour le plus bas, pleine pour le plus haut.</th>"
            f"{entetes}</tr></thead><tbody>{lignes}</tbody></table></div>")
    with st.container(horizontal=True, vertical_alignment="center"):
        st.html("<p>Ouvrir la fiche</p>", width="content")
        for c in codes:
            st.button(choix.at[c, "nom"], key=f"fiche_{c}", on_click=ouvrir_fiche, args=(c,))
