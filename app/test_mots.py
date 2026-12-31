"""Tests du nuage de mots de la fiche : python -m pytest app/test_mots.py  (bases démarrées, avis chargés)."""

from pathlib import Path

import pytest
import streamlit as st
from pymongo.errors import ServerSelectionTimeoutError
from streamlit.testing.v1 import AppTest

import donnees
from mots import EXPRESSIONS, LEXIQUE, THEME_DU_MOT, compter, mots_cites

FICHE = str(Path(__file__).resolve().parent / "page_fiche.py")


@pytest.mark.parametrize("texte, attendu", [
    ("Le TRAMWAY et les trams, encore le tram", {"tramway"}),
    ("Beaucoup d’insécurité le soir", {"insécurité"}),               # pas « sécurité »
    ("Je suis en train de chercher", set()),                          # rien à voir avec le rail
    ("Les prix sont en train d’augmenter", set()),
    ("En vivant ici, avec des gens vivant à Lyon", set()),
    ("Un quartier vivant et des rues vivantes", {"vivant"}),
    ("20 minutes en train", {"train"}),
    ("Un studio pas trop cher", {"studio"}),                          # l'inverse de « trop cher »
    ("Le marché immobilier et le marché du travail", {"immobilier", "travail"}),
    ("Ça a marché, c’est bon marché", set()),
    ("Le marché du samedi, centre-ville et cœur vivant", {"marché", "centre-ville", "vivant"}),
    ("C’est trop chère et les écoles ferment", {"trop cher", "école"}),
    ("Un cadre de vie agréable, des pistes cyclables", {"qualité de vie", "pistes cyclables"}),
    ("On marche vers la mère", set()),                                # ni « marché » ni « mer »
    ("", set())])
def test_mots_cites(texte, attendu):
    assert mots_cites(texte) == attendu


def test_lexique():
    assert set(LEXIQUE) == set(donnees.THEMES) and set(EXPRESSIONS) <= set(THEME_DU_MOT)
    assert len(THEME_DU_MOT) == sum(len(m) for m in LEXIQUE.values())  # un mot, un seul thème
    assert all(motif or mot in EXPRESSIONS for m in LEXIQUE.values() for mot, motif in m.items())


def test_compter_un_mot_par_avis_et_ton():
    avis = [("bus bus bus", "positif"), ("bus et bruit", "negatif"), ("bruit", "neutre"), ("bus, vélo", "neutre"), ("vélo", "positif")]
    par_mot = {c["mot"]: c for c in compter(avis)}
    assert [(m, c["avis"], c["ton"]) for m, c in par_mot.items()] == [
        ("bus", 3, "partage"), ("bruit", 2, "negatif"), ("vélo", 2, "positif")]
    assert compter([]) == []


@pytest.mark.parametrize("code", ["34", "75", "63"])
def test_memes_avis_que_les_indicateurs(code):
    """Les avis lus dans MongoDB sont ceux comptés dans PostgreSQL, avec la même part d'avis positifs."""
    zone = next(z for z in donnees.zones_sentiment("departement") if z["code"] == code)
    tons = [t for _, t in donnees.textes_avis(code)]
    assert len(tons) == zone["avis"]
    assert tons.count("positif") / len(tons) == pytest.approx(zone["part_positif"], abs=6e-5)  # arrondie à 4 décimales


def fiche(code):
    st.cache_data.clear()
    app = AppTest.from_file(FICHE, default_timeout=60)
    app.session_state["departement_courant"] = code
    app.run()
    assert not app.exception, app.exception
    return " ".join(h.proto.body for h in app.get("html"))


def test_fiche_peu_de_mots():
    assert "Trop peu d’avis pour faire ressortir" in fiche("57")


def test_fiche_sans_mongodb(monkeypatch):
    """MongoDB arrêté : la fiche s'affiche, sans le nuage."""
    def panne(_):
        raise ServerSelectionTimeoutError("arrêté")
    monkeypatch.setattr(donnees, "textes_avis", panne)
    html = fiche("34")
    assert "MongoDB ne répond pas" in html and "Tous les chiffres" in html
