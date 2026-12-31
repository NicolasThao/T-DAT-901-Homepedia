"""Tests des pages Prix et Avis : python -m pytest app  (bases démarrées, job Spark déjà lancé)."""

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import donnees
from carte import (COULEURS_SENTIMENT, DIVERGENTE, ENCART, GRIS_INSUFFISANT, RAMPE, SEUIL_AVIS, SEUIL_VENTES,
                   classe_sentiment, classes_sentiment, construire_carte, construire_carte_evolution,
                   construire_carte_sentiment, couleur_evolution, geometries_affichees, variation)
from fiche_avis import comparaison, fiche_html, themes_zone

PAGE_PRIX = str(Path(__file__).resolve().parent / "page_prix.py")
CARRE = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}


def zone(code, prix, ventes):
    return {"code": code, "nom": code, "geometrie": CARRE, "prix_m2_median": prix, "nb_ventes": ventes}


def test_zone_sous_le_seuil_grisee_et_jamais_coloree():
    zones = [zone(str(i), 1000 + 100 * i, 100) for i in range(10)]
    zones += [zone("rare", 99_999, SEUIL_VENTES - 1), zone("vide", None, 0)]
    _, collection, _ = construire_carte(zones)
    couleurs = {f["properties"]["code"]: f["properties"]["couleur"] for f in collection["features"]}
    assert couleurs["rare"] == GRIS_INSUFFISANT
    assert couleurs["vide"] == GRIS_INSUFFISANT
    significatives = [couleurs[str(i)] for i in range(10)]
    assert set(significatives) <= set(RAMPE)
    assert significatives[0] == RAMPE[0] and significatives[-1] == RAMPE[-1]  # min clair, max foncé


def test_couleur_croissante_avec_le_prix():
    zones = [zone(str(i), 1000 + 100 * i, 100) for i in range(30)]
    _, collection, _ = construire_carte(zones)
    rangs = [RAMPE.index(f["properties"]["couleur"]) for f in collection["features"]]
    assert rangs == sorted(rangs)


def test_peu_de_zones_distinctes():
    # Moins de valeurs distinctes que de classes : pas d'erreur, couleurs de la rampe
    _, collection, _ = construire_carte([zone("a", 3000, 50), zone("b", 3000, 50), zone("c", 5000, 40)])
    assert {f["properties"]["couleur"] for f in collection["features"]} <= set(RAMPE)


@pytest.mark.parametrize("region, departement, attendu_min", [
    (None, None, 17),    # France : régions (Mayotte sans contour de ventes mais affichée)
    ("11", None, 8),     # Île-de-France : ses 8 départements
    ("11", "75", 20),    # Paris : les 20 arrondissements
])
def test_page_carte_a_chaque_echelle(region, departement, attendu_min):
    app = AppTest.from_file(PAGE_PRIX, default_timeout=120)
    app.session_state["region"] = region
    app.session_state["departement"] = departement
    app.run()
    assert not app.exception, app.exception
    tableau = app.dataframe[0].value
    assert len(tableau) >= attendu_min
    assert tableau["Prix médian (€/m²)"].notna().any()



def test_indicateurs_du_marche_et_provenance():
    """Paris : quartiles, écart D9/D1, prix d'un bien, surface ; sous la carte, d'où viennent les chiffres."""
    app = AppTest.from_file(PAGE_PRIX, default_timeout=120)
    app.session_state["region"], app.session_state["departement"] = "11", "75"
    app.run()
    assert not app.exception, app.exception
    tableau = app.dataframe[0].value.dropna(subset=["Prix médian (€/m²)"])
    assert (tableau["Q1 (€/m²)"] <= tableau["Prix médian (€/m²)"]).all()
    assert (tableau["Prix médian (€/m²)"] <= tableau["Q3 (€/m²)"]).all()
    assert (tableau["Écart D9/D1"] > 1).all()
    assert tableau["Prix médian d'un bien (€)"].notna().all() and tableau["Surface médiane (m²)"].notna().all()
    assert any(c.value.startswith("Indicateurs calculés") for c in app.caption)

def test_legende_couvre_les_prix():
    zones = [zone(str(i), 1000 + 100 * i, 100) for i in range(30)]
    _, _, legende = construire_carte(zones)
    assert [c for c, _, _ in legende] == RAMPE
    assert legende[0][1] == 1000 and legende[-1][2] == 3900
    assert all(lo < hi for _, lo, hi in legende)


@pytest.mark.parametrize("niveau, parent, lat, lon, attendu", [
    ("region", None, 48.8584, 2.2945, "11"),          # Tour Eiffel -> Île-de-France
    ("departement", "11", 48.8584, 2.2945, "75"),     # -> Paris
    ("commune", "75", 48.8584, 2.2945, "75107"),      # -> Paris 7e (arrondissement, pas 75056)
    ("departement", "84", 48.8584, 2.2945, None),     # point hors de la région affichée
])
def test_clic_vers_zone(niveau, parent, lat, lon, attendu):
    import donnees
    assert donnees.zone_au_point(niveau, parent, lat, lon) == attendu


# --- Mode évolution ---------------------------------------------------------------------------

def zone_evo(code, debut, fin, ventes_debut=100, ventes_fin=100):
    return {"code": code, "nom": code, "geometrie": CARRE, "prix_debut": debut, "prix_fin": fin,
            "ventes_debut": ventes_debut, "ventes_fin": ventes_fin,
            "serie": [(2022, debut, ventes_debut), (2025, fin, ventes_fin)]}


def test_variation_en_pourcentage():
    assert variation(zone_evo("a", 4000, 4400)) == pytest.approx(10)
    assert variation(zone_evo("b", 4000, 3600)) == pytest.approx(-10)


@pytest.mark.parametrize("ventes_debut, ventes_fin", [(SEUIL_VENTES - 1, 100), (100, SEUIL_VENTES - 1), (0, 0)])
def test_variation_absente_si_une_annee_sous_le_seuil(ventes_debut, ventes_fin):
    z = zone_evo("a", 4000 if ventes_debut else None, 4400 if ventes_fin else None, ventes_debut, ventes_fin)
    assert variation(z) is None
    _, collection, _ = construire_carte_evolution([z])
    assert collection["features"][0]["properties"]["couleur"] is None  # pas de remplissage


def test_couleurs_divergentes():
    assert couleur_evolution(-25) == DIVERGENTE[0]       # forte baisse : bleu foncé
    assert couleur_evolution(0) == DIVERGENTE[3]         # stable : gris neutre au milieu
    assert couleur_evolution(25) == DIVERGENTE[-1]       # forte hausse : rouge foncé
    rangs = [DIVERGENTE.index(couleur_evolution(v)) for v in range(-30, 31)]
    assert rangs == sorted(rangs)


@pytest.mark.parametrize("v, classe", [(-10.01, 0), (-10, 1), (-5.01, 1), (-5, 2), (-2.01, 2), (-2, 3),
                                       (2, 3), (2.01, 4), (5, 4), (5.01, 5), (10, 5), (10.01, 6)])
def test_bornes_conformes_a_la_legende(v, classe):
    # « baisse > 10 % » ne contient pas -10 exact ; « +5 à +10 % » contient +10 (symétrique)
    assert couleur_evolution(v) == DIVERGENTE[classe]


def test_legende_evolution_symetrique():
    _, _, legende = construire_carte_evolution([zone_evo("a", 4000, 4400)])
    assert [c for c, _ in legende] == DIVERGENTE
    assert legende[0][1] == "baisse > 10 %" and legende[-1][1] == "hausse > 10 %"


@pytest.mark.parametrize("region, departement, attendu_min", [(None, None, 17), ("11", None, 8), ("11", "75", 20)])
def test_page_evolution_a_chaque_echelle(region, departement, attendu_min):
    app = AppTest.from_file(PAGE_PRIX, default_timeout=120)
    app.session_state["region"] = region
    app.session_state["departement"] = departement
    app.session_state["indicateur"] = "Évolution"
    app.run()
    assert not app.exception, app.exception
    tableau = app.dataframe[0].value
    assert len(tableau) >= attendu_min
    assert tableau["Variation (%)"].notna().any()


def test_zones_evolution_choisit_les_annees_sans_modifier_le_cache():
    import donnees
    serie = [{"code": "a", "nom": "a", "geometrie": CARRE, "serie": [(2022, 3000, 50), (2025, 3300, 40)]}]
    z = donnees.zones_evolution(serie, 2022, 2024)[0]
    assert (z["prix_debut"], z["ventes_debut"], z["prix_fin"], z["ventes_fin"]) == (3000, 50, None, 0)
    assert "prix_debut" not in serie[0]  # l'entrée mise en cache par Streamlit n'est pas modifiée


# --- Page Avis --------------------------------------------------------------------------------

PAGE_AVIS = str(Path(__file__).resolve().parent / "page_avis.py")


def zone_avis(code="a", note=3.0, avis=100, theme=(0.2, 3.0)):
    return {"code": code, "nom": code, "geometrie": CARRE, "region": "11", "avis": avis, "sentiment": note,
            "part_positif": 0.4, "part_negatif": 0.2, "date_min": None, "date_max": None,
            "themes": {t: theme for t in donnees.THEMES}}


@pytest.mark.parametrize("note, classe", [(1, 0), (2.49, 0), (2.5, 1), (2.79, 1), (2.8, 2), (3.19, 2), (3.2, 3),
                                          (3.49, 3), (3.5, 4), (5, 4), (3.1951, 3), (3.1949, 2)])
def test_classe_du_sentiment_conforme_a_la_note_affichee(note, classe):
    assert classe_sentiment(note) == classe


def test_legende_du_sentiment():
    assert [(c, i) for c, _, i in classes_sentiment()] == list(zip(
        COULEURS_SENTIMENT, ["moins de 2,5", "2,5 à 2,8", "2,8 à 3,2", "3,2 à 3,5", "3,5 et plus"]))


def test_zone_sous_le_seuil_d_avis_jamais_coloree():
    zones = [zone_avis("rare", 1.2, SEUIL_AVIS - 1), zone_avis("vide", None, 0), zone_avis("ok", 1.2, SEUIL_AVIS)]
    _, collection = construire_carte_sentiment(zones)
    assert [f["properties"]["couleur"] for f in collection["features"]] == [None, None, COULEURS_SENTIMENT[0]]
    assert "1,2" not in fiche_html(zones[0], zones[2]) and "trop peu" in fiche_html(zones[0], zones[2])


@pytest.mark.parametrize("niveau", ["region", "departement"])
def test_carte_du_sentiment_identique_a_la_base(niveau):
    """Couleur et note de chaque zone recalculées depuis indicateurs_avis, sans passer par donnees.py."""
    with donnees.postgres() as conn:
        base = {c: (n, s) for c, n, s in conn.execute(
            "SELECT code_geo, nb_avis_analyses, sentiment_moyen FROM indicateurs_avis WHERE niveau_geo = %s", (niveau,))}
    zones = donnees.zones_sentiment(niveau)
    assert len(zones) == {"region": 18, "departement": 101}[niveau]
    assert all((z["avis"], z["sentiment"]) == base.get(z["code"], (0, None)) for z in zones)
    _, collection = construire_carte_sentiment(zones, encart=niveau == "departement")
    for f in collection["features"]:
        n, s = base.get(f["properties"]["code"], (0, None))
        attendu = COULEURS_SENTIMENT[sum(round(s, 2) >= b for b in (2.5, 2.8, 3.2, 3.5))] if n >= 30 else None
        assert f["properties"]["couleur"] == attendu
    copies = len(collection["features"]) - len(zones)
    assert copies == (4 if niveau == "departement" else 0)  # Paris et petite couronne, agrandis


def test_encart_dans_la_mer():
    """L'encart ne recouvre aucun département."""
    zones = donnees.zones_sentiment("departement")
    for z in zones:
        if z["code"] in ENCART:
            copie = {**z["geometrie"], "coordinates": geometries_affichees(z, True)[1]["coordinates"]}
            with donnees.postgres() as conn:
                touche = conn.execute("SELECT count(*) FROM departement WHERE ST_Intersects(contour_carte, "
                                      "ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))", (json.dumps(copie),)).fetchone()[0]
            assert touche == 0, z["nom"]


def test_moyenne_france_ponderee():
    regions = [zone_avis("a", 4.0, 300, (0.5, 4.0)), zone_avis("b", 2.0, 100, (0.1, 2.0)), zone_avis("c", None, 2)]
    france = donnees.moyenne_france(regions)
    assert france["avis"] == 400 and france["sentiment"] == pytest.approx(3.5)
    part, note = france["themes"]["bruit"]
    assert part == pytest.approx(160 / 400) and note == pytest.approx((150 * 4 + 10 * 2) / 160)


def test_comparaison_prudente():
    france = zone_avis(None, 3.18, 30_000)
    assert comparaison(zone_avis(note=2.9, avis=30), france).startswith("Proche")     # l'écart peut venir du hasard
    assert comparaison(zone_avis(note=2.9, avis=3000), france).startswith("En dessous")
    assert comparaison(zone_avis(note=3.5, avis=3000), france).startswith("Au-dessus")


def test_theme_peu_cite_non_note():
    z = zone_avis(avis=100, theme=(0.04, 1.5))  # 4 avis
    assert {note for _, _, _, note in themes_zone(z)} == {None}
    assert "1,50" not in fiche_html(z, zone_avis(None))


def test_fiche_echappe_le_nom():
    assert "<b>" not in fiche_html({**zone_avis(), "nom": "<b>x</b>"}, zone_avis(None))


def page_avis(**etat):
    app = AppTest.from_file(PAGE_AVIS, default_timeout=120)
    for cle, valeur in etat.items():
        app.session_state[cle] = valeur
    app.run()
    assert not app.exception, app.exception
    return app


def fiche(app):
    return next(h.proto.body for h in app.get("html") if '<div class="fiche">' in h.proto.body)


def test_page_avis_sans_choix_montre_la_france():
    app = page_avis()
    assert "<h2>France</h2>" in fiche(app)
    assert len(app.dataframe[0].value) == 101


@pytest.mark.parametrize("niveau, code", [("Départements", "33"), ("Régions", "75")])
def test_page_avis_fiche_de_la_zone(niveau, code):
    cle = {"Départements": "departement", "Régions": "region"}[niveau]
    app = page_avis(**{"niveau_avis": niveau, f"zone_{cle}": code})
    z = next(z for z in donnees.zones_sentiment(cle) if z["code"] == code)
    html = fiche(app)
    assert f"<h2>{z['nom']}</h2>" in html and f"{z['sentiment']:.2f}".replace(".", ",") in html
    assert all(f"<td>{libelle}</td>" in html for libelle in donnees.THEMES.values())


def test_page_avis_zone_sans_assez_d_avis_propose_sa_region():
    app = page_avis(zone_departement="37")  # Indre-et-Loire
    assert "trop peu" in fiche(app)
    app.button[0].click().run()
    assert not app.exception and "<h2>Centre-Val de Loire</h2>" in fiche(app)


def test_page_avis_avec_tres_peu_d_avis(monkeypatch):
    """Lot d'essai : quelques avis rattachés à une région seule, aucun score ni date."""
    vide = {"part_positif": None, "part_negatif": None, "themes": {t: (None, None) for t in donnees.THEMES}}
    monkeypatch.setattr(donnees, "zones_sentiment", lambda niveau: [
        {**zone_avis("11", None, 3 if niveau == "region" else 0), **vide}])
    app = page_avis()
    assert "trop peu" in fiche(app) and len(app.dataframe[0].value) == 1


@pytest.mark.parametrize("zones", [[], [zone_avis("11", None, 0)]])  # table absente, table vide
def test_page_avis_sans_donnees(monkeypatch, zones):
    monkeypatch.setattr(donnees, "zones_sentiment", lambda niveau: zones)
    app = page_avis()
    assert "ne sont pas encore chargés" in app.info[0].value and not app.dataframe
