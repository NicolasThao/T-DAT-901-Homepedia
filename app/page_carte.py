"""Écran « Carte » : un indicateur au choix, par région, département ou commune."""

from html import escape

import numpy as np
import streamlit as st

from carte_svg import carte
from indicateurs import INDICATEURS, PAR_CLE, SANS_DVF, THEMES, TIRES_DE_DVF, texte
from interface import (RAMPE, choisir_departement, couleurs_par_classe, departement, garder, legende, liste_departements,
                       liste_zones, mention, ouvrir_fiche, selection, tableau, zones)

NIVEAUX = {"Régions": "region", "Départements": "departement", "Communes": "commune"}
MOTS = {"region": "régions", "departement": "départements", "commune": "communes"}

st.session_state.setdefault("indicateur_carte", "prix")
st.session_state.setdefault("niveau_carte", "Départements")
cle = st.session_state.indicateur_carte


def voir(indicateur):
    st.session_state.indicateur_carte = indicateur


def aux_departements():
    st.session_state.niveau_carte = "Départements"


col_liste, col_carte, col_zone = st.columns([27, 62, 34], gap=None)
fictifs = tableau("departement").exemples

with col_liste, st.container(key="indicateurs", gap=None):
    st.html("<h2>Que voulez-vous voir ?</h2>")
    for theme in THEMES:
        st.html(f"<h3>{theme}</h3>")
        for i in INDICATEURS:
            if i.theme == theme:
                st.button(i.nom + (" :gray[(exemple)]" if i.cle in fictifs and i.cle != cle else
                                   " (exemple)" if i.cle in fictifs else ""),
                          key=f"voir_{i.cle}", type="primary" if i.cle == cle else "tertiary", width="stretch",
                          on_click=voir, args=(i.cle,))

with col_carte, st.container(key="fond_carte"):
    indicateur = PAR_CLE[cle]
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="top"):
        st.html(f'<h1 class="moyen">{indicateur.nom} {mention(cle, tableau("departement"))}</h1>'
                f"<p>{indicateur.definition} {indicateur.lecture}</p>", width=460)
        niveau = NIVEAUX[st.segmented_control("Niveau de la carte", list(NIVEAUX), key="niveau_carte", required=True,
                                              label_visibility="collapsed", persist_state="session")]
    parent = None
    if niveau == "commune":
        parent = departement()
        liste_departements("dep_carte", "Communes du département", tableau("departement").valeurs, width=320)
    tab = tableau(niveau, parent)
    df, serie = tab.valeurs, tab.valeurs[cle]
    cle_choix = f"zone_carte_{parent or niveau}"
    if niveau == "departement":
        choisie = departement()
    else:
        choisie = st.session_state.get(cle_choix)
        if choisie not in df.index:
            avec = serie.dropna()
            choisie = df.loc[avec.index if len(avec) else df.index, "pop"].idxmax()

    def au_clic(code):
        if niveau == "departement":
            choisir_departement(code)
        else:
            st.session_state[cle_choix] = code

    couleurs, bornes = couleurs_par_classe(serie)
    if serie.notna().any():
        carte(zones(niveau, parent), couleurs, {c: f"{z['nom']} : {texte(cle, z[cle])}" for c, z in df.iterrows()},
              f"{indicateur.nom} par {niveau}", f"carte_{niveau}", au_clic, choisie)
        t = [texte(cle, b, unite=False) for b in bornes]
        cases = [f"moins de {t[0]}", *[f"dès {b}" for b in t[:-1]], f"{t[-1]} et plus"] if t else ["valeur unique"]
        legende([*zip(RAMPE[-len(cases):], cases),
                 *([(None, "pas assez d’avis" if cle == "avis" else "pas de données")] if serie.isna().any() else [])])
    elif cle == "avis":
        st.info("**Les avis s’arrêtent au département.** Il n’y en a pas assez par commune pour en tirer une tendance "
                "fiable.")
        st.button("Voir les avis par département", type="primary", on_click=aux_departements)
    elif parent in SANS_DVF and cle in TIRES_DE_DVF:
        st.info("**Pas de données ici.** Les ventes de l’Alsace et de la Moselle ne sont pas publiées dans DVF.")
    else:
        st.info("**Pas de données ici.** Cet indicateur n’est pas encore disponible à cette échelle.")

with col_zone, st.container(key="territoire"):
    z, valeur = df.loc[choisie], serie[choisie]
    liste_zones(f"liste_zone_{parent or niveau}", {"region": "Région", "departement": "Département", "commune": "Commune"}[niveau],
                df["nom"].sort_values().to_dict(), choisie, au_clic)
    code_affiche = f"<span>{choisie}</span> " if niveau == "departement" else ""
    st.html(f'<div class="panneau">{code_affiche}{escape(z["nom"])}</div>')
    valeurs = serie.dropna()
    if np.isnan(valeur):
        st.html(f'<p class="valeur">{texte(cle, valeur)}</p>')
    else:
        rang, mediane = int((valeurs > valeur).sum()) + 1, valeurs.median()
        ecart = (valeur - mediane) / abs(mediane or 1)
        place = f"Le plus haut des {len(valeurs)} {MOTS[niveau]}" if rang == 1 else f"{rang}e sur {len(valeurs)} {MOTS[niveau]}"
        if niveau in ("region", "commune") and rang == 1:
            place = place.replace("Le plus haut", "La plus haute")
        if cle == "evo":
            compare = f"pour une médiane à {texte(cle, mediane)}"
        elif abs(ecart) < .04:
            compare = "tout près de la médiane"
        elif abs(ecart) > 1.5:
            compare = "loin au-dessus de la médiane"
        else:
            compare = f"{round(abs(ecart) * 100)} % {'au-dessus' if ecart > 0 else 'en dessous'} de la médiane"
        st.html(f'<p class="valeur">{texte(cle, valeur)}</p><p class="phrase">{place}, {compare}. {mention(cle, tab)}</p>')
        # Répartition : 16 tranches, les 3 % les plus hauts regroupés dans la dernière
        bas, haut = valeurs.min(), valeurs.quantile(.97)
        def tranche(v):
            return int(np.clip((v - bas) / ((haut - bas) or 1) * 16, 0, 15))
        effectifs = np.bincount([tranche(v) for v in valeurs], minlength=16)
        barres = "".join(f'<i style="height:{max(3 if n else 0, 88 * n / effectifs.max()):.0f}px'
                         f'{";background:#FFC629" if k == tranche(valeur) else ""}"></i>' for k, n in enumerate(effectifs))
        st.html(f'<div class="histo" role="img" aria-label="Répartition des {MOTS[niveau]}">{barres}</div>'
                f'<div class="bouts"><span>{texte(cle, bas)}</span><span>{texte(cle, haut)} et plus</span></div>')
        proches = (valeurs.drop(choisie) - valeur).abs().nsmallest(4).index
        with st.container(gap=None, key="proches"):
            st.html("<h2>Valeurs les plus proches</h2>")
            for c in proches:
                st.button(f"{df.at[c, 'nom']} · **{texte(cle, serie[c])}**", key=f"proche_{c}", type="tertiary",
                          width="stretch", on_click=au_clic, args=(c,))
    if niveau == "departement":
        st.button("Ouvrir la fiche", type="primary", width="stretch", on_click=ouvrir_fiche, args=(choisie,))
        st.button("Retirer de ma sélection" if choisie in selection() else "Garder dans ma sélection", width="stretch",
                  on_click=garder, args=(choisie,))
    elif niveau == "region":
        st.button("Voir les départements", type="primary", width="stretch", on_click=aux_departements)
    else:
        st.page_link("page_agir.py", label="Voir les communes fragiles", width="stretch")
