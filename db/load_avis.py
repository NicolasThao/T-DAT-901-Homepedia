"""
Charge la couche argent du pipeline avis (lac local data/lac, produite par pipelines/avis/bronze_vers_argent.py,
cf. docs/schema_bdd.md section 7) :
  - argent/avis/            -> MongoDB, collection avis
  - argent/notes_communes/  -> PostgreSQL, table notes_habitants (commune, puis département et région : moyennes
                               pondérées par le nombre d'avis ; remplacement complet en une transaction)

Un document = un avis au format commun ; _id = « <source>:<id dans la source> ». Les lignes marquées (texte_vide,
doublon, niveau_geo NULL) sont chargées avec leur marque : c'est à la lecture de les écarter.
Le champ nlp est vide : il recevra le sentiment, les thèmes et le quartier, sans changer la structure.

Rejouable : remplacement par _id (upsert) ; les avis d'un lot précédent absents du lot chargé sont supprimés
(la couche argent est toujours complète). Les index sont recréés sans effet s'ils existent.

Usage : python db/load_avis.py [--lac data/lac]
"""

import argparse
import math
from datetime import date, datetime, time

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
    documents = [{k: propre(v) for k, v in rec.items()} | {"nlp": None} for rec in df.to_dict("records")]
    collection = mongo()[COLLECTION]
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
    charger_notes(args.lac)


def charger_notes(lac):
    n = pd.read_parquet(f"{lac}/argent/notes_communes")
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
