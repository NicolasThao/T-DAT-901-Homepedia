"""Écran « Données » : croiser deux indicateurs, filtrer, exporter."""

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from indicateurs import CLES, PAR_CLE, texte
from interface import aide, export, ouvrir_fiche, tableau

PRIX_MAX = 10_000
tab = tableau("departement")
deps, regions = tab.valeurs, tableau("region").valeurs


def nom_exemple(cle):
    return PAR_CLE[cle].nom + (" (exemple)" if cle in tab.exemples else "")


def effacer():
    st.session_state.update(filtre_region=None, filtre_prix=PRIX_MAX, filtre_pop=0, profil=None)


def choisir_profil(n):
    st.session_state.profil = None if st.session_state.profil == n else n


if "croiser_x" not in st.session_state:
    st.session_state.update(croiser_x="local", croiser_y="nv")
    effacer()

with st.container(key="bandeau"):
    zone_question = st.container(key="croiser")
    zone_definitions = st.container()
with zone_question, st.container(key="question", horizontal=True, vertical_alignment="center"):
    st.html("<h1>Croiser</h1>", width="content")
    x = st.selectbox("Premier indicateur", CLES, key="croiser_x", format_func=nom_exemple, width=500,
                     label_visibility="collapsed", persist_state="session")
    st.html('<p class="titre">et</p>', width="content")
    y = st.selectbox("Second indicateur", CLES, key="croiser_y", format_func=nom_exemple, width=500,
                     label_visibility="collapsed", persist_state="session")
zone_definitions.html('<div class="definitions">' + "".join(
    f"<p><strong>{PAR_CLE[c].nom}</strong><br>{PAR_CLE[c].definition} {PAR_CLE[c].lecture}</p>" for c in (x, y)) + "</div>")

col_graphe, col_filtres = st.columns([62, 38], gap=None)

with col_filtres, st.container(key="filtres"):
    zone_profils = st.container(key="profils")
    region = st.selectbox("Région", regions.sort_values("nom").index, index=None, key="filtre_region",
                          placeholder="Toutes les régions", format_func=lambda c: regions.at[c, "nom"],
                          persist_state="session")
    prix_max = st.slider("Prix au m² maximal", 1000, PRIX_MAX, step=100, format="%d €", key="filtre_prix",
                         persist_state="session")
    pop_min = st.slider("Population minimale", 0, 1500, step=50, format="%d milliers", key="filtre_pop",
                        persist_state="session")
    st.button("Effacer les filtres", on_click=effacer)

mx, my = deps[x].median(), deps[y].median()
# Profil : 0 = x bas, y haut ; 1 = x haut, y haut ; 2 = x bas, y bas ; 3 = x haut, y bas (vide si une donnée manque)
profils = ((deps[y] < my) * 2 + (deps[x] >= mx) * 1).where(deps[x].notna() & deps[y].notna())
garde = deps["pop"] >= pop_min * 1000
if region:
    garde &= deps["region"] == region
if prix_max < PRIX_MAX:
    garde &= deps["prix"] <= prix_max
filtres = garde.copy()
if st.session_state.profil is not None:
    garde &= profils == st.session_state.profil

with zone_profils:
    st.html("<h2>Quel profil cherchez-vous ?</h2><p>Les pointillés marquent les médianes</p>")
    for debut in (0, 2):
        for n, colonne in zip((debut, debut + 1), st.columns(2, gap="small")):
            effectif = int((filtres & (profils == n)).sum())
            colonne.button(
                f"{PAR_CLE[x].nom} : {'haut' if n % 2 else 'bas'}. {PAR_CLE[y].nom} : {'bas' if n > 1 else 'haut'}  \n"
                f"**{effectif} zone{'s' if effectif > 1 else ''}**", key=f"profil_{n}", width="stretch", wrap=True,
                type="primary" if st.session_state.profil == n else "secondary", on_click=choisir_profil, args=(n,))

with col_graphe, st.container(key="fond_carte"):
    points = pd.DataFrame({"nom": deps["nom"], "x": deps[x], "y": deps[y], "garde": garde,
                           "tx": deps[x].map(lambda v: texte(x, v)), "ty": deps[y].map(lambda v: texte(y, v))}).dropna()
    axes = {"axis": alt.Axis(labelExpr="replace(replace(format(datum.value, ',~f'), /,/g, '\u202f'), '.', ',')", tickCount=6,
                             labelFontSize=13, titleFontSize=14, labelColor="#33405A", titleColor="#33405A", grid=False),
            "scale": alt.Scale(zero=False, padding=24)}
    nuage = alt.Chart(points).encode(x=alt.X("x:Q", title=tab.libelle(x), **axes),
                                     y=alt.Y("y:Q", title=tab.libelle(y), **axes))
    infobulle = [alt.Tooltip("nom", title="Département"), alt.Tooltip("tx", title=nom_exemple(x)),
                 alt.Tooltip("ty", title=nom_exemple(y))]
    medianes = [alt.Chart(pd.DataFrame({"v": [m]})).mark_rule(strokeDash=[5, 5], color="#8792A6").encode(**{axe: "v:Q"})
                for axe, m in (("x", mx), ("y", my))]
    autres = nuage.transform_filter("!datum.garde").mark_circle(size=60, color="#C3CBD6", opacity=1).encode(tooltip=infobulle)
    retenus = nuage.transform_filter("datum.garde").mark_circle(size=170, color="#1B3F94", opacity=1, stroke="#FFFFFF",
                                                                strokeWidth=1.5).encode(tooltip=infobulle)
    # Nommer les zones retenues les plus extrêmes, sans surcharger le graphique
    ecart = sum(((points[a] - points[a].median()) / (points[a].std() or 1)) ** 2 for a in ("x", "y"))
    a_nommer = []
    for code, p in points[points["garde"]].assign(ecart=ecart).nlargest(12, "ecart").iterrows():
        proche = any(abs(p["y"] - q["y"]) < .035 * np.ptp(points["y"]) and abs(p["x"] - q["x"]) < .2 * np.ptp(points["x"])
                     for q in a_nommer)
        if not proche and len(a_nommer) < 8:
            a_nommer.append(p)
    a_nommer = pd.DataFrame(a_nommer, columns=points.columns)
    noms = alt.Chart(a_nommer).mark_text(align="left", dx=11, fontSize=13, fontWeight=600, color="#12203F").encode(
        x="x:Q", y="y:Q", text="nom")
    st.altair_chart(alt.layer(*medianes, autres, retenus, noms, background="transparent"), height=520, key="nuage",
                    alt=f"Départements placés selon {PAR_CLE[x].nom} et {PAR_CLE[y].nom}")
    absents = len(deps) - len(points)
    if absents:
        st.html(f"<p>{absents} départements sans donnée pour l’un des deux indicateurs n’apparaissent pas.</p>")

with st.container(key="lignes"):
    colonnes = list(dict.fromkeys([x, y, "prix", "vol", "pop", "pauv", "avis"]))
    lignes = deps[garde].sort_values(y, ascending=False)
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.html(f"<h2>{len(lignes)} département{'s retenus' if len(lignes) > 1 else ' retenu'}</h2>", width="content")
        export(f"Télécharger ces {len(lignes)} lignes",
               lignes.reset_index(names="Code")[["Code", "nom", *CLES]].rename(
                   columns={"nom": "Département", **{c: tab.libelle(c) for c in CLES}}),
               "homepedia-selection.csv", type="primary", disabled=lignes.empty)
    if lignes.empty:
        st.html('<p class="phrase">Aucun département ne passe tous vos filtres. Relevez le prix maximal ou baissez la '
                "population minimale.</p>")
    else:
        choix = st.dataframe(
            lignes[["nom", *colonnes]].round({c: PAR_CLE[c].decimales for c in colonnes}), hide_index=True,
            width="stretch", height=430, key="table_donnees", placeholder="—",
            on_select="rerun", selection_mode="single-row",
            column_config={"nom": st.column_config.TextColumn("Département", pinned=True, width=190), **{
                c: st.column_config.NumberColumn(tab.libelle(c), help=aide(c),
                                                 format="localized")
                for c in colonnes}})
        rangs = [r for r in choix.selection.rows if r < len(lignes)]
        if rangs:
            code = lignes.index[rangs[0]]
            st.button(f"Ouvrir la fiche : {lignes.at[code, 'nom']}", on_click=ouvrir_fiche, args=(code,))
        else:
            st.html("<p>Cochez une ligne pour ouvrir sa fiche.</p>")

with st.container(key="details", horizontal=True, vertical_alignment="center"):
    st.html("<p>Aller plus loin</p>", width="content")
    st.page_link("page_prix.py", label="Prix par année, type de bien et outre-mer")
    st.page_link("page_avis.py", label="Avis en détail")
