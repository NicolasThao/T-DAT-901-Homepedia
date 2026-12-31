"""Construction de la carte choroplèthe (Folium), sans dépendance à Streamlit : testable seule."""

import folium
import numpy as np
from branca.colormap import StepColormap

SEUIL_VENTES = 30  # en dessous : zone grisée, jamais colorée ni interpolée (validé 2026-11-13)

# Rampe séquentielle bleue, clair -> foncé (skill dataviz, palette de référence)
RAMPE = ["#b7d3f6", "#86b6ef", "#5598e7", "#2a78d6", "#1c5cab", "#104281"]
GRIS_INSUFFISANT = "#e1e0d9"
CONTOUR_INSUFFISANT = "#8a8984"  # mode évolution : zone sans remplissage, contour pointillé
CONTOUR_DISCRET = "#c3c2b9"  # carte des avis, sans fond de carte : zone blanche, filet gris
BORDURE = "#fcfcfb"
FRANCE_METROPOLE = [[41.3, -5.2], [51.1, 9.6]]


def echelle_couleurs(prix):
    """Classes par quantiles des zones significatives : chaque couleur couvre autant de zones."""
    if not prix:
        return None
    if len(set(prix)) < len(RAMPE):
        bornes = sorted(set(prix)) + [max(prix) + 1]
        couleurs = RAMPE[-(len(bornes) - 1):]
    else:
        bornes = list(np.quantile(prix, np.linspace(0, 1, len(RAMPE) + 1)))
        bornes[-1] += 1  # la valeur max doit tomber dans la dernière classe
        couleurs = RAMPE
    return StepColormap(couleurs, index=bornes, vmin=bornes[0], vmax=bornes[-1])


def classes(echelle):
    """[(couleur, borne basse, borne haute)] pour la légende (affichée hors de la carte)."""
    if echelle is None:
        return []
    b = echelle.index  # la dernière borne a été augmentée de 1 dans echelle_couleurs
    return [(echelle.rgb_hex_str(b[i])[:7], b[i], b[i + 1] - (1 if i == len(b) - 2 else 0))
            for i in range(len(b) - 1)]


def couleur(zone, echelle):
    if zone["nb_ventes"] < SEUIL_VENTES or echelle is None:
        return GRIS_INSUFFISANT
    return echelle(zone["prix_m2_median"])[:7]  # branca renvoie #rrggbbaa


def libelle_prix(zone):
    if zone["nb_ventes"] == 0:
        return "aucune vente retenue"
    if zone["nb_ventes"] < SEUIL_VENTES:
        return f"données insuffisantes (< {SEUIL_VENTES} ventes)"
    return f"{zone['prix_m2_median']:,.0f} €/m²".replace(",", " ")


def euros(x):
    return f"{x:,.0f}".replace(",", " ")


def _style(feature):
    c = feature["properties"]["couleur"]
    if c is None and feature["properties"].get("sans_fond"):  # carte des avis : filet discret, tout est cliquable
        return {"fillColor": "#ffffff", "fillOpacity": 1, "color": CONTOUR_DISCRET, "weight": 0.8}
    if c is None:  # données insuffisantes en mode évolution : pas de remplissage, contour pointillé
        return {"fillOpacity": 0, "color": CONTOUR_INSUFFISANT, "weight": 1, "dashArray": "4 3"}
    return {"fillColor": c, "fillOpacity": 0.85, "color": BORDURE, "weight": 0.8}


def _carte(collection, champs, alias, cadrage, fond="Esri.WorldGrayCanvas", style_infobulle=None, **options):
    # Fond gris neutre sans clé API (les fonds CartoDB en exigent une désormais) ; fond=None : zones seules
    # keyboard=False : la carte ne prend pas le focus au clic. Sinon, quand elle est à moitié
    # visible, le navigateur fait défiler la page au clic et Leaflet le prend pour un glissement.
    carte = folium.Map(tiles=fond, control_scale=fond is not None, zoom_snap=0.25,
                       keyboard=False, **options)
    couche = folium.GeoJson(
        collection, style_function=_style,
        highlight_function=lambda f: {"weight": 2.5, "color": "#0b0b0b"},
        tooltip=folium.GeoJsonTooltip(fields=champs, aliases=alias, style=style_infobulle),
    ).add_to(carte)
    carte.fit_bounds(cadrage or couche.get_bounds())
    return carte


def construire_carte(zones, cadrage=None):
    """Carte des zones. `cadrage` : bornes [[lat, lon], [lat, lon]] ; par défaut, les zones affichées."""
    significatives = [z["prix_m2_median"] for z in zones if z["nb_ventes"] >= SEUIL_VENTES]
    echelle = echelle_couleurs(significatives)

    collection = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": z["geometrie"],
         "properties": {"code": z["code"], "nom": z["nom"], "prix": libelle_prix(z),
                        "ventes": f"{z['nb_ventes']:,}".replace(",", " "),
                        "couleur": couleur(z, echelle)}}
        for z in zones
    ]}
    carte = _carte(collection, ["nom", "prix", "ventes"], ["", "Prix médian", "Ventes retenues"], cadrage)
    return carte, collection, classes(echelle)


# --- Mode évolution : variation du prix médian entre deux années ------------------------------

# Divergente bleu (baisse) <-> rouge (hausse), milieu gris neutre (skill dataviz, palette de
# référence). Chaque bras validé avec validate_palette.js --ordinal (2026-11-14). Le gris du milieu
# est plus foncé que celui de la référence (#f0efec) : sur le fond de carte gris, il disparaissait.
DIVERGENTE = ["#104281", "#2a78d6", "#86b6ef", "#d2d0c8", "#ef9a95", "#e34948", "#a3201f"]
BORNES_EVOLUTION = [-10, -5, -2, 2, 5, 10]  # en %, classes fixes et symétriques autour de 0


def variation(zone):
    """Variation en % entre les deux années, ou None si l'une des deux a moins de SEUIL_VENTES ventes."""
    if min(zone["ventes_debut"], zone["ventes_fin"]) < SEUIL_VENTES:
        return None
    return (zone["prix_fin"] / zone["prix_debut"] - 1) * 100


def couleur_evolution(v):
    """Classes symétriques : < −10, [−10, −5), [−5, −2), [−2, +2], (+2, +5], (+5, +10], > +10 (en %)."""
    if v is None:
        return None
    if -2 <= v <= 2:
        return DIVERGENTE[3]
    if v < 0:  # -12 -> 0, -10 -> 1, -5 -> 2 : une borne appartient à la classe la moins extrême
        return DIVERGENTE[sum(v >= b for b in BORNES_EVOLUTION[:3])]
    return DIVERGENTE[3 + sum(v > b for b in BORNES_EVOLUTION[3:])]  # 5 -> 4, 10 -> 5, 12 -> 6


def classes_evolution():
    """[(couleur, libellé)] dans l'ordre de la légende."""
    b = BORNES_EVOLUTION
    libelles = ([f"baisse > {-b[0]} %"]
                + [f"{b[i]:+d} à {b[i + 1]:+d} %".replace("-", "−") for i in range(len(b) - 1)]
                + [f"hausse > {b[-1]} %"])
    return list(zip(DIVERGENTE, libelles))


def libelle_serie(zone):
    """Prix de chaque année disponible, pour l'infobulle : « 2022 : 3 100 € · 2023 : … »."""
    morceaux = [f"{p} : {euros(prix)} €" if n >= SEUIL_VENTES else f"{p} : —" for p, prix, n in zone["serie"]]
    return " · ".join(morceaux) or "aucune vente retenue"


def construire_carte_evolution(zones, cadrage=None):
    features = []
    for z in zones:
        v = variation(z)
        features.append({"type": "Feature", "geometry": z["geometrie"], "properties": {
            "code": z["code"], "nom": z["nom"], "couleur": couleur_evolution(v),
            "variation": f"{v:+.1f} %".replace("-", "−").replace(".", ",") if v is not None
                         else f"données insuffisantes (< {SEUIL_VENTES} ventes une des deux années)",
            "serie": libelle_serie(z)}})
    collection = {"type": "FeatureCollection", "features": features}
    carte = _carte(collection, ["nom", "variation", "serie"], ["", "Variation", "Prix médian au m²"], cadrage)
    return carte, collection, classes_evolution()


# --- Avis : sentiment moyen des zones ----------------------------------------------------------

SEUIL_AVIS = 30  # même règle que pour les prix : en dessous, la zone n'est pas colorée (validé 2026-12-31)
BORNES_SENTIMENT = [2.5, 2.8, 3.2, 3.5]  # classes fixes : des quantiles inventeraient des contrastes
LIBELLES_SENTIMENT = ["Négatif", "Plutôt négatif", "Partagé", "Plutôt positif", "Positif"]
# Rouge = négatif, bleu = positif. Mêmes bras que DIVERGENTE ; gris plus clair, car il n'y a pas de fond de carte
# (écart avec le rouge clair vérifié avec validate_palette.js, 2026-12-31).
COULEURS_SENTIMENT = ["#e34948", "#ef9a95", "#e3e2dc", "#86b6ef", "#2a78d6"]

# Paris et sa petite couronne sont illisibles à l'échelle de la France : agrandis dans le golfe de Gascogne.
ENCART = ("75", "92", "93", "94")
ENCART_ORIGINE, ENCART_CENTRE, ENCART_ZOOM = (2.38, 48.85), (-3.6, 45.1), 6.5


def classe_sentiment(note):
    """Rang de la classe (0 à 4). La note est arrondie comme à l'écran : « 3,20 » est toujours « plutôt positif »."""
    return sum(round(note, 2) >= b for b in BORNES_SENTIMENT)


def sentiment_affichable(zone):
    return zone["avis"] >= SEUIL_AVIS and zone["sentiment"] is not None


def note_texte(note):
    return f"{note:.2f}".replace(".", ",")


def classes_sentiment():
    """[(couleur, libellé, intervalle)] dans l'ordre de la légende."""
    b = [f"{x:.1f}".replace(".", ",") for x in BORNES_SENTIMENT]
    intervalles = [f"moins de {b[0]}"] + [f"{lo} à {hi}" for lo, hi in zip(b, b[1:])] + [f"{b[-1]} et plus"]
    return list(zip(COULEURS_SENTIMENT, LIBELLES_SENTIMENT, intervalles))


def _agrandir(coordonnees):
    if isinstance(coordonnees[0], (int, float)):
        (x0, y0), (x1, y1) = ENCART_ORIGINE, ENCART_CENTRE
        # Mercator étire moins à 45° qu'à 49° : on compense pour garder les proportions
        etirement = np.cos(np.radians(y1)) / np.cos(np.radians(y0))
        return [x1 + (coordonnees[0] - x0) * ENCART_ZOOM, y1 + (coordonnees[1] - y0) * ENCART_ZOOM * etirement]
    return [_agrandir(c) for c in coordonnees]


def geometries_affichees(zone, encart):
    """La géométrie de la zone et, pour Paris et la petite couronne, sa copie agrandie."""
    geometries = [zone["geometrie"]]
    if encart and zone["code"] in ENCART:
        geometries.append({**zone["geometrie"], "coordinates": _agrandir(zone["geometrie"]["coordinates"])})
    return geometries


def construire_carte_sentiment(zones, encart=False):
    """Carte de France du sentiment. `encart` : agrandir la petite couronne (vue par département)."""
    features = []
    for z in zones:
        if sentiment_affichable(z):
            rang = classe_sentiment(z["sentiment"])
            couleur_zone = COULEURS_SENTIMENT[rang]
            texte = f"{note_texte(z['sentiment'])} sur 5 · {LIBELLES_SENTIMENT[rang].lower()}"
        else:
            couleur_zone, texte = None, f"pas assez d'avis (moins de {SEUIL_AVIS})"
        features += [{"type": "Feature", "geometry": g, "properties": {
            "code": z["code"], "nom": z["nom"], "sentiment": texte, "avis": euros(z["avis"]), "couleur": couleur_zone,
            "sans_fond": True}}
            for g in geometries_affichees(z, encart)]
    collection = {"type": "FeatureCollection", "features": features}
    # La molette fait défiler la page, pas la carte : la France entière est déjà visible, zoom par + et −
    carte = _carte(collection, ["nom", "sentiment", "avis"], ["", "Sentiment", "Avis analysés"], FRANCE_METROPOLE,
                   fond=None, style_infobulle="font:12px sans-serif;padding:4px 6px", scrollWheelZoom=False)
    # Fond blanc ; pas de cadre du navigateur autour de la zone cliquée (contour_selection la montre déjà)
    carte.get_root().header.add_child(folium.Element(
        "<style>.leaflet-container{background:#fff}path.leaflet-interactive:focus{outline:none}</style>"))
    if encart:
        folium.Marker([ENCART_CENTRE[1] - 1.2, ENCART_CENTRE[0]], icon=folium.DivIcon(
            icon_size=(100, 30), icon_anchor=(50, 0),
            html='<div style="text-align:center;font:12px sans-serif;color:#52514e">Paris et<br>petite couronne</div>'),
            interactive=False).add_to(carte)
    return carte, collection


def contour_selection(zone, encart=False):
    """Contour noir de la zone choisie, ajouté sans redessiner la carte (st_folium : feature_group_to_add)."""
    groupe = folium.FeatureGroup(name="selection")
    if zone:
        for g in geometries_affichees(zone, encart):
            polygones = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
            for polygone in polygones:
                folium.PolyLine([[y, x] for x, y in polygone[0]], color="#0b0b0b", weight=2.5,
                                interactive=False).add_to(groupe)
    return groupe
