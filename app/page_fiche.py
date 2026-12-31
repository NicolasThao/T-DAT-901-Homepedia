"""Écran « Fiche territoire » : tout ce qu'on sait d'un département."""

from html import escape

import altair as alt
import pandas as pd
import streamlit as st
from pymongo.errors import PyMongoError

from carte import LIBELLES_SENTIMENT, SEUIL_AVIS, classe_sentiment, note_texte, sentiment_affichable
from donnees import THEMES as THEMES_AVIS
from fiche_avis import themes_zone
from indicateurs import INDICATEURS, SANS_DVF, THEMES, nombre, texte
from interface import (EXEMPLE, bulle, bulle_indicateur, departement, export, garder, image_zone, liste_departements, mention, mots_avis,
                       prix_par_pieces, selection, series_prix, tableau, zones, zones_sentiment)
from nuage import nuage
from scores import position

MIN_MOTS = 5  # en dessous, pas de nuage
MEDIANE = bulle("Médiane", "La valeur du département qui se trouve juste au milieu du classement.",
                "La moitié des départements est au-dessus, l’autre moitié en dessous.")

tab, regions = tableau("departement"), tableau("region").valeurs
deps = tab.valeurs
code = departement()
z = deps.loc[code]
place = {i.cle: position(deps[i.cle])[code] for i in INDICATEURS}

with st.container(key="plaque_fiche"), st.container(key="plaque_filet", horizontal=True, vertical_alignment="center"):
    contour = next(t for t in zones("departement") if t["code"] == code)
    st.html(f'<div class="identite">{image_zone(contour)}<div><p>Département {code}, '
            f'{escape(regions.at[z["region"], "nom"])}</p><h1>{escape(z["nom"])}</h1></div></div>')
    with st.container(width=280, key="plaque_actions"):
        st.button("Retirer de ma sélection" if code in selection() else "Garder dans ma sélection", type="primary",
                  width="stretch", on_click=garder, args=(code,))
        liste_departements("dep_fiche", "Changer de département", deps)


# --- Trois réponses -------------------------------------------------------------------------------

def niveau(cle, haut, moyen, bas):
    p = place[cle]
    return haut if p > .66 else bas if p < .34 else moyen


def reponse(cles, phrase):
    """Phrase construite sur ces indicateurs, ou l'absence de données ; signale les valeurs d'exemple."""
    if any(pd.isna(z[c]) for c in cles):
        return "Pas de données de vente pour ce département."
    return phrase() + (f" {EXEMPLE}" if any(c in tab.exemples for c in cles) else "")


tendance = "encore en hausse" if z["evo"] > .8 else "en baisse" if z["evo"] < -.8 else "stables"
reponses = [
    ("Est-ce le moment d’acheter ?", reponse(["prix", "evo"], lambda: (
        f"Prix {niveau('prix', 'élevés', 'dans la moyenne', 'bas')}, {tendance} sur un an ({texte('evo', z['evo'])})."))),
    ("Est-ce un bon endroit où ouvrir ?", reponse(["local", "dens"], lambda: (
        f"Locaux {niveau('local', 'chers', 'à prix moyen', 'abordables')} et marché "
        f"{niveau('dens', 'très actif', 'régulier', 'calme')}."))),
    ("Peut-on s’y loger ?", reponse(["bien", "eff"], lambda: (
        f"Un bien médian coûte {nombre(z['eff'], 1)} années de niveau de vie, "
        f"{niveau('eff', 'plus qu’ailleurs', 'comme ailleurs', 'moins qu’ailleurs')}."))),
]
with st.container(key="reponses"):
    st.html('<div class="trois">' + "".join(f"<div><h2>{q}</h2><p>{r}</p></div>" for q, r in reponses) + "</div>")

# --- Prix dans le temps et par nombre de pièces ---------------------------------------------------
col_courbe, col_pieces = st.columns([3, 2], gap=None)
with col_courbe, st.container(key="courbe"):
    series = series_prix(list(deps.index))
    st.html(f"<h2>Prix au m²{f' depuis {series.index[0]}' if len(series) else ''} {MEDIANE}</h2>")
    if code in series:
        comparaison = pd.DataFrame({z["nom"]: series[code], "Médiane des départements": series.median(axis=1)})
        fin = comparaison.iloc[-1]
        st.html(f"<p>En {series.index[-1]}, {nombre(fin.iloc[0])} €/m² contre {nombre(fin.iloc[1])} pour la médiane</p>")
        points = comparaison.rename_axis("Année").reset_index().melt("Année", var_name="Zone", value_name="Prix au m²")
        points["Libellé"] = points["Prix au m²"].map(lambda v: "" if pd.isna(v) else nombre(v) + " €/m²")
        base = alt.Chart(points).encode(
            x=alt.X("Année:O", title=None, axis=alt.Axis(labelAngle=0, labelFontSize=13)),
            y=alt.Y("Prix au m²:Q", title=None, scale=alt.Scale(zero=False, padding=20),
                    axis=alt.Axis(tickCount=5, labelFontSize=13,
                                  labelExpr="replace(format(datum.value, ',d'), ',', '\u202f')")),
            color=alt.Color("Zone:N", scale=alt.Scale(domain=list(comparaison), range=["#1B3F94", "#8792A6"]),
                            legend=alt.Legend(title=None, orient="top", labelFontSize=14, labelLimit=300)),
            tooltip=["Zone", "Année:O", alt.Tooltip("Libellé", title="Prix")])
        st.altair_chart(base.mark_line(strokeWidth=3.5) + base.mark_point(size=90, filled=True, opacity=1), height=300,
                        alt="Prix au m² du département et médiane des départements, par année")
    else:
        st.html("<p>" + ("Les ventes de ce département ne sont pas publiées dans DVF." if code in SANS_DVF else
                         "Pas assez de ventes pour tracer une courbe.") + "</p>")

with col_pieces, st.container(key="pieces"):
    pieces, invente = prix_par_pieces(code, tab.annee, z["prix"])
    st.html(f"<h2>Prix au m², du T1 au T5+ {EXEMPLE if invente else ''}</h2>")
    if pieces:
        plus_haut = max((p for _, p in pieces if p), default=1)
        st.html('<div class="barres">' + "".join(
            f'<span>{n}</span><i style="width:{100 * (p or 0) / plus_haut:.0f}%"></i>'
            f"<b>{nombre(p) + ' €/m²' if p else 'Trop peu de ventes'}</b>" for n, p in pieces) + "</div>")
    else:
        st.html("<p>Pas de données de vente pour ce département.</p>")

# --- Avis -----------------------------------------------------------------------------------------
TONS = ["#C2602C", "#EBA078", "#C9D1DD", "#5880C4", "#1B3F94"]  # de négatif à positif
with st.container(key="avis"):
    avis = next((a for a in zones_sentiment("departement") if a["code"] == code), None)
    if avis and sentiment_affichable(avis):
        themes = sorted((t for t in themes_zone(avis) if t[3] is not None), key=lambda t: -t[1])
        fiables = [t for t in themes if t[1] >= SEUIL_AVIS]
        phrase = "d’avis positifs."
        if len(fiables) > 1:
            mieux, pire = max(fiables, key=lambda t: t[3]), min(fiables, key=lambda t: t[3])
            phrase += (f" Point fort : {THEMES_AVIS[mieux[0]].lower()}. "
                       f"Point faible : {THEMES_AVIS[pire[0]].lower()}.")
        lignes = "".join(
            f'<span>{THEMES_AVIS[cle]}</span><i style="width:{100 * n / themes[0][1]:.0f}%;'
            f'background:{TONS[classe_sentiment(note)]}"></i><b>{note_texte(note)} sur 5</b>' for cle, n, _, note in themes)
        cles_legende = "".join(f'<span><i style="background:{c}"></i>{nom}</span>' for c, nom in zip(TONS, LIBELLES_SENTIMENT))
        st.html(f'<div class="deux"><div><h2>Ce qu’en disent les avis</h2><p class="geant">{texte("avis", z["avis"])}</p>'
                f'<p class="phrase">{phrase}</p><p>{nombre(avis["avis"])} avis analysés</p></div>'
                f'<div><div class="legende">{cles_legende}<span>La longueur suit le nombre d’avis qui en parlent</span></div>'
                f'<div class="barres larges">{lignes}</div></div></div>')
        try:
            mots, nb_lus = mots_avis(code)
        except PyMongoError:
            st.html('<p class="filet_haut">Les mots des avis ne sont pas disponibles : la base MongoDB ne répond pas.</p>')
        else:
            if len(mots) >= MIN_MOTS:
                with st.container(key="mots"):
                    nuage(mots, nb_lus, f"nuage_{code}")
            else:
                st.html('<p class="filet_haut">Trop peu d’avis pour faire ressortir les mots qui reviennent.</p>')
    else:
        st.html(f"<h2>Ce qu’en disent les avis</h2><p>Moins de {SEUIL_AVIS} avis analysés pour ce département : c’est "
                "trop peu pour en tirer une tendance.</p>")

# --- Tous les chiffres ----------------------------------------------------------------------------
with st.container(key="chiffres"):
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.html(f"<h2>Tous les chiffres</h2><p>Le carré jaune situe {escape(z['nom'])} parmi les 96 départements : à "
                "gauche les valeurs les plus basses, à droite les plus hautes, au trait gris la médiane</p>", width=640)
        export("Télécharger la fiche", pd.DataFrame(
            [{"Indicateur": i.nom, "Valeur": z[i.cle], "Unité": i.unite,
              "Origine": "exemple" if i.cle in tab.exemples else "réel"} for i in INDICATEURS]), f"homepedia-{code}.csv")

    def ligne(i):
        repere = "" if pd.isna(z[i.cle]) else f'<b style="left:{3 + 94 * place[i.cle]:.1f}%"></b>'
        return (f'<div class="chiffre"><span>{i.nom} {bulle_indicateur(i.cle, "up")} {mention(i.cle, tab)}</span>'
                f'<i class="axe">{repere}</i><strong>{texte(i.cle, z[i.cle])}</strong></div>')

    st.html('<div class="colonnes">' + "".join(
        f"<section><h3>{t}</h3>{''.join(ligne(i) for i in INDICATEURS if i.theme == t)}</section>" for t in THEMES) + "</div>")
