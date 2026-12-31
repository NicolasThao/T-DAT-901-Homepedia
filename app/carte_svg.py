"""Carte des zones en SVG (composant Streamlit). Les contours viennent de donnees.territoires, en km (Lambert 93)."""

from pathlib import Path

import pandas as pd
import streamlit as st

COURONNE = {"75", "92", "93", "94"}  # illisibles à l'échelle de la France : agrandis dans un encart

CSS = """
.boite{position:relative;font-family:"Instrument Sans",system-ui,sans-serif}
.carte{position:relative}
.carte>svg{display:block;width:100%;max-height:var(--hauteur)}
.zone{stroke:#fff;stroke-width:.9;vector-effect:non-scaling-stroke;cursor:pointer}
.zone:hover{stroke:#12203F;stroke-width:1.6}
.bord,.choix{fill:none;stroke-linejoin:round;vector-effect:non-scaling-stroke;pointer-events:none}
.bord{stroke:#12203F;stroke-width:4.6}
.choix{stroke:#FFC629;stroke-width:2.2}
.repere{cursor:pointer}
.repere .fond{fill:#1B3F94}
.repere .filet{fill:none;stroke:#fff;stroke-width:1.1}
.repere text{fill:#fff;font:700 14px "Bricolage Grotesque",sans-serif}
.repere.actif .fond{fill:#FFC629}
.repere.actif .filet{stroke:#12203F}
.repere.actif text{fill:#12203F}
.encart{position:absolute;left:0;bottom:0;display:flex;align-items:flex-end;gap:10px;font-size:13px;color:#33405A}
.encart svg{width:clamp(96px,24%,168px);background:#fff;border:1px solid #C9D1DD;border-radius:4px}
.encart span{max-width:9ch;line-height:1.3}
.bulle{display:none;position:absolute;left:0;top:0;z-index:2;pointer-events:none;background:#12203F;color:#fff;
  font-size:14px;line-height:1.35;padding:6px 10px;border-radius:4px;max-width:260px}
"""

_composant = st.components.v2.component(
    "carte_svg", html='<div class="boite"><div class="carte"></div><div class="bulle"></div></div>', css=CSS,
    js=Path(__file__).with_suffix(".js").read_text(encoding="utf-8"))


def cadre(zones, marge=.03):
    """viewBox [x, y, largeur, hauteur] qui contient toutes les zones."""
    x0, y0 = min(z["boite"][0] for z in zones), min(z["boite"][1] for z in zones)
    x1 = max(z["boite"][0] + z["boite"][2] for z in zones)
    y1 = max(z["boite"][1] + z["boite"][3] for z in zones)
    m = marge * max(x1 - x0, y1 - y0)
    return [round(v, 2) for v in (x0 - m, y0 - m, x1 - x0 + 2 * m, y1 - y0 + 2 * m)]


def carte(zones, couleurs, bulles, titre, cle, au_clic, choisie=None, rangs=None):
    """Affiche la carte. `couleurs` et `bulles` : {code: valeur}, couleur None = hachures (pas de donnée).
    `rangs` : {code: numéro} des zones à repérer. `au_clic(code)` est appelé avant le passage suivant du script."""
    def clic():
        code = st.session_state[cle].clic
        if code:
            au_clic(code)

    reperes = [{"c": z["code"], "n": int(rangs[z["code"]]), "x": z["centre"][0], "y": z["centre"][1],
                "t": bulles[z["code"]]} for z in zones if z["code"] in rangs] if rangs else []
    reperes.sort(key=lambda r: (r["c"] == choisie, -r["n"]))  # les premiers rangs et la zone choisie au-dessus
    couronne = [z for z in zones if z["code"] in COURONNE]
    _composant(key=cle, on_clic_change=clic, data={
        "vue": cadre(zones), "encart": cadre(couronne) if couronne else None, "titre": titre, "choisie": choisie,
        "reperes": reperes,
        "zones": [{"c": z["code"], "d": z["contour"], "t": bulles[z["code"]],
                   "f": None if pd.isna(couleurs[z["code"]]) else couleurs[z["code"]]} for z in zones]})
