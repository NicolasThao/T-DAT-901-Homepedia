"""
Homepedia — page Avis : sentiment des avis d'habitants par département ou région, et ses 12 thèmes au clic.

Page de app/main.py (menu).
"""

import sys
from pathlib import Path

import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

sys.path.insert(0, str(Path(__file__).resolve().parent))
import donnees  # noqa: E402
from carte import (LIBELLES_SENTIMENT, SEUIL_AVIS, classe_sentiment, classes_sentiment,  # noqa: E402
                   construire_carte_sentiment, contour_selection, euros, sentiment_affichable)
from fiche_avis import STYLE, fiche_html, periode, themes_zone  # noqa: E402

NIVEAUX = {"Départements": "departement", "Régions": "region"}
INVITE = {"departement": "Chercher un département", "region": "Chercher une région"}

st.set_page_config(page_title="Homepedia — Avis des habitants", layout="wide")
st.html(STYLE + "<style>.stMainBlockContainer{padding-top:3.75rem;padding-bottom:1rem}</style>")

zones_cache = st.cache_data(ttl=3600, show_spinner="Chargement des avis…")(donnees.zones_sentiment)
provenance_cache = st.cache_data(ttl=3600)(donnees.provenance_avis)

regions = zones_cache("region")
if not any(z["avis"] for z in regions):
    zones_cache.clear()  # ne pas garder « vide » une heure après le chargement
    st.header("Avis des habitants", anchor=False)
    st.info("Les avis ne sont pas encore chargés. Copier du bucket OVHcloud vers `data/lac` les dossiers `argent/avis`, "
            "`argent/avis_nlp`, `argent/notes_communes`, `or/indicateurs_avis` et `or/controles_avis`, lancer "
            "`python db/load_avis.py`, puis recharger la page.")
    st.stop()
france = donnees.moyenne_france(regions)

st.session_state.setdefault("niveau_avis", "Départements")


def choisir_au_clic(cle_carte, cle_zone):
    """Clic sur la carte : la zone cliquée devient celle de la liste, donc de la fiche."""
    dessin = (st.session_state.get(cle_carte) or {}).get("last_active_drawing")
    if dessin:
        st.session_state[cle_zone] = dessin["properties"]["code"]


def voir_region(code):
    st.session_state.niveau_avis, st.session_state["zone_region"] = "Régions", code


st.header("Avis des habitants", anchor=False)
onglet_carte, onglet_tableau = st.tabs(["Carte", "Tableau"])

with onglet_carte:
    col_carte, col_fiche = st.columns([11, 9], gap="large")

    # Filtres et fiche à côté de la carte : rien à faire défiler pour changer de zone
    with col_fiche:
        col_niveau, col_zone = st.columns([1, 1], vertical_alignment="bottom")
        libelle_niveau = col_niveau.radio("Afficher", list(NIVEAUX), key="niveau_avis", horizontal=True)
        niveau = NIVEAUX[libelle_niveau]
        zones = zones_cache(niveau) if niveau != "region" else regions
        par_code = {z["code"]: z for z in zones}
        cle_zone = f"zone_{niveau}"
        code = col_zone.selectbox(
            "Zone", list(par_code), index=None, key=cle_zone, placeholder=INVITE[niveau],
            format_func=lambda c: f"{par_code[c]['nom']} ({c})" if niveau == "departement" else par_code[c]["nom"])
        zone = par_code.get(code)
        st.html(fiche_html(zone or france, france))
        if zone and not sentiment_affichable(zone) and niveau == "departement":
            region = next(z for z in regions if z["code"] == zone["region"])
            if sentiment_affichable(region):
                st.button(f"Voir la région {region['nom']} ({euros(region['avis'])} avis)", on_click=voir_region,
                          args=(region["code"],))

    with col_carte:
        encart = niveau == "departement"
        carte, _ = construire_carte_sentiment(zones, encart)
        cle_carte = f"carte_avis_{niveau}"
        st_folium(carte, key=cle_carte, height=560, use_container_width=True,
                  returned_objects=["last_active_drawing", "last_object_clicked"],
                  feature_group_to_add=contour_selection(zone, encart),
                  on_change=lambda: choisir_au_clic(cle_carte, cle_zone))
        cases = "".join(f'<span><i style="background:{c}"></i>{libelle} ({intervalle})</span>'
                        for c, libelle, intervalle in classes_sentiment())
        st.html(f'<div class="legende">{cases}<span><i></i>moins de {SEUIL_AVIS} avis</span></div>')
        st.caption("Cliquer une zone pour voir ses thèmes. Ce score décrit les avis publiés en ligne, "
                   "pas la qualité de vie : il ne classe pas les territoires.")

with onglet_tableau:
    tableau = pd.DataFrame([{
        "Zone": z["nom"], "Code": z["code"],
        "Sentiment (1 à 5)": round(z["sentiment"], 2) if sentiment_affichable(z) else None,
        "Lecture": LIBELLES_SENTIMENT[classe_sentiment(z["sentiment"])] if sentiment_affichable(z)
                   else f"moins de {SEUIL_AVIS} avis",
        "Avis analysés": z["avis"],
        "Positifs (%)": round(100 * z["part_positif"]) if sentiment_affichable(z) else None,
        "Négatifs (%)": round(100 * z["part_negatif"]) if sentiment_affichable(z) else None,
        **{donnees.THEMES[cle]: round(note, 2) if note is not None and sentiment_affichable(z) else None
           for cle, _, _, note in themes_zone(z)},
    } for z in zones]).sort_values("Sentiment (1 à 5)", ascending=False, na_position="last")
    notes = ["Sentiment (1 à 5)", *donnees.THEMES.values()]
    st.dataframe(tableau, hide_index=True, width="stretch", height=560,
                 column_config={c: st.column_config.NumberColumn(format="%.2f") for c in notes})
    st.download_button("Exporter en CSV", tableau.to_csv(index=False).encode("utf-8"),
                       file_name=f"avis_{niveau}.csv", mime="text/csv")

lot, date = provenance_cache()
with st.expander("D'où viennent ces scores ?"):
    st.markdown(
        f"- **Sources** : Reddit, Routard, villesavivre.fr et villes-en-france.fr"
        f"{', de ' + periode(france) if periode(france) else ''}. La collecte Reddit est encore incomplète : certaines villes manquent.\n"
        "- **Calcul** : un modèle de langue lit chaque avis en français et lui donne un sentiment de 1 (négatif) à "
        "5 (positif). Le score d'une zone est la moyenne de ses avis. Les avis dans une autre langue ne sont pas notés.\n"
        "- **À garder en tête** : la source compte. Les avis de voyageurs (Routard) sont plus positifs que ceux "
        "d'habitants (villesavivre.fr). Deux zones aux sources différentes se comparent mal.\n"
        f"- **Lot** {lot}, calculé sur OVHcloud Data Platform le {date.astimezone():%d/%m/%Y}.")
