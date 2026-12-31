"""Détection des annonces à rénover. Usage : python -m pytest db/test_a_renover.py"""

import sys
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from load_postgres import a_renover  # noqa: E402

OUI = ["Maison à rénover", "Travaux à prévoir, beau potentiel", "L'appartement nécessite quelques travaux de rafraîchissement",
       "Des travaux d'embellissement sont à prévoir", "Des travaux sont nécessaires",
       "Des travaux de remise au goût du jour et de rénovation seront nécessaires", "Studio à rafraîchir",
       "Aucuns travaux dans la copropriété, mais appartement à rénover entièrement"]
NON = ["Aucun travaux à prévoir", "Sans travaux à prévoir", "Il n'y a plus de travaux à prévoir", "Rien à rénover",
       "Aucuns travaux ne sont nécessaires", "Ici, ni travaux ni rénovation à prévoir", "Entièrement rénovée en 2020",
       "Aucune enveloppe travaux à prévoir", "Une piscine pour vous rafraîchir"]


@pytest.mark.parametrize("forme", ["NFC", "NFD"])
@pytest.mark.parametrize("texte, attendu", [(t, True) for t in OUI] + [(t, False) for t in NON])
def test_logement(texte, attendu, forme):
    assert a_renover("maison", unicodedata.normalize(forme, texte)) is attendu


@pytest.mark.parametrize("type_bien, texte", [("terrain", "Grange à rénover"), ("programme-neuf", "x"), ("maison", None)])
def test_hors_champ(type_bien, texte):
    assert a_renover(type_bien, texte) is None
