"""Collecteur Orpi, sans réseau. Usage : python -m pytest scraping/orpi/test_collecte.py"""

import html
import json
import sys
import types
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import collecte  # noqa: E402

BASE = "https://www.orpi.com/annonce-vente-"


def url(cp, i, bien="maison-t4"):
    return f"{BASE}{bien}-ville-{cp}-{i:08x}-aaaa/"


class Site:
    """Faux site : `mortes` redirigent ; l'identifiant est la position de l'URL dans le sitemap."""

    def __init__(self, urls, mortes=(), statut=200):
        self.urls, self.mortes, self.statut, self.visites = urls, set(mortes), statut, []

    def get(self, adresse, timeout):
        r = types.SimpleNamespace(status_code=200, url=adresse, encoding=None, apparent_encoding="utf-8",
                                  raise_for_status=lambda: None)
        if adresse == collecte.INDEX_SITEMAPS:
            r.text = "<loc>https://x/sitemap-biens-a-vendre.xml</loc><loc>https://x/sitemap-biens-a-louer.xml</loc>"
        elif "sitemap" in adresse:
            assert "vendre" in adresse
            r.text = "".join(f"<loc>{u}</loc>" for u in self.urls)
        else:
            self.visites.append(adresse)
            r.status_code = self.statut
            if adresse in self.mortes:
                r.url = "https://www.orpi.com/"
            estate = {"id": self.urls.index(adresse) + 1, "type": "maison", "price": 100000,
                      "longAd": "Tel 06 12 34 56 78, a@b.fr. 120 m2",
                      "agency": {"name": "Agence", "phone": "0102030405", "email": "agence@orpi.com"}}
            r.text = f'<div data-estate="{html.escape(json.dumps(estate))}"></div>'
        return r


@pytest.fixture(autouse=True)
def sans_pause(monkeypatch):
    monkeypatch.setattr(collecte.time, "sleep", lambda s: None)


def lire(fichier):
    return [json.loads(l) for l in fichier.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("adresse, attendu", [
    (url("34000", 1), "34"), (url("01100", 1, "appartement-t2"), "01"), (url("97410", 1, "immeuble"), "974"),
    (url("20000", 1), "2A"), (url("20137", 1), "2A"), (url("20200", 1), "2B"), (url("20620", 1), "2B"),
    (url("34000", 1, "terrain"), None), (url("34000", 1, "stationnement"), None),
    (BASE + "maison-t4-ile-maurice-2750775/", None), (url("00000", 1), None)])
def test_departement(adresse, attendu):
    assert collecte.departement(adresse) == attendu


def test_tirage_equilibre_et_petits_departements(tmp_path):
    urls = [url("34000", i) for i in range(20)] + [url("48000", i) for i in range(100, 102)] + [url("34000", 999, "terrain")]
    bilan = collecte.collecter(tmp_path / "a.jsonl", par_departement=5, session=Site(urls))
    lues = lire(tmp_path / "a.jsonl")
    assert Counter(a["departement_tirage"] for a in lues) == {"34": 5, "48": 2} and bilan["ok"] == 7
    assert {a["departement_tirage"]: a["nb_logements_departement"] for a in lues} == {"34": 20, "48": 2}
    assert [a["departement_tirage"] for a in lues[:4]] == ["34", "48", "34", "48"]  # interrompue, elle reste équilibrée


def test_reprise_sans_doublon_et_page_morte_remplacee(tmp_path):
    f, urls = tmp_path / "a.jsonl", [url("34000", i) for i in range(12)]
    site = Site(urls, mortes=urls[:6])
    collecte.collecter(f, 4, session=site)
    assert len(lire(f)) == 4 and not {a["url"] for a in lire(f)} & set(urls[:6])
    site.visites.clear()
    collecte.collecter(f, 4, session=site)
    assert site.visites == []  # déjà complet : aucune page relue
    collecte.collecter(f, 6, session=site)
    assert len({a["id"] for a in lire(f)}) == len(lire(f)) == 6


def test_arret_si_blocage(tmp_path):
    site = Site([url("34000", i) for i in range(50)], statut=403)
    with pytest.raises(RuntimeError, match="blocage"):
        collecte.collecter(tmp_path / "a.jsonl", 40, session=site)
    assert len(site.visites) == collecte.MAX_ECHECS_CONSECUTIFS


def test_annonces_retirees_ne_sont_pas_un_blocage(tmp_path):
    f, urls = tmp_path / "a.jsonl", [url("48000", i) for i in range(30)]
    site = Site(urls, mortes=urls[:25])
    for _ in range(2):  # la relance ne revoit que les 25 pages retirées : elle doit finir sans erreur
        collecte.collecter(f, 40, session=site)
        assert len(lire(f)) == 5
    tout_redirige = [url("34000", i) for i in range(80)]
    with pytest.raises(RuntimeError, match="50 annonces retirees"):
        collecte.collecter(tmp_path / "b.jsonl", 100, session=Site(tout_redirige, mortes=tout_redirige))


def test_aucun_contact_garde(tmp_path):
    collecte.collecter(tmp_path / "a.jsonl", 1, session=Site([url("34000", 1)]))
    brut = (tmp_path / "a.jsonl").read_text(encoding="utf-8")
    assert "[téléphone]" in brut and "[e-mail]" in brut and "120 m2" in brut
    assert not any(x in brut for x in ("06 12", "a@b.fr", "0102030405", "agence@orpi.com"))


@pytest.mark.parametrize("texte, attendu", [
    ("Appelez le 06.12.34.56.78 !", "Appelez le [téléphone] !"), ("+33 6 12 34 56 78", "[téléphone]"),
    ("0467123456", "[téléphone]"), ("au 06123456789 pour", "au [téléphone] pour"), ("Réf 1234567890123, prix 250 000 euros, 34000", None), (None, None)])
def test_masquer_contacts(texte, attendu):
    assert collecte.masquer_contacts(texte) == (attendu or texte)


def test_nettoyage_hors_de_france():
    import pandas as pd
    from nettoyage import nettoyer
    base = {c: None for c in ("dpe_classe_conso", "dpe_classe_emission", "description", "surface_habitable_m2", "prix")}
    df = nettoyer(pd.DataFrame([base | {"id": i, "code_postal": cp, "departement_code": dep, "region_nom": region}
                                for i, (cp, dep, region) in enumerate([
        ("20247", None, "Corse"), ("01000", 1, "Auvergne-Rhône-Alpes"), (1000, 1, "Auvergne-Rhône-Alpes"),
        ("97419", None, "France d'outre-mer"), ("00000", 10000001, None), (None, None, None),
        ("90306", 10000001, None), ("20166", None, None)])]))  # Ile Maurice, Italie : codes a 5 chiffres
    assert df["departement_valide_france"].tolist() == [True] * 4 + [False] * 4


def test_charger_brut_separateur_unicode(tmp_path):
    from nettoyage import charger_brut
    lot = [{"id": 1, "description": "Séjour\u2028Cuisine\u2029Jardin\u0085"}, {"id": 2, "description": "T2"}]
    fichier = tmp_path / "brut.jsonl"
    fichier.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lot) + "\n", encoding="utf-8")
    assert charger_brut(fichier).to_dict("records") == lot


# --- Action OVHcloud ---
class Bucket:
    def __init__(self, contenu=None):
        self.contenu, self.envois = contenu, 0

    def exists(self, cle):
        assert cle == collecte.CLE_BRONZE
        return self.contenu is not None

    def fget(self, cle, chemin):
        Path(chemin).write_bytes(self.contenu)

    def fput(self, cle, chemin):
        self.contenu, self.envois = Path(chemin).read_bytes(), self.envois + 1


def action(monkeypatch, bucket, site, **variables):
    dwh = types.ModuleType("forepaas.dwh")
    dwh.connect = lambda source: bucket if source == "data_store/homepedia" else pytest.fail(source)
    monkeypatch.setitem(sys.modules, "forepaas", types.ModuleType("forepaas"))
    monkeypatch.setitem(sys.modules, "forepaas.dwh", dwh)
    monkeypatch.setattr(collecte.requests, "Session", lambda: types.SimpleNamespace(headers={}, get=site.get))
    for nom in ("ORPI_PAR_DEPARTEMENT", "ORPI_LIMITE", "ORPI_DEPART_A_VIDE", "HOMEPEDIA_BUCKET"):
        monkeypatch.delenv(nom, raising=False)
    for nom, valeur in variables.items():
        monkeypatch.setenv(nom, valeur)
    collecte.customfunc()


def test_action_premier_lancement_puis_reprise(monkeypatch):
    bucket, site = Bucket(), Site([url("34000", i) for i in range(20)])
    with pytest.raises(RuntimeError, match="ORPI_DEPART_A_VIDE"):
        action(monkeypatch, bucket, site)
    assert bucket.contenu is None and site.visites == []
    action(monkeypatch, bucket, site, ORPI_DEPART_A_VIDE="1", ORPI_LIMITE="3")
    assert len(bucket.contenu.splitlines()) == 3
    action(monkeypatch, bucket, site, ORPI_PAR_DEPARTEMENT="8")
    assert len({json.loads(l)["id"] for l in bucket.contenu.splitlines()}) == 8


def test_action_garde_la_collecte_en_cas_de_blocage(monkeypatch):
    urls = [url("34000", i) for i in range(60)]
    bucket, site = Bucket(), Site(urls)
    monkeypatch.setattr(collecte, "MAX_ECHECS_CONSECUTIFS", 3)
    lire_page, n = collecte.lire_page, iter(range(1000))
    monkeypatch.setattr(collecte, "lire_page", lambda s, u: lire_page(s, u) if next(n) < 5 else (None, "HTTP 403"))
    with pytest.raises(RuntimeError, match="403"):
        action(monkeypatch, bucket, site, ORPI_DEPART_A_VIDE="1")
    assert len(bucket.contenu.splitlines()) == 5
