"""Nuage des mots qui reviennent dans les avis (composant Streamlit). Les comptes viennent de mots.compter."""

from pathlib import Path

import streamlit as st

from donnees import THEMES
from mots import THEME_DU_MOT

CSS = """
.nuage{font:15px/1.45 "Instrument Sans",system-ui,sans-serif;color:#33405A;padding:4px}
.tete{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px 32px}
.tete>div:first-child{flex:1 1 420px}
h3{margin:0;font-size:17px;font-weight:650;color:#12203F}
p{margin:4px 0 0}
.phrase{min-height:2.9em}
.filtres{display:flex;flex-wrap:wrap;gap:8px}
button{min-height:44px;padding:0 16px;border-radius:4px;border:1.5px solid var(--ton);background:#fff;color:var(--ton);
  font:600 15px "Instrument Sans",system-ui,sans-serif;cursor:pointer}
button[aria-pressed=true]{background:var(--ton);color:#fff}
button:focus-visible,text:focus-visible{outline:3px solid #FFC629;outline-offset:2px}
svg{display:block;width:100%;margin-top:14px;overflow:visible}
text{font-family:"Bricolage Grotesque",sans-serif;font-stretch:85%;font-weight:700;text-anchor:middle;cursor:pointer;
  font-optical-sizing:none} /* largeur proportionnelle à la taille : la mesure à 100 px vaut pour toutes */
text:hover,text[aria-selected=true]{text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:4px}
.legende{display:flex;flex-wrap:wrap;gap:4px 20px;font-size:13.5px;margin-top:14px}
.legende span{display:inline-flex;align-items:center;gap:8px}
.legende i{width:20px;height:12px}
"""
HTML = f"""<div class="nuage">
<div class="tete"><div><h3>Les mots qui reviennent</h3><p class="phrase" aria-live="polite"></p></div>
<div class="filtres" role="group" aria-label="Filtrer les mots"></div></div>
<div><svg role="listbox" aria-label="Mots les plus cités, du plus au moins fréquent"></svg></div>
<div class="legende"><span><i style="background:#1B3F94"></i>Au moins la moitié d’avis positifs</span>
<span><i style="background:#A8430F"></i>Plus d’avis négatifs que positifs</span>
<span><i style="background:#55617A"></i>Partagé</span>
<span>Cliquez sur un mot pour voir son poids. {len(THEME_DU_MOT)} mots du cadre de vie sont recherchés</span></div></div>"""

_composant = st.components.v2.component("nuage_mots", html=HTML, css=CSS,
                                        js=Path(__file__).with_suffix(".js").read_text(encoding="utf-8"))


def nuage(mots, total, cle):
    """`mots` : liste de mots.compter ; `total` : nombre d'avis lus."""
    _composant(key=cle, data={"total": total, "mots": [m | {"theme": THEMES[m["theme"]].lower()} for m in mots]})
