"""Écran « Où ouvrir » : classer les départements selon l'activité et ce qui compte pour l'enseigne."""

from html import escape

import streamlit as st

from carte_svg import carte
from indicateurs import nombre
from interface import (EXEMPLE, MAX_SELECTION, RAMPE, aide, bulle, couleurs_par_classe, garder, ouvrir_fiche, selection,
                       tableau, zones)
from scores import ACTIVITES, CRITERES, HORS_BUDGET, POIDS, classement

BUDGET = 3000
SCORE = bulle("Score sur 100", "Il résume vos six critères, chacun pesant selon l’importance que vous lui donnez.",
              "100 : la zone est la meilleure de France sur tout ce qui compte pour vous. 50 : elle est dans la moyenne.")
tab = tableau("departement")
deps = tab.valeurs


def conseils():
    """Remet les poids conseillés pour l'activité choisie."""
    for (cle, *_), poids in zip(CRITERES, ACTIVITES[st.session_state.activite]):
        st.session_state[f"poids_{cle}"] = poids


def tout_remettre():
    conseils()
    st.session_state.budget, st.session_state.repartir = BUDGET, True


def garder_les_premiers():
    """Ajoute les trois premières à la sélection. Au-delà de cinq zones, les plus anciennes sortent."""
    st.session_state.selection = [*(c for c in selection() if c not in premiers), *premiers][-MAX_SELECTION:]


if "activite" not in st.session_state:
    st.session_state.activite, st.session_state.ouvertures = next(iter(ACTIVITES)), 10
    tout_remettre()

with st.container(key="bandeau"):
    with st.container(key="question", horizontal=True, vertical_alignment="center"):
        st.html("<h1>Où ouvrir mes</h1>", width="content")
        ouvertures = st.number_input("Nombre d’ouvertures", 3, 20, key="ouvertures", label_visibility="collapsed",
                                     width=190, persist_state="session")
        st.html('<p class="titre">prochaines</p>', width="content")
        st.selectbox("Activité", list(ACTIVITES), key="activite", label_visibility="collapsed", width=420,
                     on_change=conseils, persist_state="session")
        st.html('<p class="titre">?</p>', width="content")
    resume = st.empty()

col_criteres, col_carte, col_liste = st.columns([29, 48, 41], gap=None)

with col_criteres, st.container(key="criteres"):
    st.html("<h2>Ce qui compte pour vous</h2>")
    st.button("Réglages conseillés", type="tertiary", on_click=tout_remettre)
    poids = [st.select_slider(nom + (" :gray[(exemple)]" if cle in tab.exemples else ""), range(len(POIDS)),
                              format_func=POIDS.__getitem__, key=f"poids_{cle}", persist_state="session", help=aide(cle))
             for cle, nom, *_ in CRITERES]
    st.divider()
    budget = st.slider("Budget maximal du local" + (" :gray[(exemple)]" if "local" in tab.exemples else ""),
                       1000, 6000, step=100, format="%d €/m²", key="budget", persist_state="session")
    repartir = st.checkbox("Répartir le réseau, deux ouvertures au plus par région", key="repartir",
                           persist_state="session")

res = classement(deps, poids, budget, ouvertures, repartir)
retenus = res[res["rang"].notna()].sort_values("rang")
premiers = list(retenus.index[:3])

hors_budget = int((res["exclue"] == HORS_BUDGET).sum())
fictifs = [nom.lower() for (cle, nom, *_), p in zip(CRITERES, poids) if p and cle in tab.exemples]
phrase = "Aucune zone ne respecte ces limites."
if not any(poids):
    phrase = "Donnez de l’importance à au moins un critère pour obtenir un classement."
elif len(retenus):
    phrase = (f"{escape(retenus.iloc[0]['nom'])} arrive en tête avec {nombre(retenus.iloc[0]['score'])} sur 100. "
              f"Les {len(retenus)} zones couvrent {retenus['region'].nunique()} régions"
              + (f", et {hors_budget} départements dépassent votre budget." if hors_budget else "."))
if fictifs:
    phrase += (f" <strong>Classement de démonstration</strong> : {len(fictifs)} de vos critères reposent sur des "
               f"valeurs d’exemple ({', '.join(fictifs)}).")
resume.html(f'<p class="resume">{phrase}</p>')

with col_carte, st.container(key="fond_carte"):
    notes = res["score"].where(res["exclue"] == "")
    couleurs, _ = couleurs_par_classe(notes)

    carte(zones("departement"), couleurs, {c: f"{z['nom']} : {z['exclue'] or nombre(z['score']) + ' sur 100'}" for c, z in res.iterrows()},
          "Départements colorés selon leur score, avec les zones retenues numérotées", "carte_ouvrir",
          lambda code: st.session_state.update(zone_ouvrir=code), st.session_state.get("zone_ouvrir"),
          retenus["rang"].to_dict())
    rampe = "".join(f'<i style="background:{c}"></i>' for c in RAMPE)
    st.html(f'<div class="legende"><span>Moins adapté <span class="rampe">{rampe}</span> Plus adapté</span>'
            '<span><i class="hachures"></i>Hors budget ou données manquantes</span></div>')

with col_liste, st.container(key="classement"):
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute", key="tete_liste"):
        st.html(f"<h2>Vos {len(retenus)} zones {SCORE} {EXEMPLE if fictifs else ''}</h2>", width="content")
        st.button("Garder les 3 premières", type="primary", on_click=garder_les_premiers, disabled=not premiers)
    with st.container(height=760, border=False, gap=None, key="liste"):
        for code, z in retenus.iterrows():
            garde = code in selection()
            choisi = "_choisi" if code == st.session_state.get("zone_ouvrir") else ""
            with st.container(key=f"zone{choisi}_{code}", horizontal=True, vertical_alignment="center", wrap=False):
                st.html(f'<span class="plaque">{int(z["rang"])}</span>', width="content")
                with st.container(gap=None):
                    st.button(z["nom"], key=f"fiche_{code}", type="tertiary", on_click=ouvrir_fiche, args=(code,))
                    st.html(f'<p class="fort">{z["fort"]}</p><p class="faible">{z["faible"]}</p>')
                st.html(f'<span class="note">{nombre(z["score"])}</span>', width="content")
                st.button("", key=f"garder_{code}", icon=":material/check:" if garde else ":material/add:",
                          help=("Retirer de" if garde else "Garder dans") + f" ma sélection : {z['nom']}",
                          type="primary" if garde else "secondary", on_click=garder, args=(code,))
        if len(retenus) < ouvertures and any(poids):
            st.html(f'<p class="faible marge">Seulement {len(retenus)} zones respectent vos limites. Augmentez le budget '
                    "du local ou autorisez plus de deux ouvertures par région.</p>")
