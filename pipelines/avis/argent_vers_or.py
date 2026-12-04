"""
Pipeline avis, étape 2 : argent -> or. Indicateurs des avis par zone (commune, département, région).

Entrée  : argent/avis/ (Parquet, bronze_vers_argent.py), argent/avis_nlp/ (Parquet, nlp.py),
          bronze/referentiel/communes.csv (département -> région)
Sortie  : or/indicateurs_avis/ (un CSV : petit, chargé dans PostgreSQL par db/load_avis.py si les contrôles passent)

Avis retenus : non vides, non doublons. Rattachement : un avis de commune compte pour sa commune, son département
et sa région ; un avis rattaché à une région seulement (Routard sans commune, r/Bretagne...) compte pour sa
région seulement. Avis non rattachés : exclus des indicateurs (comptés par les contrôles).

Indicateurs par zone :
- nb_avis, nb_avis_analyses (sentiment calculé : texte en français), nb_sources, date_min, date_max ;
- note_habitants_moyenne : moyenne des notes données par les habitants eux-mêmes (sur 5), quand la source en a ;
- sentiment_moyen (espérance en étoiles, 1 à 5), part_negatif, part_positif ;
- par thème t : part_<t> (part des avis analysés qui citent le thème) et sentiment_<t> (sentiment moyen de ces avis).
Une zone avec moins de SEUIL_AVIS avis analysés garde ses comptes mais ses moyennes et parts sont NULL : un score
calculé sur 2 avis serait affiché comme s'il était fiable.

Un seul fichier, sans import local : c'est la forme d'une action « Custom PySpark » d'OVHcloud Data Platform.
Local  : spark-submit pipelines/avis/argent_vers_or.py
OVH    : action Custom PySpark, entrée customfunc(event)
"""

import os
import time
from datetime import datetime, timezone

from pyspark.sql import Window
from pyspark.sql import functions as F

ETAPE = "avis_argent_vers_or"
SEUIL_AVIS = 5
THEMES = ["securite", "bruit", "proprete", "transports", "commerces", "ecoles", "nature", "logement", "emploi",
          "sante", "culture_loisirs", "ambiance"]  # mêmes clés que pipelines/avis/nlp.py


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
    - HOMEPEDIA_URL_LAC défini (ex. s3a://project-<id>/homepedia) : adresse directe, session Spark existante ;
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

    # get_spark_url (constaté au 1er run OVH, 2026-12-01) concatène ses deux premiers arguments sans « / » et peut
    # renvoyer une liste, que DataFrameWriter.parquet refuse. On en tire une seule fois l'adresse de base du lac à
    # partir d'un fichier connu du bronze, puis les chemins sont construits par concaténation.
    repere = "bronze/referentiel/communes.csv"
    adresse = cn.get_spark_url("", repere, bucket=bucket)
    adresse = adresse[0] if isinstance(adresse, (list, tuple)) else adresse
    if not str(adresse).endswith(repere):
        raise RuntimeError(f"adresse inattendue renvoyée par get_spark_url : {adresse}")
    base = str(adresse)[: -len(repere)]
    journal(f"lac : {base}")
    return cn.get_spark_session(), lambda chemin: base + chemin


def journal(message):
    print(f"[{ETAPE}] {message}", flush=True)
# ---------------------------------------------------------------------------------------------------------------


def avis_enrichis(spark, url):
    avis = (spark.read.parquet(url("argent/avis"))
            .filter(~F.col("texte_vide") & ~F.col("doublon") & F.col("niveau_geo").isNotNull()))
    nlp = (spark.read.parquet(url("argent/avis_nlp"))
           .withColumn("r", F.row_number().over(
               Window.partitionBy("_id").orderBy(F.col("_date_analyse").desc())))
           .filter("r = 1").select("_id", "sentiment", "sentiment_note", "themes"))
    return avis.join(nlp, "_id", "left")


def par_zone(a):
    """Une ligne par (avis, zone) : commune + département + région, ou région seule."""
    commune = a.filter(F.col("niveau_geo") == "commune")
    return (commune.select("*", F.lit("commune").alias("niveau"), F.col("code_insee").alias("code_geo"))
            .unionByName(commune.select("*", F.lit("departement").alias("niveau"),
                                        F.col("code_departement").alias("code_geo")))
            .unionByName(a.filter(F.col("code_region").isNotNull())
                         .select("*", F.lit("region").alias("niveau"), F.col("code_region").alias("code_geo"))))


def indicateurs(z):
    analyse = F.col("sentiment_note").isNotNull()
    fiable = F.col("nb_avis_analyses") >= SEUIL_AVIS
    aggs = [
        F.count(F.lit(1)).alias("nb_avis"),
        F.sum(analyse.cast("int")).alias("nb_avis_analyses"),
        F.countDistinct("source").alias("nb_sources"),
        F.min("date_publication").alias("date_min"), F.max("date_publication").alias("date_max"),
        F.avg("note").alias("note_habitants_moyenne"),
        F.sum(F.col("note").isNotNull().cast("int")).alias("nb_notes_habitants"),
        F.avg("sentiment_note").alias("sentiment_moyen"),
        F.avg(F.when(analyse, (F.col("sentiment") == "negatif").cast("int"))).alias("part_negatif"),
        F.avg(F.when(analyse, (F.col("sentiment") == "positif").cast("int"))).alias("part_positif"),
    ]
    for t in THEMES:
        cite = F.array_contains("themes", t)
        aggs += [F.avg(F.when(analyse, cite.cast("int"))).alias(f"part_{t}"),
                 F.avg(F.when(analyse & cite, F.col("sentiment_note"))).alias(f"sentiment_{t}")]
    g = z.groupBy(F.col("niveau").alias("niveau_geo"), "code_geo").agg(*aggs)
    moyennes = ["sentiment_moyen", "part_negatif", "part_positif"] + [f"{p}_{t}" for t in THEMES for p in ("part", "sentiment")]
    return g.select(
        "niveau_geo", "code_geo", "nb_avis", "nb_avis_analyses", "nb_sources", "date_min", "date_max",
        F.round(F.when(F.col("nb_notes_habitants") >= SEUIL_AVIS, F.col("note_habitants_moyenne")), 3)
         .alias("note_habitants_moyenne"),
        "nb_notes_habitants",
        *[F.round(F.when(fiable, F.col(c)), 4).alias(c) for c in moyennes],
    )


def executer():
    t0 = time.time()
    spark, url = contexte(ETAPE)
    lot = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ind = (indicateurs(par_zone(avis_enrichis(spark, url)))
           .withColumn("_source", F.lit("avis"))
           .withColumn("_date_ingestion", F.current_timestamp())
           .withColumn("_batch_id", F.lit(lot)))
    ind.coalesce(1).write.mode("overwrite").option("header", True).csv(url("or/indicateurs_avis"))
    relu = spark.read.csv(url("or/indicateurs_avis"), header=True, inferSchema=True)
    for r in relu.groupBy("niveau_geo").agg(
            F.count(F.lit(1)).alias("zones"),
            F.sum((F.col("sentiment_moyen").isNotNull()).cast("int")).alias("fiables"),
            F.sum("nb_avis").alias("avis")).orderBy("niveau_geo").collect():
        journal(f"{r.niveau_geo} : {r.zones} zones ({r.fiables} avec >= {SEUIL_AVIS} avis analysés), {r.avis} avis")
    journal(f"lot {lot} écrit dans or/indicateurs_avis ({time.time() - t0:.0f} s)")


def customfunc(event=None):
    """Point d'entrée d'une action Custom PySpark d'OVHcloud Data Platform."""
    executer()


if __name__ == "__main__":
    executer()
