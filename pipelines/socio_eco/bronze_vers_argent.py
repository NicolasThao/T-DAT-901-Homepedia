"""
Pipeline socio-éco, étape 1 : bronze -> argent. Une observation INSEE par ligne, rattachée au référentiel ; lignes
douteuses marquées, jamais supprimées.

Entrée  : bronze/socio_eco/insee/<jeu>.jsonl et <jeu>_<niveau>.jsonl (scraping/insee/collecte.py : réponses brutes
          de l'API Melodi, une ligne par requête), bronze/referentiel/communes.csv
Sortie  : argent/insee/ (Parquet partitionné par jeu), remplacé en entier à chaque exécution (rejouable)

Colonnes : jeu, niveau_geo (commune, departement, region), code_geo, code_insee / code_departement / code_region
(référentiel), dimensions (dictionnaire tel que servi par l'API : AGE, SEX, EMPSTA_ENQ...), valeur, statut
(OBS_STATUS), attributs (tous les attributs de l'observation).

Règles :
- une observation = (jeu, territoire, dimensions) ; collectée plusieurs fois (relance) : la plus récente ;
- valeur NULL conservée : secret statistique (Filosofi : CONF_STATUS) ou valeur manquante ;
- hors_referentiel : commune absente du référentiel (code INSEE d'un autre millésime du COG), conservée et marquée ;
- le choix des mesures et le calcul des taux se font à l'étape or (argent_vers_or.py).

Un seul fichier, sans import local : c'est la forme d'une action « Custom PySpark » d'OVHcloud Data Platform.
Local  : spark-submit pipelines/socio_eco/bronze_vers_argent.py   (lac dans data/lac, cf. docs/deploiement_ovh.md)
OVH    : action Custom PySpark, entrée customfunc(event)
"""

import os
import time
from datetime import datetime, timezone

from pyspark.sql import Window
from pyspark.sql import functions as F
from pyspark.sql import types as T

ETAPE = "socio_eco_bronze_vers_argent"
JEUX = ["DS_FILOSOFI_CC", "DS_RP_POPULATION_PRINC", "DS_RP_EMPLOI_LR_PRINC", "DS_RP_LOGEMENT_PRINC",
        "DS_RP_DIPLOMES_PRINC", "DS_BPE", "DS_RP_POPULATION_2017"]  # mêmes clés que scraping/insee/collecte.py
NIVEAUX_SUPRA = ["departement", "region"]
NIVEAU = {"COM": "commune", "DEP": "departement", "REG": "region"}


# --- Accès au lac (bloc identique dans chaque étape : une action OVH ne peut pas importer un autre fichier) ---
def parametre(nom, defaut=None):
    """Variable de l'action : sur OVH, dictionnaire PARAMS du SDK (variables d'environnement de l'action ou du
    workflow), sinon os.environ (local, conteneur)."""
    try:
        from forepaas.core.settings import PARAMS
        if PARAMS.get(nom) not in (None, ""):
            return str(PARAMS[nom])
    except ImportError:
        pass
    return os.environ.get(nom, defaut)


def contexte(nom):
    """(spark, url) ; url("bronze/dvf/2022.csv.gz") donne l'adresse du fichier dans le lac.

    Paramètres lus par parametre() :
    - HOMEPEDIA_URL_LAC défini (ex. s3a://homepedia) : adresse directe, session Spark existante ;
    - SDK OVHcloud présent (forepaas) : source Buckets HOMEPEDIA_SOURCE (défaut « homepedia ») ;
    - sinon, local : dossier HOMEPEDIA_LAC (défaut data/lac à la racine du dépôt).
    """
    from pyspark.sql import SparkSession
    base = parametre("HOMEPEDIA_URL_LAC")
    if base:
        return SparkSession.builder.appName(nom).getOrCreate(), lambda chemin: f"{base.rstrip('/')}/{chemin}"
    try:
        from forepaas.dwh import connect
    except ImportError:
        from pathlib import Path
        racine = Path(parametre("HOMEPEDIA_LAC", Path(__file__).resolve().parents[2] / "data" / "lac"))
        spark = SparkSession.builder.appName(nom).master("local[*]").getOrCreate()
        return spark, lambda chemin: str(racine / chemin)
    cn = connect(f"dwh/{parametre('HOMEPEDIA_SOURCE', 'homepedia')}/")
    bucket = parametre("HOMEPEDIA_BUCKET", "homepedia")

    def url(chemin):
        dossier, _, fichier = chemin.rpartition("/")
        return cn.get_spark_url(dossier, fichier, bucket=bucket)
    return cn.get_spark_session(), url


def journal(message):
    print(f"[{ETAPE}] {message}", flush=True)
# ---------------------------------------------------------------------------------------------------------------


# Schéma bronze explicite : l'inférence sur ~3 Go de JSON serait lente et varierait selon les lots
OBSERVATION = T.StructType([
    T.StructField("attributes", T.MapType(T.StringType(), T.StringType())),
    T.StructField("dimensions", T.MapType(T.StringType(), T.StringType())),
    T.StructField("measures", T.MapType(T.StringType(), T.StructType([T.StructField("value", T.DoubleType())]))),
])
REPONSE = T.StructType([
    T.StructField("jeu", T.StringType()), T.StructField("page", T.LongType()),
    T.StructField("observations", T.ArrayType(OBSERVATION)),
    T.StructField("_source", T.StringType()), T.StructField("_date_collecte", T.StringType()),
    T.StructField("_batch_id", T.StringType()),
])


def lire_json(spark, url, chemin):
    try:
        df = spark.read.schema(REPONSE).json(url(chemin))
        df.limit(1).count()  # force la lecture : fichier absent -> exception ici
        return df
    except Exception as e:
        # Seul un fichier absent (jeu pas encore collecté) le fait sauter ; toute autre erreur arrête l'étape
        if not any(m in str(e) for m in ("PATH_NOT_FOUND", "Path does not exist", "FileNotFoundException",
                                         "NoSuchKey")):
            raise
        journal(f"sauté, {chemin} absent")
        return None


def observations(reponses):
    o = reponses.select("jeu", "_source", "_date_collecte", F.col("_batch_id").alias("_batch_id_collecte"),
                        F.explode("observations").alias("o"))
    geo = F.split(F.col("o.dimensions")["GEO"], "-")  # « 2026-COM-44109 » : millésime du COG, niveau, code
    dims_sans_geo = F.map_filter("o.dimensions", lambda k, v: k != "GEO")
    o = o.select(
        "jeu",
        F.element_at(geo, -2).alias("prefixe"), F.element_at(geo, -1).alias("code_geo"),
        F.element_at(geo, 1).alias("millesime_geo"),
        dims_sans_geo.alias("dimensions"),
        F.element_at(F.map_values("o.measures"), 1)["value"].alias("valeur"),
        F.col("o.attributes")["OBS_STATUS"].alias("statut"),
        F.col("o.attributes").alias("attributs"),
        "_source", F.to_timestamp("_date_collecte").alias("date_collecte"), "_batch_id_collecte",
    )
    # Clé stable d'une observation : dimensions triées (l'ordre des clés d'un dictionnaire JSON n'est pas garanti)
    cle = F.to_json(F.map_from_entries(F.array_sort(F.map_entries("dimensions"))))
    rang = F.row_number().over(Window.partitionBy("jeu", "prefixe", "code_geo", "cle")
                               .orderBy(F.col("date_collecte").desc()))
    return o.withColumn("cle", cle).withColumn("r", rang).filter("r = 1").drop("r", "cle")


def rattacher(o, communes):
    ref = communes.select("code_insee", F.col("code_departement").alias("dep_ref"),
                          F.col("code_region").alias("reg_ref"))
    deps = communes.select(F.col("code_departement").alias("dep_seul"),
                           F.col("code_region").alias("reg_dep")).distinct()
    niveau = F.create_map(*[F.lit(x) for kv in NIVEAU.items() for x in kv])
    o = (o.withColumn("niveau_geo", F.element_at(niveau, F.col("prefixe")))
         .join(F.broadcast(ref), (F.col("prefixe") == "COM") & (F.col("code_geo") == F.col("code_insee")), "left")
         .join(F.broadcast(deps), (F.col("prefixe") == "DEP") & (F.col("code_geo") == F.col("dep_seul")), "left"))
    return o.select(
        "jeu", "niveau_geo", "code_geo",
        F.when(F.col("niveau_geo") == "commune", F.col("code_geo")).alias("code_insee"),
        F.when(F.col("niveau_geo") == "commune", F.col("dep_ref"))
         .when(F.col("niveau_geo") == "departement", F.col("code_geo")).alias("code_departement"),
        F.when(F.col("niveau_geo") == "commune", F.col("reg_ref"))
         .when(F.col("niveau_geo") == "departement", F.col("reg_dep"))
         .when(F.col("niveau_geo") == "region", F.col("code_geo")).alias("code_region"),
        "millesime_geo", "dimensions", "valeur", "statut", "attributs",
        ((F.col("niveau_geo") == "commune") & F.col("dep_ref").isNull()).alias("hors_referentiel"),
        "_source", "date_collecte", "_batch_id_collecte",
    )


def executer():
    t0 = time.time()
    spark, url = contexte(ETAPE)
    lot = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    communes = spark.read.csv(url("bronze/referentiel/communes.csv"), header=True, inferSchema=False)
    morceaux = []
    for jeu in JEUX:
        for fichier in [f"{jeu}.jsonl"] + [f"{jeu}_{n}.jsonl" for n in NIVEAUX_SUPRA if jeu == "DS_FILOSOFI_CC"]:
            df = lire_json(spark, url, f"bronze/socio_eco/insee/{fichier}")
            if df is not None:
                morceaux.append(df)
    if not morceaux:
        raise SystemExit("aucun jeu INSEE dans le lac (bronze/socio_eco/insee/) : lancer scraping/insee/collecte.py")
    reponses = morceaux[0]
    for m in morceaux[1:]:
        reponses = reponses.unionByName(m)

    argent = (rattacher(observations(reponses), communes)
              .withColumn("_date_ingestion", F.current_timestamp())
              .withColumn("_batch_id", F.lit(lot)))
    argent.write.mode("overwrite").partitionBy("jeu").parquet(url("argent/insee"))

    relu = spark.read.parquet(url("argent/insee"))
    for r in relu.groupBy("jeu", "niveau_geo").agg(
            F.count(F.lit(1)).alias("obs"), F.countDistinct("code_geo").alias("territoires"),
            F.sum(F.col("valeur").isNull().cast("int")).alias("sans_valeur"),
            F.sum(F.col("hors_referentiel").cast("int")).alias("hors_ref")).orderBy("jeu", "niveau_geo").collect():
        journal(f"{r.jeu} {r.niveau_geo} : {r.obs} obs, {r.territoires} territoires, {r.sans_valeur} sans valeur, "
                f"{r.hors_ref} hors référentiel")
    journal(f"lot {lot} écrit dans argent/insee ({time.time() - t0:.0f} s)")


def customfunc(event=None):
    """Point d'entrée d'une action Custom PySpark d'OVHcloud Data Platform."""
    executer()


if __name__ == "__main__":
    executer()
