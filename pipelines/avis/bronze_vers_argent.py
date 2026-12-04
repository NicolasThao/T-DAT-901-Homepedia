"""
Pipeline avis, étape 1 : bronze -> argent. Un avis, un commentaire ou un message de forum par ligne, au format commun
décrit dans docs/schema_bdd.md (section 7) ; lignes douteuses marquées, jamais supprimées.

Entrée  : bronze/avis/villes_en_france/fiches.jsonl (scraping/villes_en_france/collecte.py)
          bronze/avis/routard/fils.jsonl            (scraping/routard/collecte.py)
          bronze/avis/villesavivre/communes.jsonl   (scraping/villesavivre/collecte.py)
          bronze/avis/reddit/posts.jsonl, commentaires.jsonl (scraping/reddit/collecte.py)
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
- doublon : même texte normalisé (minuscules, espaces) d'au moins 50 caractères déjà publié avant (toutes sources) ;
- Reddit : posts retenus s'ils parlent de cadre de vie (MOTS_CADRE_DE_VIE, même liste que le collecteur), tous les
  commentaires collectés (le collecteur ne lit que ceux de ces posts) ; « [deleted] » / « [removed] » -> texte vide.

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
CRITERES_VILLESAVIVRE = {  # champ score_* de villesavivre (1 à 5) -> clé de notes_criteres
    "score_culture": "culture", "score_education": "education", "score_environment": "environnement",
    "score_health": "sante", "score_security": "securite", "score_services": "services", "score_sport": "sport",
    "score_transportation": "transports",
}
# Copie de scraping/reddit/collecte.py (une action OVH ne peut pas importer un autre fichier)
MOTS_CADRE_DE_VIE = (
    r"(?i)\b(quartiers?|habiter|habite|vivre|d[ée]m[ée]nag\w*|emm[ée]nag\w*|s'installer|installer|logements?|loyers?|"
    r"appart\w*|colocation|voisin\w*|s[ée]curit[ée]|ins[ée]curit[ée]|agression\w*|cambriol\w*|deal\w*|"
    r"bruit\w*|nuisances?|propret[ée]|sale|ambiance|tram\w*|bus|m[ée]tro|transports?|[ée]coles?|"
    r"coll[eè]ges?|lyc[ée]es?|cadre de vie|qualit[ée] de vie|o[uù] vivre|o[uù] habiter)\b"
)
NOTES_CRITERES = T.MapType(T.StringType(), T.DoubleType())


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
    T.StructField("fil_id", T.StringType()), T.StructField("titre", T.StringType()),
    T.StructField("numero", T.LongType()), T.StructField("reponse_a", T.LongType()),
])


AVIS_VILLESAVIVRE = T.StructType(
    [T.StructField("id", T.LongType()), T.StructField("created_at", T.StringType()),
     T.StructField("pseudo", T.StringType()), T.StructField("texte", T.StringType()),
     T.StructField("score_global", T.DoubleType())]
    + [T.StructField(c, T.DoubleType()) for c in CRITERES_VILLESAVIVRE])
COMMUNE_VILLESAVIVRE = T.StructType([
    T.StructField("insee_code", T.StringType()), T.StructField("url", T.StringType()),
    T.StructField("avis", T.ArrayType(AVIS_VILLESAVIVRE)), T.StructField("_source", T.StringType()),
    T.StructField("_batch_id", T.StringType()), T.StructField("_date_collecte", T.StringType()),
])
POST_REDDIT = T.StructType([
    T.StructField("id", T.StringType()), T.StructField("subreddit", T.StringType()),
    T.StructField("created_utc", T.LongType()), T.StructField("title", T.StringType()),
    T.StructField("selftext", T.StringType()), T.StructField("author", T.StringType()),
    T.StructField("niveau_geo", T.StringType()), T.StructField("code_geo", T.StringType()),
    T.StructField("_source", T.StringType()), T.StructField("_batch_id", T.StringType()),
])
COMMENTAIRE_REDDIT = T.StructType([
    T.StructField("id", T.StringType()), T.StructField("post_id", T.StringType()),
    T.StructField("parent_id", T.StringType()), T.StructField("created_utc", T.LongType()),
    T.StructField("body", T.StringType()), T.StructField("author", T.StringType()),
    T.StructField("subreddit_demande", T.StringType()),
    T.StructField("niveau_geo", T.StringType()), T.StructField("code_geo", T.StringType()),
    T.StructField("_source", T.StringType()), T.StructField("_batch_id", T.StringType()),
])


def lire_json(spark, url, chemin, schema):
    try:
        df = spark.read.schema(schema).json(url(chemin))
        df.limit(1).count()  # force la lecture : fichier absent -> exception ici
        return df
    except Exception as e:
        # Seul un fichier absent (source pas encore collectée) fait sauter la source. Toute autre erreur (timeout S3,
        # droits, JSON illisible) arrête l'étape : sinon la source disparaîtrait de argent/avis, puis de Mongo.
        if not any(m in str(e) for m in ("PATH_NOT_FOUND", "Path does not exist", "FileNotFoundException",
                                         "NoSuchKey")):
            raise
        journal(f"source sautée, {chemin} absent")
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
        F.lit(None).cast(NOTES_CRITERES).alias("notes_criteres"),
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
        F.lit(None).cast(NOTES_CRITERES).alias("notes_criteres"),
        "texte",
        F.lit(None).cast("string").alias("points_positifs"),
        F.lit(None).cast("string").alias("points_negatifs"),
        F.struct("fil_id", "titre", "numero", "reponse_a").cast(CONTEXTE).alias("contexte"),
        "_source", F.col("_batch_id").alias("_batch_id_collecte"),
    )


def avis_villesavivre(communes_vav):
    a = communes_vav.select("insee_code", "url", "_source", "_batch_id",
                            F.explode("avis").alias("a")).select("insee_code", "url", "_source", "_batch_id", "a.*")
    criteres = F.create_map(*[x for champ, cle in CRITERES_VILLESAVIVRE.items() for x in (F.lit(cle), F.col(champ))])
    return a.select(
        F.concat(F.lit("villesavivre:"), F.col("id").cast("string")).alias("_id"),
        F.lit("villesavivre").alias("source"),
        F.concat("url", F.lit("#avis-"), F.col("id").cast("string")).alias("url"),
        F.col("insee_code").alias("code_insee"),
        F.lit(None).cast("string").alias("code_region_source"),
        F.to_date(F.to_timestamp("created_at")).alias("date_publication"),
        F.col("pseudo").alias("auteur"),
        F.col("score_global").alias("note"),
        F.map_filter(criteres, lambda k, v: v.isNotNull()).alias("notes_criteres"),
        "texte",
        F.lit(None).cast("string").alias("points_positifs"),
        F.lit(None).cast("string").alias("points_negatifs"),
        F.lit(None).cast(CONTEXTE).alias("contexte"),
        "_source", F.col("_batch_id").alias("_batch_id_collecte"),
    )


def avis_reddit(posts, commentaires):
    """Posts sur le cadre de vie + commentaires collectés ; rattachement par le subreddit."""
    def geo():
        return (F.when(F.col("niveau_geo") == "commune", F.col("code_geo")).alias("code_insee"),
                F.when(F.col("niveau_geo") == "region", F.col("code_geo")).alias("code_region_source"))

    def present(c):  # « [deleted] » / « [removed] » : contenu supprimé sur Reddit
        return F.when(~F.col(c).isin("[deleted]", "[removed]"), F.col(c))

    sans_ = F.lit(None).cast("string")
    morceaux = []
    if posts is not None:
        p = posts.filter(F.concat_ws(" ", "title", "selftext").rlike(MOTS_CADRE_DE_VIE))
        morceaux.append(p.select(
            F.concat(F.lit("reddit:"), "id").alias("_id"), F.lit("reddit").alias("source"),
            F.concat(F.lit("https://www.reddit.com/r/"), "subreddit", F.lit("/comments/"), "id").alias("url"),
            *geo(), F.to_date(F.from_unixtime("created_utc")).alias("date_publication"),
            present("author").alias("auteur"), F.lit(None).cast("double").alias("note"),
            F.lit(None).cast(NOTES_CRITERES).alias("notes_criteres"),
            F.concat_ws("\n", "title", present("selftext")).alias("texte"),
            sans_.alias("points_positifs"), sans_.alias("points_negatifs"),
            F.struct(F.col("id").alias("fil_id"), F.col("title").alias("titre"), F.lit(0).cast("long").alias("numero"),
                     F.lit(None).cast("long").alias("reponse_a")).cast(CONTEXTE).alias("contexte"),
            "_source", F.col("_batch_id").alias("_batch_id_collecte"),
        ))
    if commentaires is not None:
        c = commentaires.filter(F.col("id").isNotNull())  # lignes « vide » : marqueurs de reprise du collecteur
        if posts is not None:
            c = c.join(posts.select(F.col("id").alias("post_id"), F.col("title").alias("titre")), "post_id", "left")
        else:
            c = c.withColumn("titre", sans_)
        morceaux.append(c.select(
            F.concat(F.lit("reddit:"), "id").alias("_id"), F.lit("reddit").alias("source"),
            F.concat(F.lit("https://www.reddit.com/r/"), "subreddit_demande", F.lit("/comments/"), "post_id",
                     F.lit("/_/"), "id").alias("url"),
            *geo(), F.to_date(F.from_unixtime("created_utc")).alias("date_publication"),
            present("author").alias("auteur"), F.lit(None).cast("double").alias("note"),
            F.lit(None).cast(NOTES_CRITERES).alias("notes_criteres"),
            present("body").alias("texte"),
            sans_.alias("points_positifs"), sans_.alias("points_negatifs"),
            F.struct(F.col("post_id").alias("fil_id"), F.col("titre"), F.lit(None).cast("long").alias("numero"),
                     F.lit(None).cast("long").alias("reponse_a")).cast(CONTEXTE).alias("contexte"),
            "_source", F.col("_batch_id").alias("_batch_id_collecte"),
        ))
    if not morceaux:
        return None
    return morceaux[0] if len(morceaux) == 1 else morceaux[0].unionByName(morceaux[1])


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
        "note", "notes_criteres", "texte", "points_positifs", "points_negatifs", "contexte",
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
    vav = lire_json(spark, url, "bronze/avis/villesavivre/communes.jsonl", COMMUNE_VILLESAVIVRE)
    if vav is not None:
        vav = (vav.withColumn("r", F.row_number().over(
            Window.partitionBy("insee_code").orderBy(F.col("_date_collecte").desc()))).filter("r = 1").drop("r"))
        morceaux.append(avis_villesavivre(vav))
    posts = lire_json(spark, url, "bronze/avis/reddit/posts.jsonl", POST_REDDIT)
    comms = lire_json(spark, url, "bronze/avis/reddit/commentaires.jsonl", COMMENTAIRE_REDDIT)
    reddit = avis_reddit(posts.dropDuplicates(["id"]) if posts is not None else None,
                         comms.dropDuplicates(["id"]) if comms is not None else None)
    if reddit is not None:
        morceaux.append(reddit)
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
