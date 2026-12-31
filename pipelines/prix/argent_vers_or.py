"""
Pipeline prix, étape 2 : argent -> or. Indicateurs du marché par zone (commune, département, région),
type de bien (Maison, Appartement, Tous) et année.

Entrée  : argent/dvf/ (Parquet), bronze/referentiel/communes.csv (commune -> département -> région)
Sortie  : or/indicateurs_prix/, or/indicateurs_marche/, or/densite_ventes/ (un CSV chacun : petits, téléchargés puis
          chargés dans PostgreSQL par db/ovh.py)

Vente retenue (même filtre que jobs/indicateurs_prix.py, qui importe ce module, et que db/check.py) :
vente de marché, un seul logement (Maison ou Appartement), prix/m² fiable entre 200 et 30 000 €/m².
Indicateurs : médiane, déciles 1 et 9, quartiles du prix au m² ; valeur et surface médianes ; nombre de ventes ;
médiane du prix au m² et nombre de ventes par nombre de pièces (t1 à t5, t5 = 5 pièces et plus).

indicateurs_marche (par zone et année) :
- ventes de logements : ventes de marché avec au moins un logement, ou en l'état futur d'achèvement sans type de bien
  (cas courant : DVF ne décrit pas un logement pas encore construit) ; neuf = celles en l'état futur d'achèvement ;
- locaux d'activité : ventes de marché d'un seul local, sans logement, entre 100 et 30 000 €/m². DVF réunit
  commerces, bureaux et industrie dans une même catégorie : ce n'est pas un prix des seuls commerces ;
- terrains à bâtir : ventes sans bâti, toutes parcelles « terrains à bâtir », entre 5 et 3 000 €/m².
densite_ventes : ventes de logements par maille de 0,02° (environ 2 km) et par année, pour la carte de chaleur.
Percentiles exacts (`percentile`, interpolation linéaire, comme percentile_cont en SQL).

Un seul fichier, sans import local : c'est la forme d'une action « Custom PySpark » d'OVHcloud Data Platform.
Local  : spark-submit pipelines/prix/argent_vers_or.py
OVH    : action Custom PySpark, entrée customfunc(event)
"""

import os
import time
from datetime import datetime, timezone

from pyspark.sql import functions as F

ETAPE = "argent_vers_or"
SOURCE = "dvf"
PRIX_M2_MIN, PRIX_M2_MAX = 200, 30_000
NIVEAUX = {"commune": "code_insee", "departement": "code_departement", "region": "code_region"}
# Ordre des colonnes du CSV = colonnes de la table indicateurs_prix (db/postgres/schema.sql)
COLONNES = ["niveau_geo", "code_geo", "type_local", "periode", "prix_m2_median", "nb_ventes",
            "prix_m2_d1", "prix_m2_q1", "prix_m2_q3", "prix_m2_d9", "valeur_mediane", "surface_mediane",
            "prix_m2_t1", "prix_m2_t2", "prix_m2_t3", "prix_m2_t4", "prix_m2_t5",
            "nb_t1", "nb_t2", "nb_t3", "nb_t4", "nb_t5", "_source", "_date_ingestion", "_batch_id"]
VEFA = "Vente en l'état futur d'achèvement"
NATURES_TERRAIN = ["Vente", "Vente terrain à bâtir"]  # la seconde est hors marché pour les logements
LOCAUX_M2_MIN, LOCAUX_M2_MAX = 100, 30_000
TERRAIN_M2_MIN, TERRAIN_M2_MAX = 5, 3_000
MAILLE_DEGRES = 0.02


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


def ventes_retenues(ventes):
    """`ventes` : une ligne par vente avec hors_marche, prix_m2_douteux, nb_logements, type_local, prix_m2,
    date_mutation, valeur_fonciere, surface_bati_m2, nb_pieces et le rattachement code_insee / code_departement / code_region."""
    return ventes.filter(
        ~F.col("hors_marche") & ~F.col("prix_m2_douteux")
        & (F.col("nb_logements") == 1)
        & F.col("type_local").isin("Maison", "Appartement")
        & F.col("prix_m2").between(PRIX_M2_MIN, PRIX_M2_MAX)
    ).select(
        "code_insee", "code_departement", "code_region", "type_local",
        F.year("date_mutation").alias("periode"),
        F.col("prix_m2").cast("double").alias("prix_m2"),
        F.col("valeur_fonciere").cast("double").alias("valeur_fonciere"),
        F.col("surface_bati_m2").cast("double").alias("surface_bati_m2"),
        F.when(F.col("nb_pieces") >= 1, F.least("nb_pieces", F.lit(5))).alias("pieces"),
    )


def agreger(ventes):
    """Indicateurs par (niveau_geo, code_geo, type_local, periode). Chaque vente compte pour son type et pour « Tous »."""
    ventes = ventes.withColumn("type_local", F.explode(F.array(F.col("type_local"), F.lit("Tous"))))
    resultats = None
    for niveau, colonne in NIVEAUX.items():
        r = (ventes.groupBy(F.col(colonne).alias("code_geo"), "type_local", "periode")
             .agg(F.expr("percentile(prix_m2, array(0.1, 0.25, 0.5, 0.75, 0.9))").alias("p"),
                  F.expr("percentile(valeur_fonciere, 0.5)").alias("valeur_mediane"),
                  F.expr("percentile(surface_bati_m2, 0.5)").alias("surface_mediane"),
                  F.count(F.lit(1)).cast("int").alias("nb_ventes"),
                  *[F.expr(f"percentile(CASE WHEN pieces = {t} THEN prix_m2 END, 0.5)").alias(f"prix_m2_t{t}")
                    for t in range(1, 6)],
                  *[F.count(F.when(F.col("pieces") == t, 1)).cast("int").alias(f"nb_t{t}") for t in range(1, 6)])
             .withColumn("niveau_geo", F.lit(niveau)))
        resultats = r if resultats is None else resultats.unionByName(r)
    return resultats.select(
        "niveau_geo", "code_geo", "type_local", "periode",
        F.col("p")[2].alias("prix_m2_median"), "nb_ventes",
        F.col("p")[0].alias("prix_m2_d1"), F.col("p")[1].alias("prix_m2_q1"),
        F.col("p")[3].alias("prix_m2_q3"), F.col("p")[4].alias("prix_m2_d9"),
        "valeur_mediane", "surface_mediane",
        *[f"prix_m2_t{t}" for t in range(1, 6)], *[f"nb_t{t}" for t in range(1, 6)],
    )


def ventes_marche(argent):
    """Ventes de logements, de locaux d'activité et de terrains à bâtir ; prix au m² NULL s'il n'est pas retenu."""
    valeur, marche = F.col("valeur_fonciere").cast("double"), ~F.col("hors_marche")
    prix_local = valeur / F.col("surface_locaux_m2").cast("double")
    prix_terrain = valeur / F.col("surface_terrain_m2").cast("double")
    vefa = F.col("nature_mutation") == VEFA
    v = argent.select(
        "code_insee", "code_departement", "code_region", F.year("date_mutation").alias("periode"),
        "longitude", "latitude", vefa.alias("neuf"),
        (marche & ((F.col("nb_logements") >= 1) | (vefa & F.col("type_local").isNull()))).alias("logement"),
        F.when(marche & (F.col("nb_logements") == 0) & (F.col("nb_locaux_activite") == 1)
               & (F.col("surface_locaux_m2") > 0) & prix_local.between(LOCAUX_M2_MIN, LOCAUX_M2_MAX),
               prix_local).alias("prix_local"),
        F.when(F.col("nature_mutation").isin(NATURES_TERRAIN) & F.col("terrain_a_batir")
               & (F.col("surface_terrain_m2") > 0) & prix_terrain.between(TERRAIN_M2_MIN, TERRAIN_M2_MAX),
               prix_terrain).alias("prix_terrain"))
    return v.filter(F.col("logement") | F.col("prix_local").isNotNull() | F.col("prix_terrain").isNotNull())


def agreger_marche(ventes):
    """Une ligne par (niveau_geo, code_geo, periode)."""
    resultats = None
    for niveau, colonne in NIVEAUX.items():
        r = ventes.groupBy(F.lit(niveau).alias("niveau_geo"), F.col(colonne).alias("code_geo"), "periode").agg(
            F.count(F.when(F.col("logement"), 1)).cast("int").alias("nb_ventes_logements"),
            F.count(F.when(F.col("logement") & F.col("neuf"), 1)).cast("int").alias("nb_ventes_neuf"),
            F.count("prix_local").cast("int").alias("nb_ventes_locaux"),
            F.expr("percentile(prix_local, 0.5)").alias("prix_m2_locaux"),
            F.count("prix_terrain").cast("int").alias("nb_ventes_terrains"),
            F.expr("percentile(prix_terrain, 0.5)").alias("prix_m2_terrains"))
        resultats = r if resultats is None else resultats.unionByName(r)
    return resultats


def densite(ventes):
    """Ventes de logements par maille ; lon et lat = centre de la maille. Ventes sans position ignorées."""
    centre = lambda c: F.round((F.floor(F.col(c) / MAILLE_DEGRES) + 0.5) * MAILLE_DEGRES, 2)  # noqa: E731
    return (ventes.filter(F.col("logement") & F.col("longitude").isNotNull() & F.col("latitude").isNotNull())
            .groupBy("periode", centre("longitude").alias("lon"), centre("latitude").alias("lat"))
            .agg(F.count(F.lit(1)).cast("int").alias("nb_ventes")))


def executer():
    t0 = time.time()
    spark, url = contexte(ETAPE)
    lot = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    communes = (spark.read.csv(url("bronze/referentiel/communes.csv"), header=True, inferSchema=False)
                .select("code_insee", "code_departement", "code_region").dropDuplicates(["code_insee"]))
    # Jointure interne : une vente sans commune, département ou région connus n'entre dans aucun indicateur
    argent = (spark.read.parquet(url("argent/dvf")).join(communes, "code_insee")
              .filter(F.col("code_departement").isNotNull() & F.col("code_region").isNotNull()))
    marche = ventes_marche(argent)
    for table, df in (("indicateurs_prix", agreger(ventes_retenues(argent)).select(*COLONNES[:-3])),
                      ("indicateurs_marche", agreger_marche(marche)), ("densite_ventes", densite(marche))):
        (df.withColumn("_source", F.lit(SOURCE))
         .withColumn("_date_ingestion", F.date_format(F.current_timestamp(), "yyyy-MM-dd'T'HH:mm:ssXXX"))
         .withColumn("_batch_id", F.lit(lot))
         .coalesce(1).write.mode("overwrite").option("header", True).csv(url(f"or/{table}")))
        journal(f"or/{table} écrit")
    for r in spark.read.csv(url("or/indicateurs_prix"), header=True).groupBy("niveau_geo").agg(
            F.count(F.lit(1)).alias("lignes")).orderBy("niveau_geo").collect():
        journal(f"{r.niveau_geo:12} {r.lignes} lignes")
    journal(f"lot {lot} écrit dans or/ ({time.time() - t0:.0f} s)")


def customfunc(event=None):
    """Point d'entrée d'une action Custom PySpark d'OVHcloud Data Platform."""
    executer()


if __name__ == "__main__":
    executer()
