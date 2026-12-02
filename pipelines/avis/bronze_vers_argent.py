"""
Pipeline avis, étape 1 : bronze -> argent. Un avis, un commentaire ou un message de forum par ligne, au format commun
décrit dans docs/schema_bdd.md (section 7) ; lignes douteuses marquées, jamais supprimées.

Entrée  : bronze/avis/villes_en_france/fiches.jsonl (scraping/villes_en_france/collecte.py)
          bronze/avis/routard/fils.jsonl            (scraping/routard/collecte.py)
          bronze/referentiel/communes.csv           (db/ovh.py envoyer [--sans-dvf])
          Une source absente du lac est sautée (journalisé) : les autres sont traitées.
Sortie  : argent/avis/            Parquet partitionné par source : les avis au format commun
          argent/notes_communes/  Parquet : notes agrégées par commune affichées par villes-en-france
          Remplacées en entier à chaque exécution (rejouable).

Règles :
- _id = « <source>:<id dans la source> » ; date_publication = date de l'avis, pas de la collecte ;
- pseudonyme jamais recopié : auteur_hash = SHA-256 de « source:pseudonyme » (dédoublonnage seulement) ;
- territoire : commune -> département et région par le référentiel ; message Routard sans commune dans le titre :
  région de la sous-catégorie ; sinon niveau_geo NULL (non rattaché, conservé) ;
- texte_vide : ni texte, ni points positifs / négatifs (ex. message qui ne faisait que citer) ;
- doublon : même texte normalisé (minuscules, espaces) d'au moins 50 caractères déjà publié avant (toutes sources).

Un seul fichier, sans import local : c'est la forme d'une action « Custom PySpark » d'OVHcloud Data Platform.
Local  : spark-submit pipelines/avis/bronze_vers_argent.py   (lac dans data/lac, cf. docs/deploiement_ovh.md)
OVH    : action Custom PySpark, entrée customfunc(event)
"""

import os
import time
from datetime import datetime, timezone

from pyspark.sql import Window
from pyspark.sql import functions as F
from pyspark.sql import types as T

ETAPE = "avis_bronze_vers_argent"
LONGUEUR_MIN_DOUBLON = 50
CRITERES = {  # libellé villes-en-france -> colonne
    "Qualité de vie": "qualite_vie", "Coût de la vie": "cout_vie", "Loisirs": "loisirs",
    "Économie": "economie", "Enfants": "enfants", "Transports": "transports",
}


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


# Schémas bronze explicites : l'inférence varierait d'un lot à l'autre (champs absents, clés accentuées)
COMMENTAIRE_VEF = T.StructType([
    T.StructField("avis_id", T.StringType()), T.StructField("auteur", T.StringType()),
    T.StructField("date", T.StringType()), T.StructField("note", T.DoubleType()),
    T.StructField("texte", T.StringType()), T.StructField("points_positifs", T.StringType()),
    T.StructField("points_negatifs", T.StringType()),
])
FICHE_VEF = T.StructType([
    T.StructField("code_insee", T.StringType()), T.StructField("nom", T.StringType()),
    T.StructField("population", T.LongType()), T.StructField("note_globale", T.DoubleType()),
    T.StructField("nb_avis", T.LongType()),
    T.StructField("notes_criteres", T.MapType(T.StringType(), T.DoubleType())),
    T.StructField("commentaires", T.ArrayType(COMMENTAIRE_VEF)),
    T.StructField("url", T.StringType()), T.StructField("_source", T.StringType()),
    T.StructField("_batch_id", T.StringType()), T.StructField("_date_collecte", T.StringType()),
])
MESSAGE_ROUTARD = T.StructType([
    T.StructField("post_id", T.LongType()), T.StructField("numero", T.LongType()),
    T.StructField("date", T.StringType()), T.StructField("auteur", T.StringType()),
    T.StructField("reponse_a", T.LongType()), T.StructField("texte", T.StringType()),
])
FIL_ROUTARD = T.StructType([
    T.StructField("fil_id", T.LongType()), T.StructField("titre", T.StringType()),
    T.StructField("url", T.StringType()), T.StructField("categorie", T.StringType()),
    T.StructField("code_region", T.StringType()), T.StructField("code_insee_titre", T.StringType()),
    T.StructField("messages", T.ArrayType(MESSAGE_ROUTARD)),
    T.StructField("_source", T.StringType()), T.StructField("_batch_id", T.StringType()),
])
CONTEXTE = T.StructType([
    T.StructField("fil_id", T.LongType()), T.StructField("titre", T.StringType()),
    T.StructField("numero", T.LongType()), T.StructField("reponse_a", T.LongType()),
])


def lire_json(spark, url, chemin, schema):
    try:
        df = spark.read.schema(schema).json(url(chemin))
        df.limit(1).count()  # force la lecture : fichier absent -> exception ici
        return df
    except Exception as e:  # AnalysisException (chemin absent) : la source n'a pas encore été collectée
        journal(f"source sautée, {chemin} illisible : {type(e).__name__}")
        return None


def vide(col):
    return F.coalesce(F.length(F.trim(col)), F.lit(0)) == 0


def avis_villes_en_france(fiches):
    c = fiches.select("code_insee", "url", "_source", "_batch_id",
                      F.explode("commentaires").alias("c")).select("code_insee", "url", "_source", "_batch_id", "c.*")
    return c.select(
        F.concat(F.lit("villes-en-france:"), "avis_id").alias("_id"),
        F.lit("villes-en-france").alias("source"),
        F.concat("url", F.lit("#avis-"), "avis_id").alias("url"),
        "code_insee",
        F.lit(None).cast("string").alias("code_region_source"),
        F.to_date("date", "dd/MM/yyyy").alias("date_publication"),
        "auteur",
        "note",
        "texte", "points_positifs", "points_negatifs",
        F.lit(None).cast(CONTEXTE).alias("contexte"),
        "_source", F.col("_batch_id").alias("_batch_id_collecte"),
    )


def avis_routard(fils):
    m = fils.select("fil_id", "titre", "url", "code_region", "code_insee_titre", "_source", "_batch_id",
                    F.explode("messages").alias("m")).select("*", "m.*").drop("m")
    return m.select(
        F.concat(F.lit("routard:"), F.col("post_id").cast("string")).alias("_id"),
        F.lit("routard").alias("source"),
        F.concat("url", F.lit("/"), F.col("numero").cast("string")).alias("url"),
        F.col("code_insee_titre").alias("code_insee"),
        F.col("code_region").alias("code_region_source"),
        F.to_date(F.to_timestamp("date")).alias("date_publication"),
        "auteur",
        F.lit(None).cast("double").alias("note"),
        "texte",
        F.lit(None).cast("string").alias("points_positifs"),
        F.lit(None).cast("string").alias("points_negatifs"),
        F.struct("fil_id", "titre", "numero", "reponse_a").cast(CONTEXTE).alias("contexte"),
        "_source", F.col("_batch_id").alias("_batch_id_collecte"),
    )


def territoire_et_marques(avis, communes):
    ref = communes.select("code_insee", F.col("code_departement").alias("dep_ref"),
                          F.col("code_region").alias("reg_ref"))
    a = avis.join(F.broadcast(ref), "code_insee", "left")
    a = a.select(
        "*",
        F.when(F.col("dep_ref").isNotNull(), F.lit("commune"))
         .when(F.col("code_region_source").isNotNull(), F.lit("region")).alias("niveau_geo"),
        F.when(F.col("dep_ref").isNotNull(), F.col("code_insee")).alias("code_insee_ok"),
        F.col("dep_ref").alias("code_departement"),
        F.coalesce("reg_ref", "code_region_source").alias("code_region"),
    )
    texte_norm = F.lower(F.regexp_replace(F.trim(F.concat_ws(" ", "texte", "points_positifs", "points_negatifs")),
                                          r"\s+", " "))
    rang = F.row_number().over(Window.partitionBy("texte_norm").orderBy("date_publication", "_id"))
    a = a.withColumn("texte_norm", texte_norm)
    return a.select(
        "_id", "source", "url", "niveau_geo",
        F.col("code_insee_ok").alias("code_insee"), "code_departement", "code_region",
        F.lit(None).cast("string").alias("quartier"),
        "date_publication",
        F.when(F.col("auteur").isNotNull(), F.sha2(F.concat_ws(":", "source", "auteur"), 256)).alias("auteur_hash"),
        "note", "texte", "points_positifs", "points_negatifs", "contexte",
        (vide(F.col("texte")) & vide(F.col("points_positifs")) & vide(F.col("points_negatifs"))).alias("texte_vide"),
        ((F.length("texte_norm") >= LONGUEUR_MIN_DOUBLON) & (rang > 1)).alias("doublon"),
        "_source", "_batch_id_collecte",
    )


def notes_communes(fiches, communes):
    n = fiches.select(
        "code_insee", "nom", "population", "note_globale", "nb_avis",
        F.size("commentaires").alias("nb_commentaires_affiches"),
        *[F.col("notes_criteres")[libelle].alias(f"note_{col}") for libelle, col in CRITERES.items()],
        F.to_timestamp("_date_collecte").alias("date_collecte"), "url", "_source",
        F.col("_batch_id").alias("_batch_id_collecte"),
    )
    return n.join(F.broadcast(communes), "code_insee", "left")


def executer():
    t0 = time.time()
    spark, url = contexte(ETAPE)
    lot = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    communes = spark.read.csv(url("bronze/referentiel/communes.csv"), header=True, inferSchema=False)

    fiches = lire_json(spark, url, "bronze/avis/villes_en_france/fiches.jsonl", FICHE_VEF)
    fils = lire_json(spark, url, "bronze/avis/routard/fils.jsonl", FIL_ROUTARD)
    morceaux = []
    if fiches is not None:
        # Une commune collectée deux fois (relance) : la fiche la plus récente
        fiches = (fiches.withColumn("r", F.row_number().over(
            Window.partitionBy("url").orderBy(F.col("_date_collecte").desc()))).filter("r = 1").drop("r"))
        morceaux.append(avis_villes_en_france(fiches))
    if fils is not None:
        fils = (fils.withColumn("r", F.row_number().over(
            Window.partitionBy("fil_id").orderBy(F.col("_batch_id").desc()))).filter("r = 1").drop("r"))
        morceaux.append(avis_routard(fils))
    if not morceaux:
        raise SystemExit("aucune source d'avis dans le lac (bronze/avis/...) : lancer d'abord un collecteur")

    avis = morceaux[0]
    for m in morceaux[1:]:
        avis = avis.unionByName(m)
    argent = (territoire_et_marques(avis, communes)
              .withColumn("_date_ingestion", F.current_timestamp())
              .withColumn("_batch_id", F.lit(lot)))
    argent.write.mode("overwrite").partitionBy("source").parquet(url("argent/avis"))

    if fiches is not None:
        (notes_communes(fiches, communes)
         .withColumn("_date_ingestion", F.current_timestamp()).withColumn("_batch_id", F.lit(lot))
         .write.mode("overwrite").parquet(url("argent/notes_communes")))

    relu = spark.read.parquet(url("argent/avis"))
    for r in relu.groupBy("source").agg(
            F.count(F.lit(1)).alias("avis"),
            F.sum(F.col("niveau_geo").isNull().cast("int")).alias("non_rattaches"),
            F.sum(F.col("texte_vide").cast("int")).alias("vides"),
            F.sum(F.col("doublon").cast("int")).alias("doublons")).orderBy("source").collect():
        journal(f"{r.source} : {r.avis} avis, {r.non_rattaches} non rattachés, {r.vides} vides, {r.doublons} doublons")
    journal(f"lot {lot} écrit dans argent/avis ({time.time() - t0:.0f} s)")


def customfunc(event=None):
    """Point d'entrée d'une action Custom PySpark d'OVHcloud Data Platform."""
    executer()


if __name__ == "__main__":
    executer()
