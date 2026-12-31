"""Écran « Où agir » : les communes d'un département qui cumulent des fragilités."""

from html import escape

import pandas as pd
import streamlit as st

from carte_svg import carte
from indicateurs import nombre, texte
from interface import EXEMPLE, departement, legende, liste_departements, liste_zones, mention, tableau, zones
from scores import FRAGILITES, SEUIL_FRAGILE, fragilites, majuscule

ORANGES = ["#DFE5ED", "#F6D3BD", "#EBA078", "#CC612B", "#8A3A0E"]
parent = departement()
deps = tableau("departement").valeurs
tab = tableau("commune", parent)
NOMS = {cle: nom for cle, nom, *_ in FRAGILITES}


def choisir(code):
    st.session_state[f"commune_{parent}"] = code


def bulle(l):
    """Nom et fragilités de la commune, avec les indicateurs actifs qui n'y sont pas publiés."""
    inconnues = [NOMS[c].lower() for c in actives if pd.isna(l[c])]
    return (f"{l['nom']} : {compte(l['nb_fragilites']).lower()}"
            + (f" (sans donnée : {', '.join(inconnues)})" if inconnues else ""))


def compte(n):
    return "Aucune fragilité" if n == 0 else f"{n} fragilité{'s' if n > 1 else ''}"


with st.container(key="bandeau"):
    with st.container(key="question", horizontal=True, vertical_alignment="center"):
        st.html("<h1>Comment réduire les inégalités :</h1>", width="content")
        liste_departements("dep_agir", "Département", deps, label_visibility="collapsed", width=420)
        st.html('<p class="titre">?</p>', width="content")
    resume = st.empty()

col_carte, col_liste = st.columns([3, 2], gap=None)
with col_carte, st.container(key="fond_carte"):
    actives = st.pills("Fragilités à repérer", list(NOMS), selection_mode="multi", default=list(NOMS), key="fragilites",
                       format_func=lambda c: NOMS[c] + (" (exemple)" if c in tab.exemples else ""),
                       persist_state="session")
    df, seuils = fragilites(tab.valeurs, actives)
    choisie = st.session_state.get(f"commune_{parent}")
    if choisie not in df.index:
        choisie = df.index[0]
    z = df.loc[choisie]
    carte(zones("commune", parent), {c: ORANGES[n] for c, n in df["nb_fragilites"].items()},
          {c: bulle(l) for c, l in df.iterrows()},
          f"Communes ({deps.at[parent, 'nom']}) colorées selon le nombre de fragilités cumulées", "carte_agir", choisir,
          choisie)
    legende([(ORANGES[n], compte(n)) for n in range(len(actives) + 1)])

seuil = min(2, len(actives))
touchees = df[df["nb_fragilites"] >= seuil] if actives else df[:0]
fictives = [NOMS[c] for c in actives if c in tab.exemples]
phrase = "Choisissez au moins une fragilité pour voir où agir."
if actives:
    phrase = (f"{len(touchees)} communes sur {len(df)} "
              + ("cumulent au moins deux fragilités" if seuil > 1 else "sont touchées par cette fragilité")
              + f". {nombre(touchees['pop'].sum())} habitants y vivent.")
partielles = [f"{NOMS[c].lower()} ({n} communes sur {len(df)})" for c in actives if (n := int(df[c].notna().sum())) < .9 * len(df)]
if partielles:
    phrase += (f" Données incomplètes : {', '.join(partielles)}. Une commune sans donnée peut donc être plus fragile "
               "qu’affiché.")
if fictives:
    phrase += (" <strong>Résultat de démonstration</strong>, à ne pas utiliser pour une vraie commune : valeurs d’exemple "
               f"pour {', '.join(f.lower() for f in fictives)}.")
resume.html(f'<p class="resume">{phrase}</p>')

with col_liste, st.container(key="priorites", gap=None):
    st.html(f"<h2>Commencer par ces communes {EXEMPLE if fictives else ''}</h2><p>Les plus fragiles d’abord, puis les plus peuplées</p>")
    for code, l in df.head(6).iterrows():
        raisons = [desc for cle, _, desc, *_ in FRAGILITES if l[f"frag_{cle}"]]
        with st.container(key=f"commune{'_choisie' if code == choisie else ''}_{code}", gap=None):
            st.button(f"**{l['nom']}** · {texte('pop', l['pop'])}", key=f"choisir_{code}", type="tertiary",
                      width="stretch", on_click=choisir, args=(code,))
            st.html(f'<p class="faible">{majuscule(", ".join(raisons) or "aucune fragilité retenue")}</p>')
    with st.container(key="chercher"):
        liste_zones(f"liste_commune_{parent}", "Chercher une commune", df["nom"].sort_values().to_dict(), choisie, choisir)
    pistes = "".join(f"<div><strong>{piste}</strong><p>{detail}</p></div>"
                     for cle, _, _, piste, detail in FRAGILITES if z[f"frag_{cle}"])
    st.html(f'<div class="pistes"><h2>Pistes pour {escape(z["nom"])}</h2>'
            + (pistes or "<div><strong>Pas de fragilité retenue ici</strong><p>Choisissez une commune plus foncée sur la "
                         "carte.</p></div>") + "</div>")

with st.container(key="ecarts"):
    st.html(f'<h2 class="grand">L’écart d’une commune à l’autre</h2><p>Chaque trait est une commune, {escape(z["nom"])} est '
            "en jaune. Homepedia mesure l’écart avec la pauvreté, car le rapport entre hauts et bas revenus n’est pas publié "
            "à la commune.</p>")
    lignes = ""
    for cle, nom, *_ in FRAGILITES:
        valeurs = tab.valeurs[cle].dropna()
        if len(valeurs) < 2 or valeurs.min() == valeurs.max():
            lignes += f'<div class="ecart"><strong>{nom} {mention(cle, tab)}</strong><p>Pas assez de données.</p></div>'
            continue
        bas, etendue = valeurs.min(), valeurs.max() - valeurs.min()

        def x(v):
            return 1 + 98 * (v - bas) / etendue

        traits = "".join(f'<i style="left:{x(v):.1f}%"></i>' for v in valeurs)
        if choisie in valeurs:
            traits += f'<b style="left:{x(valeurs[choisie]):.1f}%"></b>'
        d1, d9 = valeurs.quantile(.1), valeurs.quantile(.9)
        rapport = (f" Écart de 1 à {nombre(d9 / d1, 1)} entre communes peu et très touchées (10 % de chaque côté)."
                   if d1 > 0 else "")
        lignes += (f'<div class="ecart"><strong>{nom} {mention(cle, tab)}</strong><div class="traits" role="img" '
                   f'aria-label="{nom} par commune"><u style="left:{x(seuils[cle]):.1f}%"></u>{traits}</div>'
                   f"<p>{escape(z['nom'])} : {texte(cle, tab.valeurs.at[choisie, cle])}.{rapport}</p></div>")
    st.html(lignes)
    legende([("#F9E3D6", f"Zone fragile : les {100 * (1 - SEUIL_FRAGILE):.0f} % de communes les plus touchées")])
