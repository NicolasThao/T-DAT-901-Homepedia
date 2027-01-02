"""
Follow-up 3 — chiffres affichés dans le deck (-> faits.json) : lus dans les bases, sauf ceux du bloc RELEVES.

Le code lu est celui du dépôt (app/ et db/) ; bases démarrées.
Usage : .venv/Scripts/python docs/followup3/faits.py
"""
import json
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent
CODE = ICI.parents[1]
sys.path[:0] = [str(CODE / "app"), str(CODE / "db")]
import indicateurs  # noqa: E402
from config import mongo, postgres  # noqa: E402

# Relevés hors base : exécutions OVHcloud (trace des plans du 30 et 31/12/2026) et tests lancés le 02/01/2027
RELEVES = {
    "ovh_prix_min": 18, "ovh_prix_s": 39, "ovh_prix_controles": 28, "ovh_prix_lignes_comparees": 124508, "ovh_prix_ecarts": 0,
    "ovh_avis_controles": 19, "avis_spearman": 0.861, "avis_notes_compares": 2985,
    "tests_app": 170, "controles_bdd": 88, "controles_bdd_ok": 88,
    "etapes_sujet": 4, "bases": 2, "echelles": 3, "domaines": 3, "ecrans": 6, "seuil": 30, "annees_dvf": 4, "sources_fu2": 3,
}
SOURCES = ["Ventes DVF", "Référentiel géo", "Annonces Orpi", "Avis Reddit", "Avis Routard", "Avis villes-en-france",
           "Avis villesavivre", "INSEE recensement", "INSEE revenus", "INSEE équipements", "ADEME diagnostics", "SDES argiles"]


def main():
    with postgres() as c:
        un = lambda sql: c.execute(sql).fetchone()[0]  # noqa: E731
        f = {
            "dvf_lignes": un("SELECT sum(nb_lignes_source) FROM mutation_dvf"),
            "dvf_ventes": un("SELECT count(*) FROM mutation_dvf"),
            "indicateurs_prix": un("SELECT count(*) FROM indicateurs_prix"),
            "indicateurs_marche": un("SELECT count(*) FROM indicateurs_marche"),
            "communes_insee": un("SELECT count(*) FROM indicateurs_socio_eco WHERE niveau_geo = 'commune'"),
            "communes": un("SELECT count(*) FROM commune WHERE type = 'commune-actuelle'"),
            "dpe": un("SELECT sum(nb_dpe) FROM indicateurs_logement WHERE niveau_geo = 'departement'"),
            "dpe_passoires_pct": round(100 * un("SELECT sum(nb_passoires)::float8 / sum(nb_dpe) FROM indicateurs_logement WHERE niveau_geo = 'departement'"), 1),
            "maisons_argiles": un("SELECT sum(nb_maisons_argiles) FROM indicateurs_logement WHERE niveau_geo = 'departement'"),
            "annonces": un("SELECT count(*) FROM annonce"),
            "annonces_hors_france": un("SELECT count(*) FROM annonce WHERE code_insee IS NULL"),
            "departements_a_renover": un("SELECT count(part_a_renover) FROM indicateurs_annonces WHERE niveau_geo = 'departement'"),
            "departements_avis": un("SELECT count(*) FROM indicateurs_avis WHERE niveau_geo = 'departement' AND nb_avis_analyses >= 30"),
            "departements": un("SELECT count(*) FROM departement"),
            "sources_avis": 4,
        }
    avis = mongo()["avis"]
    f["avis"] = avis.count_documents({})
    f["avis_analyses"] = avis.count_documents({"nlp": {"$ne": None}})
    f["avis_francais"] = avis.count_documents({"nlp.langue": "fr"})
    assert len(avis.distinct("source")) == f["sources_avis"]
    f["indicateurs_app"] = len(indicateurs.INDICATEURS)
    f["indicateurs_exemple"] = len(indicateurs.tableau("departement").exemples)
    f["sources"] = len(SOURCES)
    f |= RELEVES
    f = {k: float(v) if isinstance(v, float) else int(v) for k, v in f.items()}
    (ICI / "faits.json").write_text(json.dumps(f, indent=2), encoding="utf-8")
    print(json.dumps(f, indent=1))


if __name__ == "__main__":
    main()
