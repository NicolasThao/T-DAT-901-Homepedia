"""
Charge dans MongoDB (collection avis) la couche argent du pipeline avis : argent/avis/ du lac local data/lac
(produit par pipelines/avis/bronze_vers_argent.py, cf. docs/schema_bdd.md section 7).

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

from config import DB_DIR, mongo

COLLECTION = "avis"
LAC_DEFAUT = DB_DIR.parent / "data" / "lac"
PAQUET = 2000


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


if __name__ == "__main__":
    main()
