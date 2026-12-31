"""
Homepedia — point d'entrée de l'app : en-tête commun et une page par écran.

Usage : .venv/Scripts/streamlit run app/main.py   (bases démarrées : docker compose -f db/docker-compose.yml up -d)
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
from indicateurs import INDICATEURS  # noqa: E402
from interface import selection, tableau  # noqa: E402

st.set_page_config(page_title="Homepedia", layout="wide")
st.html(Path(__file__).with_name("style.css"))

MENU = {
    "ouvrir": st.Page("page_ouvrir.py", title="Où ouvrir", default=True),
    "agir": st.Page("page_agir.py", title="Où agir", url_path="agir"),
    "carte": st.Page("page_carte.py", title="Carte", url_path="carte"),
    "donnees": st.Page("page_donnees.py", title="Données", url_path="donnees"),
}
FICHE = st.Page("page_fiche.py", title="Fiche territoire", url_path="fiche")
COMPARER = st.Page("page_comparer.py", title="Comparer", url_path="comparer")
DETAILS = [st.Page("page_prix.py", title="Prix par année", url_path="prix"),
           st.Page("page_avis.py", title="Avis en détail", url_path="avis")]

page = st.navigation([*MENU.values(), FICHE, COMPARER, *DETAILS], position="hidden")
if st.session_state.pop("aller_fiche", False) and page != FICHE:
    st.switch_page(FICHE)


def provenance():
    """Quels indicateurs sont réels, lesquels sont des exemples."""
    exemples = tableau("departement").exemples
    if not exemples:
        return
    with st.popover(f"{len(exemples)} indicateur{'s' if len(exemples) > 1 else ''} d’exemple sur {len(INDICATEURS)}", type="tertiary"):
        st.markdown(
            "**Valeurs inventées, en attendant les vraies données**  \n"
            + ", ".join(i.nom for i in INDICATEURS if i.cle in exemples)
            + ".\n\n**Données réelles**  \n"
            + ", ".join(i.nom for i in INDICATEURS if i.cle not in exemples)
            + ".\n\nChaque valeur inventée porte la mention « exemple », à l’écran et dans les exports.")


with st.container(key="app", gap=None):
    with st.container(key="entete", horizontal=True, vertical_alignment="center"):
        with st.container(key="logo", width="content"):
            st.page_link(MENU["ouvrir"], label="Homepedia")
        with st.container(key="menu", horizontal=True, width="content", gap=None):
            for cle, p in MENU.items():
                with st.container(key=f"menu_{cle}_actif" if p == page else f"menu_{cle}", width="content"):
                    st.page_link(p)
        st.space("stretch")
        provenance()
        with st.container(key="comparer", width="content"):
            st.page_link(COMPARER, label=f"Comparer ma sélection **{len(selection())}**")
    with st.container(key="ancienne_page" if page in DETAILS else "page", gap=None):
        page.run()
