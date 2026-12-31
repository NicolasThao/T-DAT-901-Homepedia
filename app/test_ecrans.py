"""Tests des six écrans : python -m pytest app  (bases démarrées, indicateurs de prix chargés)."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import donnees
import indicateurs
import scores
from indicateurs import CLES, COMPLEMENTAIRES, texte

APP = Path(__file__).resolve().parent
REELS = [c for c in CLES if c not in COMPLEMENTAIRES]


# --- Valeurs : réelles ou d'exemple, jamais un mélange ---------------------------------------------

@pytest.mark.parametrize("niveau, parent, nb_zones", [("region", None, 13), ("departement", None, 96), ("commune", "34", None),
                                                      ("commune", "75", 20)])
def test_valeurs_reelles_identiques_a_la_base(niveau, parent, nb_zones):
    """Chaque indicateur tiré des ventes et des avis, recalculé en SQL sans passer par indicateurs.py."""
    tab = indicateurs.tableau(niveau, parent)
    if nb_zones:
        assert len(tab.valeurs) == nb_zones
    with donnees.postgres() as conn:
        base = {c: v for c, *v in conn.execute("""
            SELECT p.code_geo, p.nb_ventes, p.prix_m2_median, p.valeur_mediane, p.surface_mediane,
                   100 * (p.prix_m2_q3 - p.prix_m2_q1) / p.prix_m2_median,
                   100.0 * m.nb_ventes / (coalesce(m.nb_ventes, 0) + coalesce(a.nb_ventes, 0)),
                   CASE WHEN v.nb_ventes >= 30 THEN 100 * (p.prix_m2_median / v.prix_m2_median - 1) END
            FROM indicateurs_prix p
            LEFT JOIN indicateurs_prix m ON (m.niveau_geo, m.code_geo, m.periode, m.type_local) = (p.niveau_geo, p.code_geo, p.periode, 'Maison')
            LEFT JOIN indicateurs_prix a ON (a.niveau_geo, a.code_geo, a.periode, a.type_local) = (p.niveau_geo, p.code_geo, p.periode, 'Appartement')
            LEFT JOIN indicateurs_prix v ON (v.niveau_geo, v.code_geo, v.periode, v.type_local) = (p.niveau_geo, p.code_geo, p.periode - 1, 'Tous')
            WHERE p.niveau_geo = %s AND p.type_local = 'Tous' AND p.periode = %s""", (niveau, tab.annee))}
        avis = dict(conn.execute("SELECT code_geo, 100 * part_positif FROM indicateurs_avis WHERE niveau_geo = %s "
                                 "AND nb_avis_analyses >= 30", (niveau,)).fetchall()) if niveau != "commune" else {}
    vide = [None] * 7
    for code, z in tab.valeurs.iterrows():
        nb, prix, bien, surface, dispersion, maisons, evolution = base.get(code, vide)
        attendu = {"vol": nb, "dens": 1000 * nb / z["pop"] if nb and z["pop"] else None, "avis": avis.get(code)}
        assez = nb is not None and nb >= 30
        attendu |= {k: v if assez else None for k, v in {
            "prix": prix, "bien": bien, "surf": surface, "disp": dispersion, "mais": maisons or 0, "evo": evolution}.items()}
        for cle, v in attendu.items():
            assert z[cle] == pytest.approx(np.nan if v is None else float(v), nan_ok=True), (code, cle)


@pytest.mark.parametrize("niveau, parent", [("region", None), ("departement", None), ("commune", "34"), ("commune", "67")])
def test_logement_identique_aux_parts_du_pipeline(niveau, parent):
    """Passoires et argiles, recalculées par l'app, contre les parts écrites par le pipeline (vides sous 20 logements)."""
    base = {c: v for c, *v in donnees._si_existe(
        "SELECT code_geo, CASE WHEN nb_dpe >= 20 THEN 100 * part_passoires END, "
        "CASE WHEN nb_maisons >= 20 THEN 100 * part_maisons_argiles END FROM indicateurs_logement WHERE niveau_geo = %s", (niveau,))}
    if not base:
        pytest.skip("indicateurs_logement pas encore chargée")
    for code, z in indicateurs.tableau(niveau, parent).valeurs.iterrows():
        for cle, v in zip(("pass", "arg"), base.get(code, (None, None))):
            assert z[cle] == pytest.approx(np.nan if v is None else v, nan_ok=True), (code, cle)


def test_population_totale():
    """Pas de double compte des arrondissements de Paris, Lyon et Marseille."""
    regions, deps = (indicateurs.tableau(n).valeurs["pop"].sum() for n in ("region", "departement"))
    assert regions == deps and 64e6 < deps < 68e6


def test_exemples_stables_et_complets():
    a, b = indicateurs.tableau("departement"), indicateurs.tableau("departement")
    pd.testing.assert_frame_equal(a.valeurs, b.valeurs)
    assert a.exemples <= set(COMPLEMENTAIRES)
    assert a.valeurs[list(a.exemples)].notna().all().all()
    assert not a.exemples & set(REELS)


@pytest.mark.parametrize("niveau, parent", [("region", None), ("departement", None), ("commune", "34")])
def test_un_indicateur_charge_remplace_l_exemple(monkeypatch, niveau, parent):
    """Table remplie : l'indicateur devient réel, et une zone sans valeur reste vide (jamais complétée)."""
    zones = [z["code"] for z in donnees.territoires(niveau, parent)]
    charge = {n: {zones[0] if n == niveau else "34": 21_000.0} for n in ("region", "departement", "commune")}
    monkeypatch.setattr(donnees, "complements", lambda n, *_: {"nv": charge[n]})
    tab = indicateurs.tableau(niveau, parent)
    assert not {"nv", "eff"} & tab.exemples and {"local", "pauv", "chom"} <= tab.exemples
    assert tab.valeurs["nv"].notna().sum() == 1 and tab.valeurs.at[zones[0], "nv"] == 21_000
    z = tab.valeurs.loc[zones[0]]
    assert z["eff"] == pytest.approx(z["bien"] / 21_000, nan_ok=True) and tab.valeurs["eff"].notna().sum() <= 1
    assert "exemple" not in tab.libelle("nv") and "exemple" in tab.libelle("pauv")


def test_tout_en_exemple_puis_tout_reel(monkeypatch):
    monkeypatch.setattr(donnees, "complements", lambda *_: {})
    assert indicateurs.tableau("departement").exemples == set(COMPLEMENTAIRES)
    toutes = {c: {"34": 1.0} for c in COMPLEMENTAIRES if c != "eff"}
    monkeypatch.setattr(donnees, "complements", lambda *_: toutes)
    assert indicateurs.tableau("departement").exemples == frozenset()


def test_table_absente_sans_erreur():
    assert donnees._si_existe("SELECT * FROM table_jamais_creee") == []
    assert donnees._si_existe("SELECT colonne_jamais_creee FROM region") == []


@pytest.mark.parametrize("cle, v, attendu", [
    ("evo", -2.04, "−2,0\u00a0%"), ("evo", 1.17, "+1,2\u00a0%"), ("evo", 0.01, "0,0\u00a0%"),
    ("pop", 1234567, "1\u202f234\u202f567\u00a0hab."), ("prix", np.nan, "Pas de données"), ("avis", None, "Pas assez d’avis")])
def test_format(cle, v, attendu):
    assert texte(cle, v) == attendu


# --- Classement et fragilités ----------------------------------------------------------------------

def zones(n=12, **colonnes):
    base = {"nom": [f"z{i}" for i in range(n)], "region": ["A", "B", "C"] * (n // 3), "prix": 2000.0,
            **{c: np.arange(n, dtype=float) for c, *_ in scores.CRITERES}}
    df = pd.DataFrame(base | colonnes)
    df.index = df["nom"]
    return df


def test_classement_suit_les_poids():
    df = zones()
    assert scores.classement(df, (3, 0, 0, 0, 0, 0), 100, 3, False)["rang"].idxmin() == "z11"  # marché le plus actif
    assert scores.classement(df, (0, 3, 0, 0, 0, 0), 100, 3, False)["rang"].idxmin() == "z0"   # locaux les moins chers
    res = scores.classement(df, (3, 0, 0, 0, 0, 0), 100, 3, False)
    assert res["score"].max() == 100 and res["score"].min() == 0 and sorted(res["rang"].dropna()) == [1, 2, 3]


def test_zone_sans_ventes_ou_hors_budget_jamais_classee():
    df = zones()
    df.loc["z11", "prix"] = np.nan
    res = scores.classement(df, (3, 0, 0, 0, 0, 0), budget=9, nombre=12, repartir=False)
    assert pd.isna(res.at["z11", "rang"]) and pd.isna(res.at["z11", "score"])
    assert pd.isna(res.at["z10", "rang"]) and res.at["z10", "exclue"] == scores.HORS_BUDGET
    assert res["rang"].notna().sum() == 10


def test_prix_des_locaux_inconnu_jamais_classe():
    """On ne peut pas dire qu'une zone respecte le budget sans connaître le prix de ses locaux."""
    df = zones()
    df.loc["z11", "local"] = np.nan
    res = scores.classement(df, (3, 0, 0, 0, 0, 0), 100, 12, False)
    assert pd.isna(res.at["z11", "rang"]) and res.at["z11", "exclue"] == "prix des locaux inconnu"


def test_zone_sans_note_exclue():
    """Seul critère pondéré sans donnée : une raison à afficher, jamais « nan sur 100 »."""
    df = zones()
    df.loc["z3", "avis"] = np.nan
    res = scores.classement(df, (0, 0, 0, 0, 3, 0), 100, 12, False)
    assert res.at["z3", "exclue"] and pd.isna(res.at["z3", "rang"])
    assert (res["score"].isna() == (res["exclue"] != "")).all()


def test_deux_ouvertures_au_plus_par_region():
    res = scores.classement(zones(), (3, 0, 0, 0, 0, 0), 100, 12, True)
    assert res[res["rang"].notna()].groupby("region").size().to_dict() == {"A": 2, "B": 2, "C": 2}


def test_critere_sans_donnee_non_compte_et_signale():
    df = zones()
    df.loc["z11", "avis"] = np.nan
    res = scores.classement(df, (3, 0, 0, 0, 3, 0), 100, 12, False)
    assert res.at["z11", "score"] == 100 and "Pas assez d’avis" in res.at["z11", "faible"]
    assert "Pas assez d’avis" not in scores.classement(df, (3, 0, 0, 0, 0, 0), 100, 12, False).at["z11", "faible"]


def test_aucun_critere_aucun_classement():
    assert scores.classement(zones(), (0,) * 6, 100, 10, False)["rang"].isna().all()


def test_fragilites():
    df = zones(10 + 2, pop=1.0, **{c: np.arange(12, dtype=float) for c in ("pauv", "eff", "chom", "pass")})
    df.loc["z11", "pass"] = np.nan
    res, seuils = scores.fragilites(df, ["pauv", "pass"])
    assert res["nb_fragilites"].max() == 2 and res.at["z11", "nb_fragilites"] == 1  # sans donnée : pas fragile
    assert res.at["z0", "nb_fragilites"] == 0 and seuils["pauv"] == pytest.approx(7.7)
    assert scores.fragilites(df, [])[0]["nb_fragilites"].sum() == 0


def test_classes_de_couleur():
    bornes, rangs = scores.classes(pd.Series([*range(12), np.nan], dtype=float))
    assert len(bornes) == 5 and rangs.dropna().value_counts().eq(2).all() and pd.isna(rangs.iloc[-1])
    assert scores.classes(pd.Series([np.nan]))[0] == []
    assert scores.classes(pd.Series([3.0, 3.0]))[1].nunique() == 1


# --- Écrans ----------------------------------------------------------------------------------------

@pytest.fixture
def sans_menu(monkeypatch):
    """Une page testée seule n'a pas de menu, donc pas de lien vers les autres."""
    monkeypatch.setattr(st, "page_link", lambda *_, **__: None)


def ecran(nom, **etat):
    app = AppTest.from_file(str(APP / f"page_{nom}.py"), default_timeout=60)
    for cle, v in etat.items():
        app.session_state[cle] = v
    app.run()
    assert not app.exception, app.exception
    return app, " ".join(h.proto.body for h in app.get("html"))


@pytest.mark.parametrize("code", ["34", "67", "2A", "75"])  # complet, sans ventes, peu d'avis, extrême
def test_fiche(code):
    _, html = ecran("fiche", departement_courant=code)
    tab = indicateurs.tableau("departement")
    z = tab.valeurs.loc[code]
    assert f"<h1>{z['nom']}</h1>" in html and "nan" not in html.replace("finan", "")
    chiffres = html[html.index('class="colonnes"'):]
    assert all(f"<strong>{texte(c, z[c])}</strong>" in chiffres for c in CLES)
    assert chiffres.count('class="exemple"') == len(tab.exemples)  # chaque valeur inventée est signalée


def test_comparer(sans_menu):
    _, html = ecran("comparer", selection=["34", "67", "75"], distinguer=False)
    tab = indicateurs.tableau("departement")
    assert html.count("<tr>") == 21 and html[html.index("<tbody>"):].count('class="exemple"') == len(tab.exemples)
    app, _ = ecran("comparer", selection=["34"])
    assert not app.get("download_button")


def test_comparer_garde_les_lignes_a_valeur_manquante(sans_menu):
    """Hérault et Bas-Rhin (sans ventes) : le prix les distingue, même filtre activé."""
    _, html = ecran("comparer", selection=["34", "67"])
    corps = html[html.index("<tbody>"):]
    assert "Prix au m²" in corps and "Dispersion des prix" in corps


@pytest.mark.parametrize("cle, code, dvf", [("prix", "67", True), ("pass", "34", False), ("prix", "34", False)])
def test_carte_raison_de_l_absence(sans_menu, monkeypatch, cle, code, dvf):
    vrai = indicateurs.tableau

    def vide(niveau, parent=None):
        tab = vrai(niveau, parent)
        if niveau == "commune":
            tab.valeurs[cle] = np.nan
        return tab

    st.cache_data.clear()
    monkeypatch.setattr(indicateurs, "tableau", vide)
    import interface
    monkeypatch.setattr(interface, "tableau", vide)
    app, _ = ecran("carte", niveau_carte="Communes", departement_courant=code, indicateur_carte=cle)
    assert ("Alsace" in app.info[0].value) == dvf


# --- Explications des indicateurs --------------------------------------------------------------------

def explique(cle, texte_affiche):
    i = indicateurs.PAR_CLE[cle]
    return i.definition in texte_affiche and i.lecture in texte_affiche


def test_fiche_une_bulle_par_indicateur():
    _, html = ecran("fiche", departement_courant="34")
    chiffres = html[html.index('class="colonnes"'):]
    assert chiffres.count('role="tooltip"') == len(CLES) and all(explique(c, chiffres) for c in CLES)


def test_comparer_et_carte_expliquent_chaque_indicateur(sans_menu):
    _, html = ecran("comparer", selection=["34", "75"], distinguer=False)
    assert all(explique(c, html) for c in CLES)
    assert explique("eff", ecran("carte", indicateur_carte="eff")[1])


def test_ouvrir_explique_criteres_et_score():
    app, html = ecran("ouvrir")
    assert all(explique(c, app.select_slider(key=f"poids_{c}").help) for c, *_ in scores.CRITERES)
    assert "Score sur 100" in html


def test_donnees_explique_les_deux_indicateurs(sans_menu):
    _, html = ecran("donnees", croiser_x="local", croiser_y="nv", filtre_region=None, filtre_prix=10_000, filtre_pop=0, profil=None)
    assert explique("local", html) and explique("nv", html)


def test_agir_explique_et_donne_le_seuil():
    app, html = ecran("agir", departement_courant="34")
    df = indicateurs.tableau("commune", "34").valeurs
    for c, *_ in scores.FRAGILITES:
        aide = app.checkbox(key=f"fragilite_{c}").help
        seuil = texte(c, df[c].quantile(scores.SEUIL_FRAGILE))
        assert explique(c, aide) and f"à partir de {seuil}" in aide and explique(c, html)


def test_agir_decocher_un_indicateur():
    app, _ = ecran("agir", departement_courant="34")
    for c, *_ in scores.FRAGILITES:
        app.checkbox(key=f"fragilite_{c}").uncheck()
    app.run()
    assert not app.exception and "Cochez au moins un indicateur" in " ".join(h.proto.body for h in app.get("html"))


@pytest.mark.parametrize("nom", ["ouvrir", "carte", "fiche", "comparer", "agir", "donnees"])
def test_carte_et_ecrans_sans_aucun_prix(sans_menu, monkeypatch, nom):
    """Prix pas encore calculés : les écrans s'affichent quand même."""
    st.cache_data.clear()
    monkeypatch.setattr(donnees, "periodes", lambda: [])
    monkeypatch.setattr(donnees, "ventes", lambda *_: {})
    try:
        ecran(nom, selection=["34", "75"])
    finally:
        st.cache_data.clear()


@pytest.mark.parametrize("cle", CLES)
def test_carte_chaque_indicateur(sans_menu, cle):
    _, html = ecran("carte", indicateur_carte=cle)
    assert ('class="exemple"' in html) == (cle in indicateurs.tableau("departement").exemples)


@pytest.mark.parametrize("niveau, code", [("Régions", "34"), ("Communes", "34"), ("Communes", "67"), ("Communes", "75")])
def test_carte_autres_echelles(sans_menu, niveau, code):
    ecran("carte", niveau_carte=niveau, departement_courant=code)


@pytest.mark.parametrize("code", ["34", "67", "75"])
def test_agir(code):
    _, html = ecran("agir", departement_courant=code)
    exemples = indicateurs.tableau("commune", code).exemples & {c for c, *_ in scores.FRAGILITES}
    assert ("démonstration" in html) == bool(exemples)


def test_agir_dit_quand_un_indicateur_est_incomplet(monkeypatch):
    """Pauvreté non publiée dans la plupart des petites communes : « aucune fragilité » ne doit pas passer pour un constat."""
    zones_34 = [z["code"] for z in donnees.territoires("commune", "34")]
    connues = {"pauv": 100, "chom": len(zones_34)}
    monkeypatch.setattr(donnees, "complements", lambda n, *_: {
        c: dict.fromkeys(zones_34[:k], 10.0) if n == "commune" else {"34": 10.0} for c, k in connues.items()})
    st.cache_data.clear()
    _, html = ecran("agir", departement_courant="34")
    st.cache_data.clear()
    assert f"pauvreté (100 communes sur {len(zones_34)})" in html and "chômage (" not in html


@pytest.mark.parametrize("x, y", [("local", "nv"), ("prix", "prix"), ("avis", "pop")])
def test_donnees(sans_menu, x, y):
    app, _ = ecran("donnees", croiser_x=x, croiser_y=y, filtre_region=None, filtre_prix=10_000, filtre_pop=0, profil=None)
    assert len(app.dataframe[0].value) == 96


def test_donnees_filtres(sans_menu):
    app, _ = ecran("donnees", croiser_x="local", croiser_y="nv", filtre_region="76", filtre_prix=2000, filtre_pop=200, profil=None)
    deps = indicateurs.tableau("departement").valeurs
    attendu = deps[(deps["region"] == "76") & (deps["prix"] <= 2000) & (deps["pop"] >= 200_000)]
    assert sorted(app.dataframe[0].value["nom"]) == sorted(attendu["nom"])


def test_accueil_et_menu():
    """main.py : l'écran « Où ouvrir » avec son menu, puis un autre choix d'activité."""
    app = AppTest.from_file(str(APP / "main.py"), default_timeout=60).run()
    assert not app.exception, app.exception
    fiches = [b.label for b in app.button if (b.key or "").startswith("fiche_")]
    assert len(fiches) == 10
    app.selectbox(key="activite").select("crèches").run()
    assert not app.exception and app.session_state["poids_nv"] == scores.ACTIVITES["crèches"][2]
    app.number_input(key="ouvertures").set_value(3).run()
    assert len([b for b in app.button if (b.key or "").startswith("fiche_")]) == 3


def test_garder_les_premieres_conserve_la_selection():
    app = AppTest.from_file(str(APP / "page_ouvrir.py"), default_timeout=60)
    app.session_state["selection"] = ["67"]
    app.run()
    next(b for b in app.button if b.label == "Garder les 3 premières").click().run()
    s = app.session_state["selection"]
    assert not app.exception and s[0] == "67" and len(s) == 4


def test_selection_limitee_a_cinq(monkeypatch):
    import interface
    monkeypatch.setattr(st, "session_state", type("Etat", (dict,), {"__getattr__": dict.__getitem__, "__setattr__": dict.__setitem__})())
    for code in ("01", "02", "03", "04", "05", "06", "03"):
        interface.garder(code)
    assert interface.selection() == ["02", "04", "05", "06"]  # 01 est sorti, 03 ajouté puis retiré
