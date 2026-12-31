"""
Homepedia — point d'entrée de l'app : menu en haut, une page par sujet.

Usage : .venv/Scripts/streamlit run app/main.py   (bases démarrées : docker compose -f db/docker-compose.yml up -d)
"""

import streamlit as st

st.navigation([
    st.Page("page_prix.py", title="Prix", icon=":material/euro:", default=True),
    st.Page("page_avis.py", title="Avis", icon=":material/forum:", url_path="avis"),
], position="top").run()
