"""Fiche d'une zone (HTML) : son score, sa répartition et ses 12 thèmes. Sans Streamlit : testable seule."""

from html import escape

from carte import (COULEURS_SENTIMENT, LIBELLES_SENTIMENT, SEUIL_AVIS, classe_sentiment, euros, note_texte,
                   sentiment_affichable)
from donnees import THEMES

MIN_AVIS_THEME = 5   # en dessous, le thème n'est pas noté (seuil du pipeline)
ECART_TYPE = 1.5     # plus forte dispersion des avis mesurée dans un département (lot 20261230T170616Z) : prudent

STYLE = """<style>
.fiche{font-size:.875rem;line-height:1.4}
.fiche h2{font-size:1.35rem;font-weight:600;margin:0;padding:0;line-height:1.3}
.fiche .score{display:flex;align-items:baseline;gap:.5rem;margin:.1rem 0}
.fiche .note{font-size:2.6rem;font-weight:600;line-height:1.15}
.fiche .classe{font-size:1rem;font-weight:600}
.fiche .discret{opacity:.72}
.fiche .pastille{display:inline-block;width:12px;height:12px;border-radius:50%;box-shadow:0 0 0 1px rgba(11,11,11,.35)}
.fiche .barre{display:flex;gap:2px;height:8px;margin:.7rem 0 .3rem}
.fiche .barre span{border-radius:2px}
.fiche table{width:100%;border-collapse:collapse;margin-top:.8rem}
.fiche th{font-weight:400;opacity:.72;font-size:.78rem;text-align:left;padding:0 0 .2rem}
.fiche td{padding:.2rem 0;border-top:1px solid rgba(128,128,128,.22)}
.fiche .nombre{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap;padding-left:.8rem}
.fiche .axe{width:42%}
.fiche .piste{position:relative;height:16px}
.fiche .piste::before{content:"";position:absolute;left:0;right:0;top:7.5px;height:1px;background:rgba(128,128,128,.5)}
.fiche .piste .pastille{position:absolute;top:2px;margin-left:-6px}
.fiche .repere{position:absolute;top:0;height:16px;width:2px;margin-left:-1px;background:currentColor;opacity:.55}
.fiche .bouts{display:flex;justify-content:space-between}
.fiche .indicatif{opacity:.62}
.legende{display:flex;flex-wrap:wrap;gap:.2rem 1.1rem;font-size:.82rem}
.legende span{display:inline-flex;align-items:center;gap:.4rem;white-space:nowrap}
.legende i{width:14px;height:14px;border-radius:3px;box-shadow:0 0 0 1px rgba(128,128,128,.4)}
</style>"""


def comparaison(zone, france):
    """Position par rapport à la moyenne nationale ; « proche » tant que l'écart peut venir du hasard."""
    ecart, marge = zone["sentiment"] - france["sentiment"], 1.96 * ECART_TYPE / zone["avis"] ** 0.5
    if abs(ecart) <= marge:
        return "Proche de la moyenne nationale"
    return "Au-dessus de la moyenne nationale" if ecart > 0 else "En dessous de la moyenne nationale"


def themes_zone(zone):
    """[(clé, nombre d'avis, part, sentiment)] dans l'ordre de THEMES ; sentiment None sous 5 avis."""
    lignes = []
    for cle, (part, note) in zone["themes"].items():
        n = round((part or 0) * zone["avis"])
        lignes.append((cle, n, part or 0, note if n >= MIN_AVIS_THEME else None))
    return lignes


def _pastille(note, style=""):
    return f'<span class="pastille" style="background:{COULEURS_SENTIMENT[classe_sentiment(note)]};{style}"></span>'


def _position(note):
    return f"left:{(note - 1) / 4 * 100:.1f}%"


def _repartition(zone):
    parts = {"positifs": round(100 * zone["part_positif"]), "négatifs": round(100 * zone["part_negatif"])}
    parts["neutres"] = 100 - sum(parts.values())  # le total affiché fait toujours 100 %
    couleurs = {"négatifs": COULEURS_SENTIMENT[0], "neutres": COULEURS_SENTIMENT[2], "positifs": COULEURS_SENTIMENT[4]}
    barre = "".join(f'<span style="flex:{parts[k]};background:{c}"></span>'
                    for k, c in couleurs.items() if parts[k] > 0)
    texte = " · ".join(f"{parts[k]} % {k}" for k in couleurs)
    return f'<div class="barre" role="img" aria-label="{texte}">{barre}</div><div class="discret">{texte}</div>'


def _themes(zone, france):
    lignes = []
    for cle, n, part, note in themes_zone(zone):
        reference = france["themes"][cle][1]
        if note is None:
            piste, valeur = "", "—"
        else:
            repere = (f'<span class="repere" style="{_position(reference)}"></span>'
                      if zone["code"] and reference is not None else "")
            piste = f'<div class="piste">{repere}{_pastille(note, _position(note))}</div>'
            valeur = note_texte(note)
        info = f"{euros(n)} avis" + (f", moyenne France {note_texte(reference)}" if reference is not None else "")
        lignes.append(f'<tr class="{"indicatif" if n < SEUIL_AVIS else ""}" title="{THEMES[cle]} : {info}">'
                      f'<td>{THEMES[cle]}</td><td class="axe">{piste}</td>'
                      f'<td class="nombre">{valeur}</td><td class="nombre">{part:.0%}</td></tr>'.replace("%</td>", " %</td>"))
    pied = []
    if zone["code"]:
        pied.append("Trait vertical : moyenne France du thème.")
    if any(n < SEUIL_AVIS for _, n, _, _ in themes_zone(zone)):
        pied.append(f"En gris : moins de {SEUIL_AVIS} avis, à prendre avec prudence.")
    if any(note is None for _, _, _, note in themes_zone(zone)):
        pied.append(f"Tiret : moins de {MIN_AVIS_THEME} avis, non noté.")
    return ('<table><thead><tr><th>Thème</th><th class="axe"><div class="bouts"><span>négatif</span><span>positif</span>'
            '</div></th><th class="nombre">Score</th><th class="nombre">Cité dans</th></tr></thead>'
            f'<tbody>{"".join(lignes)}</tbody></table><div class="discret" style="margin-top:.4rem">{" ".join(pied)}</div>')


def periode(zone):
    """« 2005 à 2026 », ou une chaîne vide si aucun avis n'est daté."""
    if not (zone["date_min"] and zone["date_max"]):
        return ""
    return f"{zone['date_min']:%Y} à {zone['date_max']:%Y}"


def fiche_html(zone, france):
    nom = escape(zone["nom"])
    if not sentiment_affichable(zone):
        compte = "Aucun avis analysé" if not zone["avis"] else f"{zone['avis']} avis analysé{'s' if zone['avis'] > 1 else ''}"
        return (f'<div class="fiche"><h2>{nom}</h2><p>{compte} : c\'est trop peu pour un score fiable '
                f"(minimum {SEUIL_AVIS}).</p></div>")
    rang = classe_sentiment(zone["sentiment"])
    position = (f"{comparaison(zone, france)} ({note_texte(france['sentiment'])}). " if zone["code"] else "")
    annees = f", {periode(zone)}" if periode(zone) else ""
    return (f'<div class="fiche"><h2>{nom}</h2>'
            f'<div class="score"><span class="note">{note_texte(zone["sentiment"])}</span><span class="discret">sur 5</span>'
            f'{_pastille(zone["sentiment"])}<span class="classe">{LIBELLES_SENTIMENT[rang]}</span></div>'
            f'<div>{position}{euros(zone["avis"])} avis analysés{annees}.</div>'
            f"{_repartition(zone)}{_themes(zone, france)}</div>")
