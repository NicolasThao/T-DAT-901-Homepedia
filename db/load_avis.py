"""
Charge la couche argent du pipeline avis (lac local data/lac, produite par pipelines/avis/bronze_vers_argent.py,
cf. docs/schema_bdd.md section 7) :
  - argent/avis/            -> MongoDB, collection avis
  - argent/notes_communes/  -> PostgreSQL, table notes_habitants (commune, puis département et région : moyennes
                               pondérées par le nombre d'avis ; remplacement complet en une transaction)
  - or/indicateurs_avis/    -> PostgreSQL, table indicateurs_avis, seulement si or/controles_avis est entièrement
                               PASS et porte sur ce même lot (sinon : message, table inchangée)

Un document = un avis au format commun ; _id = « <source>:<id dans la source> ». Les lignes marquées (texte_vide,
doublon, niveau_geo NULL) sont chargées avec leur marque : c'est à la lecture de les écarter.
Le champ nlp vient de argent/avis_nlp (pipelines/avis/nlp.py : langue, sentiment, thèmes) ; vide si pas encore analysé.

Rejouable : remplacement par _id (upsert) ; les avis d'un lot précédent absents du lot chargé sont supprimés
(la couche argent est toujours complète). Les index sont recréés sans effet s'ils existent.

Garde-fou : une source présente dans Mongo mais absente du lot fait refuser le chargement (sinon ses avis seraient
supprimés) ; --accepter-sources-absentes quand le retrait est voulu.

Usage : python db/load_avis.py [--lac data/lac] [--accepter-sources-absentes]
"""

import argparse
import csv
import math
from datetime import date, datetime, time
from pathlib import Path

import pandas as pd
import pymongo

from config import DB_DIR, mongo, postgres

COLLECTION = "avis"
LAC_DEFAUT = DB_DIR.parent / "data" / "lac"
PAQUET = 2000
CRITERES = ["qualite_vie", "cout_vie", "loisirs", "economie", "enfants", "transports"]
COLONNES_NOTES = ["niveau_geo", "code_geo", "source", "note_globale", "nb_avis", "nb_communes",
                  *[f"note_{c}" for c in CRITERES], "date_collecte", "_source", "_batch_id", "_date_ingestion"]
# Département / région : moyenne des notes communales pondérée par le nombre d'avis de chaque commune
AGREGATS = f"""
INSERT INTO notes_habitants ({", ".join(COLONNES_NOTES)})
SELECT %(niveau)s, {{code}}, source,
       round((sum(note_globale * nb_avis) / nullif(sum(nb_avis) FILTER (WHERE note_globale IS NOT NULL), 0))::numeric, 2),
       sum(nb_avis), count(*),
       {", ".join(f"round((sum(note_{c} * nb_avis) / nullif(sum(nb_avis) FILTER (WHERE note_{c} IS NOT NULL), 0))::numeric, 2)"
                  for c in CRITERES)},
       max(date_collecte), min(_source), min(_batch_id), now()
FROM notes_habitants n JOIN commune c ON c.code_insee = n.code_geo JOIN departement d USING (code_departement)
WHERE n.niveau_geo = 'commune' AND n.nb_avis > 0
GROUP BY {{code}}, source
"""


def propre(v):
    """Valeur Parquet -> valeur BSON : NaN/NaT -> None, date -> datetime, struct -> dict nettoyé."""
    if isinstance(v, dict):
        return {k: propre(x) for k, x in v.items()}
    if v is None or (isinstance(v, float) and math.isnan(v)) or v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if isinstance(v, date) and not isinstance(v, datetime):
        return datetime.combine(v, time())
    if hasattr(v, "item"):  # scalaires numpy
        return v.item()
    return v


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--lac", default=str(LAC_DEFAUT))
    p.add_argument("--accepter-sources-absentes", action="store_true",
                   help="autorise la suppression des avis d'une source présente dans Mongo mais absente du lot")
    args = p.parse_args()

    df = pd.read_parquet(f"{args.lac}/argent/avis")
    df["source"] = df["source"].astype(str)
    lots = df["_batch_id"].unique()
    if len(lots) != 1:
        raise SystemExit(f"argent/avis contient plusieurs lots {list(lots)} : relancer pipelines/avis/bronze_vers_argent.py")
    if not df["_id"].is_unique:
        raise SystemExit("argent/avis : _id non unique, chargement refusé")

    # Colonne map Parquet (notes_criteres) : pyarrow la rend en liste de paires (clé, valeur)
    df["notes_criteres"] = df["notes_criteres"].map(lambda m: dict(m) if isinstance(m, list) else None)
    nlp = lire_nlp(args.lac)
    documents = [{k: propre(v) for k, v in rec.items()} | {"nlp": nlp.get(rec["_id"])}
                 for rec in df.to_dict("records")]
    collection = mongo()[COLLECTION]
    # Une source déjà chargée qui manque au lot : collecte perdue ou étape argent incomplète. Le chargement
    # supprimerait tous ses avis ; refusé sauf demande explicite.
    absentes = sorted(set(collection.distinct("source")) - set(df["source"]))
    if absentes and not args.accepter_sources_absentes:
        raise SystemExit(f"sources {absentes} présentes dans Mongo mais absentes du lot {lots[0]} : chargement refusé "
                         "(relancer bronze_vers_argent.py, ou --accepter-sources-absentes si c'est voulu)")
    for i in range(0, len(documents), PAQUET):
        collection.bulk_write([pymongo.ReplaceOne({"_id": d["_id"]}, d, upsert=True)
                               for d in documents[i:i + PAQUET]], ordered=False)
    supprimes = collection.delete_many({"_batch_id": {"$ne": lots[0]}}).deleted_count

    collection.create_index("code_insee")
    collection.create_index([("code_region", 1), ("source", 1)])
    collection.create_index("date_publication")
    collection.create_index([("texte", pymongo.TEXT), ("points_positifs", pymongo.TEXT),
                             ("points_negatifs", pymongo.TEXT)],
                            default_language="french", name="texte_avis")

    par_source = df.groupby("source").agg(avis=("_id", "size"), communes=("code_insee", "nunique"),
                                          vides=("texte_vide", "sum"), doublons=("doublon", "sum"))
    print(f"Mongo : {len(documents)} avis dans {COLLECTION} (lot {lots[0]}), {supprimes} anciens supprimés")
    print(par_source.to_string())
    charger_notes(args.lac, lots[0])
    charger_indicateurs(args.lac)


def lire_csv_spark(dossier: Path) -> list[dict]:
    parts = sorted(dossier.glob("part-*.csv")) if dossier.exists() else []
    lignes = []
    for f in parts:
        with f.open(encoding="utf-8", newline="") as h:
            lignes += list(csv.DictReader(h))
    return lignes


def charger_indicateurs(lac):
    lac = Path(lac)
    rapport = lire_csv_spark(lac / "or" / "controles_avis")
    indicateurs = lire_csv_spark(lac / "or" / "indicateurs_avis")
    if not rapport or not indicateurs:
        print("or/indicateurs_avis ou or/controles_avis absent : indicateurs_avis non chargée "
              "(lancer argent_vers_or.py puis controles.py)")
        return
    echecs = [r["controle"] for r in rapport if r["ok"].lower() != "true"]
    lots, lots_rapport = {r["_batch_id"] for r in indicateurs}, {r["_batch_id"] for r in rapport}
    if echecs or len(lots) != 1 or lots != lots_rapport:
        print(f"lot or refusé, indicateurs_avis inchangée : contrôles en échec {echecs}, lot {lots}, contrôlé {lots_rapport}")
        return
    colonnes = list(indicateurs[0].keys())
    with postgres() as conn:
        conn.execute((DB_DIR / "postgres" / "schema.sql").read_text(encoding="utf-8"))
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("TRUNCATE indicateurs_avis")
            with cur.copy(f"COPY indicateurs_avis ({', '.join(colonnes)}) FROM STDIN") as copy:
                for r in indicateurs:
                    copy.write_row([r[c] if r[c] != "" else None for c in colonnes])
            compte = dict(cur.execute("SELECT niveau_geo, count(*) FROM indicateurs_avis GROUP BY 1").fetchall())
    print(f"PostgreSQL : indicateurs_avis {compte} (lot {lots.pop()}, {len(rapport)} contrôles PASS)")


def lire_nlp(lac) -> dict:
    """_id -> champ nlp (langue, sentiment, thèmes) de pipelines/avis/nlp.py ; dernier calcul retenu par avis."""
    dossier = Path(lac) / "argent" / "avis_nlp"
    if not dossier.exists() or not any(dossier.glob("*.parquet")):
        print("argent/avis_nlp absent : champ nlp vide (lancer pipelines/avis/nlp.py)")
        return {}
    n = pd.read_parquet(dossier).sort_values("_date_analyse").drop_duplicates("_id", keep="last")
    champs = ["langue", "sentiment", "sentiment_note", "sentiment_confiance", "themes", "modele", "_date_analyse"]
    return {r["_id"]: {c: propre(list(r[c]) if c == "themes" else r[c]) for c in champs}
            for r in n.to_dict("records")}


def charger_notes(lac, lot_avis):
    dossier = Path(lac) / "argent" / "notes_communes"
    if not dossier.exists() or not any(dossier.glob("*.parquet")):
        print("argent/notes_communes absent (villes-en-france pas collecté) : notes_habitants inchangée")
        return
    n = pd.read_parquet(dossier)
    lots = set(n["_batch_id"].unique())
    if lots != {lot_avis}:
        # bronze_vers_argent.py n'écrit notes_communes que si villes-en-france est présent : un ancien lot peut rester
        print(f"argent/notes_communes porte sur le lot {sorted(lots)}, pas sur {lot_avis} : notes_habitants inchangée")
        return
    # Fiche sans code INSEE (page non reconnue) : pas de clé possible. Deux fiches pour une même commune (deux URL) :
    # celle qui a le plus d'avis. Sinon la contrainte NOT NULL ou la clé primaire annule tout le chargement.
    sans_code = int(n["code_insee"].isna().sum())
    n = (n.dropna(subset=["code_insee"]).assign(nb_avis=lambda d: d["nb_avis"].fillna(0))
         .sort_values(["nb_avis", "date_collecte"]).drop_duplicates("code_insee", keep="last"))
    if sans_code:
        print(f"notes_communes : {sans_code} fiches sans code INSEE écartées")
    lignes = [
        ("commune", r["code_insee"], "villes-en-france", propre(r["note_globale"]), int(r["nb_avis"]), 1,
         *[propre(r[f"note_{c}"]) for c in CRITERES],
         propre(r["date_collecte"]), r["_source"], r["_batch_id"], propre(r["_date_ingestion"]))
        for r in n.to_dict("records")
    ]
    with postgres() as conn:
        conn.execute((DB_DIR / "postgres" / "schema.sql").read_text(encoding="utf-8"))
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("TRUNCATE notes_habitants")
            cur.executemany(f"INSERT INTO notes_habitants ({', '.join(COLONNES_NOTES)}) "
                            f"VALUES ({', '.join(['%s'] * len(COLONNES_NOTES))})", lignes)
            # Fiches dont le code n'est pas dans le référentiel (ex. Saint-Martin 97127) : gardées au niveau commune,
            # absentes des agrégats (pas de département connu)
            cur.execute(AGREGATS.format(code="c.code_departement"), {"niveau": "departement"})
            cur.execute(AGREGATS.format(code="d.code_region"), {"niveau": "region"})
            compte = dict(cur.execute("SELECT niveau_geo, count(*) FROM notes_habitants GROUP BY 1").fetchall())
    print(f"PostgreSQL : notes_habitants {compte}")


if __name__ == "__main__":
    main()
