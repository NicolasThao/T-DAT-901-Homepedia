"""Écran « Où agir » : les communes d'un département qui cumulent des fragilités."""

from html import escape

import pandas as pd
import streamlit as st

from carte_svg import carte
from indicateurs import nombre, texte
from interface import (EXEMPLE, aide, bulle, bulle_indicateur, departement, legende, liste_departements, liste_zones, mention,
                       tableau, zones)
from scores import FRAGILITES, SEUIL_FRAGILE, fragilites, majuscule

ORANGES = ["#DFE5ED", "#F6D3BD", "#EBA078", "#CC612B", "#8A3A0E"]
parent = departement()
deps = tableau("departement").valeurs
tab = tableau("commune", parent)
NOMS = {cle: nom for cle, nom, *_ in FRAGILITES}
PART = f"{100 * (1 - SEUIL_FRAGILE):.0f} %"
LIRE_LA_CARTE = bulle(
    "Lire la carte", f"On compte, pour chaque commune, les indicateurs cochés où elle est parmi les {PART} les plus touchées.",
    "Plus la couleur est foncée, plus les difficultés s’additionnent. Décochez un indicateur pour l’exclure du compte.", "up")
ORDRE = bulle("Ordre de la liste", "Les communes fragiles sur le plus d’indicateurs passent en premier.",
              "À égalité, la plus peuplée passe devant, car l’action y touche plus de monde.", "r")


def choisir(code):
    st.session_state[f"commune_{parent}"] = code


def survol(l):
    """Nom et fragilités de la commune, avec les indicateurs actifs qui n'y sont pas publiés."""
    inconnues = [NOMS[c].lower() for c in actives if pd.isna(l[c])]
    return (f"{l['nom']} : {compte(l['nb_fragilites'])}"
            + (f" (sans donnée : {', '.join(inconnues)})" if inconnues else ""))


def compte(n):
    return "aucune fragilité" if n == 0 else f"fragile sur {n} indicateur{'s' if n > 1 else ''}"


def aide_seuil(cle):
    seuil = tab.valeurs[cle].quantile(SEUIL_FRAGILE)
    return aide(cle) + ("" if pd.isna(seuil) else f"\n\n**Ici, une commune est fragile à partir de {texte(cle, seuil)}.**")


with st.container(key="bandeau"):
    with st.container(key="question", horizontal=True, vertical_alignment="center"):
        st.html("<h1>Comment réduire les inégalités :</h1>", width="content")
        liste_departements("dep_agir", "Département", deps, label_visibility="collapsed", width=420)
        st.html('<p class="titre">?</p>', width="content")
    resume = st.empty()

col_carte, col_liste = st.columns([3, 2], gap=None)
with col_carte, st.container(key="fond_carte"):
    with st.container(key="fragilites", horizontal=True, vertical_alignment="center"):
        st.html("<h2>Indicateurs pris en compte</h2>", width="content")
        actives = [c for c in NOMS if st.checkbox(NOMS[c] + (" (exemple)" if c in tab.exemples else ""), value=True,
                                                  key=f"fragilite_{c}", help=aide_seuil(c), persist_state="session")]
    df, seuils = fragilites(tab.valeurs, actives)
    choisie = st.session_state.get(f"commune_{parent}")
    if choisie not in df.index:
        choisie = df.index[0]
    z = df.loc[choisie]
    carte(zones("commune", parent), {c: ORANGES[n] for c, n in df["nb_fragilites"].items()},
          {c: survol(l) for c, l in df.iterrows()},
          f"Communes ({deps.at[parent, 'nom']}) colorées selon le nombre de fragilités cumulées", "carte_agir", choisir,
          choisie)
    st.html(f"<p><strong>Sur combien d’indicateurs la commune est-elle fragile ?</strong> {LIRE_LA_CARTE}</p>")
    legende([(ORANGES[n], str(n) if n else "Aucun") for n in range(len(actives) + 1)])

seuil = min(2, len(actives))
touchees = df[df["nb_fragilites"] >= seuil] if actives else df[:0]
fictives = [NOMS[c] for c in actives if c in tab.exemples]
phrase = "Cochez au moins un indicateur pour voir où agir."
if actives:
    phrase = (f"{len(touchees)} communes sur {len(df)} "
              + ("sont fragiles sur au moins deux indicateurs" if seuil > 1 else "sont fragiles sur cet indicateur")
              + f". {nombre(touchees['pop'].sum())} habitants y vivent.")
partielles = [f"{NOMS[c].lower()} ({n} communes sur {len(df)})" for c in actives if (n := int(df[c].notna().sum())) < .9 * len(df)]
if partielles:
    phrase += (f" Données incomplètes : {', '.join(partielles)}. Une commune sans donnée peut donc être plus fragile "
               "qu’affiché.")
if fictives:
    phrase += (" <strong>Résultat de démonstration</strong>, à ne pas utiliser pour une vraie commune : valeurs d’exemple "
               f"pour {', '.join(f.lower() for f in fictives)}.")
resume.html(f'<p class="resume"><strong>Une commune est fragile sur un indicateur quand elle compte parmi les {PART} les plus '
            f"touchées du département.</strong> {phrase}</p>")

with col_liste, st.container(key="priorites", gap=None):
    st.html(f"<h2>Commencer par ces communes {ORDRE} {EXEMPLE if fictives else ''}</h2>"
            "<p>Cliquez sur une commune pour voir ses chiffres</p>")
    for code, l in df.head(8).iterrows():
        raisons = [desc for cle, _, desc, *_ in FRAGILITES if l[f"frag_{cle}"]]
        with st.container(key=f"commune{'_choisie' if code == choisie else ''}_{code}", gap=None):
            st.button(f"**{l['nom']}** · {texte('pop', l['pop'])}", key=f"choisir_{code}", type="tertiary",
                      width="stretch", on_click=choisir, args=(code,))
            st.html(f'<p class="faible">{majuscule(", ".join(raisons) or "aucune fragilité retenue")}</p>')
    with st.container(key="chercher"):
        liste_zones(f"liste_commune_{parent}", "Chercher une commune", df["nom"].sort_values().to_dict(), choisie, choisir)

pistes = "".join(
    f"<div><span>{nom} : {texte(cle, z[cle])}, fragile dès {texte(cle, seuils[cle])}</span><strong>{piste}</strong><p>{detail}</p></div>"
    for cle, nom, _, piste, detail in FRAGILITES if z[f"frag_{cle}"])
st.html(f'<div class="pistes"><h2>Pistes pour {escape(z["nom"])}</h2><div>'
        + (pistes or "<div><strong>Pas de fragilité ici</strong><p>Choisissez une commune plus foncée sur la carte.</p></div>")
        + "</div></div>")


def bande(cle, nom):
    """Une ligne du bas de page : les communes sur un axe, la valeur de la commune choisie et l'écart entre communes."""
    titre = f"<strong>{nom} {bulle_indicateur(cle, 'up')} {mention(cle, tab)}</strong>"
    valeurs = tab.valeurs[cle].dropna()
    if len(valeurs) < 2 or valeurs.min() == valeurs.max():
        return f'<div class="ecart">{titre}<p>Pas assez de données.</p></div>'
    bas, haut, v, seuil = valeurs.min(), valeurs.max(), tab.valeurs.at[choisie, cle], seuils[cle]

    def x(valeur):
        return 1 + 98 * (valeur - bas) / (haut - bas)

    traits = "".join(f'<i style="left:{x(t):.1f}%"></i>' for t in valeurs)
    etat = ""
    if pd.notna(v):
        traits += f'<b style="left:{x(v):.1f}%"></b>'
        etat = (f'<p class="fragile">Fragile, le seuil est à {texte(cle, seuil)}</p>' if v >= seuil else
                f"<p>Sous le seuil de {texte(cle, seuil)}</p>")
    d1, d9 = valeurs.quantile(.1), valeurs.quantile(.9)
    rapport = ""
    if d1 > 0:
        r = nombre(d9 / d1, 1)
        explication = bulle("Écart entre communes", "On met de côté les 10 % de communes les moins touchées et les 10 % les plus "
                            f"touchées. Le niveau atteint chez les plus touchées est {r} fois celui des moins touchées.",
                            "À 1, il n’y aurait pas d’écart entre elles. Plus le chiffre monte, plus l’inégalité est forte.", "r up")
        rapport = f"<strong>× {r} {explication}</strong><p>écart entre communes</p>"
    return (f'<div class="ecart">{titre}<div><div class="traits" role="img" aria-label="{nom} par commune">'
            f'<u style="left:{x(seuil):.1f}%"></u>{traits}</div><div class="bouts"><span>Moins touchée, {texte(cle, bas)}</span>'
            f"<span>Plus touchée, {texte(cle, haut)}</span></div></div>"
            f"<div><strong>{texte(cle, v)}</strong>{etat}</div><div>{rapport}</div></div>")


with st.container(key="ecarts"):
    st.html(f'<h2 class="grand">L’écart d’une commune à l’autre</h2><p>Chaque trait bleu est une commune. Plus elle est à droite, '
            f"plus elle est touchée. Le trait jaune est {escape(z['nom'])}, et le fond orangé couvre les {PART} de communes les plus "
            "touchées.</p>")
    st.html("".join(bande(cle, nom) for cle, nom in NOMS.items()))
    st.html("<p>Homepedia mesure les inégalités avec la pauvreté, car le rapport entre hauts et bas revenus (D9/D1) n’est pas "
            "disponible par commune.</p>")
