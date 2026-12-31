"""
Pipeline socio-éco, étape 2 : argent -> or. Indicateurs socio-économiques par zone (commune, département, région).

Entrée  : argent/insee/ (Parquet, bronze_vers_argent.py), bronze/referentiel/communes.csv
Sortie  : or/indicateurs_socio_eco/ (un CSV : petit, chargé dans PostgreSQL par db/load_socio_eco.py si les
          contrôles passent)

Une cellule (CELLULES) = un jeu + les dimensions imposées ; toutes les autres dimensions doivent valoir « _T »
(total), sauf FREQ / TIME_PERIOD / UNIT_* (DIMENSIONS_NEUTRES). Une cellule qui sortirait plusieurs valeurs pour un
territoire arrête l'étape (erreur de définition, pas de donnée).

Indicateurs :
- effectifs : population, nb_actifs, nb_chomeurs, nb_residences_principales, nb_logements, nb_equipements ;
- parts et taux (recensement 2023) : part_moins_20, part_65_plus, taux_chomage (chômeurs / actifs de 15-64 ans,
  au sens du recensement), taux_activite (actifs / 15-64 ans), part_proprietaires, part_hlm (des résidences
  principales), part_vacants, part_res_secondaires (des logements), part_diplome_sup, part_sans_diplome (des
  15 ans ou plus non scolarisés) ;
- croissance_population : évolution annuelle moyenne de 2017 à 2023, communes actuelles (0,01 = +1 % par an) ;
  NULL pour une commune séparée depuis 2017 (statut INSEE W : compte aussi une autre commune, K : comptée dans une
  autre) : Troarn et Sannerville, par exemple. Leurs habitants restent dans les sommes des départements et régions ;
- équipements pour 1 000 habitants (BPE 2025) : total, commerces, santé et action sociale, enseignement ;
- revenus (Filosofi 2023) : niveau_vie_median, taux_pauvrete, tels que publiés par l'INSEE à chaque niveau
  (une médiane ne s'additionne pas) ; NULL sous secret statistique.

Seuils :
- commune de moins de SEUIL_POPULATION habitants : effectifs renseignés, parts et taux NULL (3 chômeurs sur 12
  actifs feraient 25 %) ;
- département / région : effectifs = somme des communes ; parts et taux NULL si moins de COUVERTURE_MIN des
  communes du référentiel ont des données (collecte partielle : un taux calculé sur un échantillon serait faux).

Un seul fichier, sans import local : c'est la forme d'une action « Custom PySpark » d'OVHcloud Data Platform.
Local  : spark-submit pipelines/socio_eco/argent_vers_or.py
OVH    : action Custom PySpark, entrée customfunc(event)
"""

import os
import time
from datetime import datetime, timezone

from pyspark.sql import functions as F

ETAPE = "socio_eco_argent_vers_or"
SEUIL_POPULATION = 200
COUVERTURE_MIN = 0.99
ANNEES_CROISSANCE = 2023 - 2017
DIMENSIONS_NEUTRES = ["FREQ", "TIME_PERIOD", "UNIT_MEASURE", "UNIT_MULT"]

# cellule -> (jeu, dimensions imposées)
LOG = {"RP_MEASURE": "DWELLINGS"}
CELLULES = {
    "population": ("DS_RP_POPULATION_PRINC", {"RP_MEASURE": "POP", "AGE": "_T"}),
    "population_2017": ("DS_RP_POPULATION_2017", {"RP_MEASURE": "POP", "AGE": "_T"}),
    "pop_moins_20": ("DS_RP_POPULATION_PRINC", {"RP_MEASURE": "POP", "AGE": "Y_LT20"}),
    "pop_65_plus": ("DS_RP_POPULATION_PRINC", {"RP_MEASURE": "POP", "AGE": "Y_GE65"}),
    "pop_15_64": ("DS_RP_EMPLOI_LR_PRINC", {"RP_MEASURE": "POP", "AGE": "Y15T64", "EMPSTA_ENQ": "_T"}),
    "nb_actifs": ("DS_RP_EMPLOI_LR_PRINC", {"RP_MEASURE": "POP", "AGE": "Y15T64", "EMPSTA_ENQ": "1T2"}),
    "nb_chomeurs": ("DS_RP_EMPLOI_LR_PRINC", {"RP_MEASURE": "POP", "AGE": "Y15T64", "EMPSTA_ENQ": "2"}),
    "nb_logements": ("DS_RP_LOGEMENT_PRINC", {**LOG, "OCS": "_T"}),
    "nb_residences_principales": ("DS_RP_LOGEMENT_PRINC", {**LOG, "OCS": "DW_MAIN"}),
    "nb_proprietaires": ("DS_RP_LOGEMENT_PRINC", {**LOG, "OCS": "DW_MAIN", "TSH": "100"}),
    "nb_hlm": ("DS_RP_LOGEMENT_PRINC", {**LOG, "OCS": "DW_MAIN", "TSH": "221"}),
    "nb_vacants": ("DS_RP_LOGEMENT_PRINC", {**LOG, "OCS": "DW_VAC"}),
    "nb_res_secondaires": ("DS_RP_LOGEMENT_PRINC", {**LOG, "OCS": "DW_SEC_DW_OCC"}),
    "pop_15_non_scol": ("DS_RP_DIPLOMES_PRINC", {"RP_MEASURE": "POP", "AGE": "Y_GE15", "EDUC": "_T"}),
    "nb_diplome_sup": ("DS_RP_DIPLOMES_PRINC", {"RP_MEASURE": "POP", "AGE": "Y_GE15", "EDUC": "500T702_RP"}),
    "nb_sans_diplome": ("DS_RP_DIPLOMES_PRINC", {"RP_MEASURE": "POP", "AGE": "Y_GE15", "EDUC": "001T100_RP"}),
    # BPE : le total d'un domaine est la ligne sous-domaine = type = « _T » (les sous-totaux ne s'additionnent pas)
    "nb_equipements": ("DS_BPE", {"BPE_MEASURE": "FACILITIES", "FACILITY_DOM": "_T"}),
    "nb_equip_commerces": ("DS_BPE", {"BPE_MEASURE": "FACILITIES", "FACILITY_DOM": "B"}),
    "nb_equip_sante": ("DS_BPE", {"BPE_MEASURE": "FACILITIES", "FACILITY_DOM": "D"}),
    "nb_equip_enseignement": ("DS_BPE", {"BPE_MEASURE": "FACILITIES", "FACILITY_DOM": "C"}),
    "niveau_vie_median": ("DS_FILOSOFI_CC", {"FILOSOFI_MEASURE": "MED_SL"}),
    "taux_pauvrete": ("DS_FILOSOFI_CC", {"FILOSOFI_MEASURE": "PR_MD60"}),
}
FILOSOFI = ["niveau_vie_median", "taux_pauvrete"]
EQUIPEMENTS = ["nb_equipements", "nb_equip_commerces", "nb_equip_sante", "nb_equip_enseignement"]
EFFECTIFS = [c for c in CELLULES if c not in FILOSOFI]
# indicateur -> (numérateur, dénominateur, multiplicateur)
TAUX = {
    "part_moins_20": ("pop_moins_20", "population", 1),
    "part_65_plus": ("pop_65_plus", "population", 1),
    "taux_chomage": ("nb_chomeurs", "nb_actifs", 1),
    "taux_activite": ("nb_actifs", "pop_15_64", 1),
    "part_proprietaires": ("nb_proprietaires", "nb_residences_principales", 1),
    "part_hlm": ("nb_hlm", "nb_residences_principales", 1),
    "part_vacants": ("nb_vacants", "nb_logements", 1),
    "part_res_secondaires": ("nb_res_secondaires", "nb_logements", 1),
    "part_diplome_sup": ("nb_diplome_sup", "pop_15_non_scol", 1),
    "part_sans_diplome": ("nb_sans_diplome", "pop_15_non_scol", 1),
    "equip_1000hab": ("nb_equipements", "population", 1000),
    "equip_commerces_1000hab": ("nb_equip_commerces", "population", 1000),
    "equip_sante_1000hab": ("nb_equip_sante", "population", 1000),
    "equip_enseignement_1000hab": ("nb_equip_enseignement", "population", 1000),
}
SORTIE_EFFECTIFS = ["population", "nb_actifs", "nb_chomeurs", "nb_residences_principales", "nb_logements",
                    "nb_equipements"]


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


def arrondissement(c):
    """Arrondissements municipaux de Paris, Lyon, Marseille : dans le référentiel (DVF), pas des communes INSEE."""
    c = F.col(c)
    return (c.between("75101", "75120") | c.between("69381", "69389") | c.between("13201", "13216"))


def condition(jeu, imposees):
    """Observation du jeu, dimensions imposées respectées, toutes les autres (hors neutres) à « _T »."""
    c = F.col("jeu") == jeu
    for k, v in imposees.items():
        c = c & (F.col("dimensions")[k] == v)
    exclues = set(imposees) | set(DIMENSIONS_NEUTRES)
    autres = F.map_filter("dimensions", lambda k, v: ~k.isin(*exclues) & (v != "_T"))
    return c & (F.size(autres) == 0)


def cellules(argent):
    """Une ligne par (niveau_geo, code_geo, cellule) ; arrête l'étape si une cellule n'est pas unique."""
    nom = F.lit(None).cast("string")
    for c, (jeu, imposees) in CELLULES.items():
        nom = F.when(condition(jeu, imposees), F.lit(c)).otherwise(nom)
    x = argent.filter(~F.col("hors_referentiel")).withColumn("cellule", nom).filter(F.col("cellule").isNotNull())
    g = x.groupBy("niveau_geo", "code_geo", "code_departement", "code_region", "cellule").agg(
        F.count(F.lit(1)).alias("n"), F.first("valeur", ignorenulls=True).alias("valeur"))
    doublons = g.filter("n > 1").limit(5).collect()
    if doublons:
        raise RuntimeError(f"cellules non uniques (définition à corriger) : {[r.asDict() for r in doublons]}")
    return g.drop("n")


def larges(g):
    return (g.groupBy("niveau_geo", "code_geo", "code_departement", "code_region")
            .pivot("cellule", list(CELLULES)).agg(F.first("valeur")))


def taux(df, fiable):
    croissance = F.pow(F.col("population") / F.col("base_croissance"), F.lit(1 / ANNEES_CROISSANCE)) - 1
    return [F.when(fiable & (F.col("base_croissance") > 0), F.round(croissance, 5)).alias("croissance_population")] + [F.when(fiable & (F.col(d) > 0), F.round(F.col(n) / F.col(d) * m, 4)).alias(t)
            for t, (n, d, m) in TAUX.items()]


def indicateurs(spark, url, argent):
    communes_ref = (spark.read.csv(url("bronze/referentiel/communes.csv"), header=True, inferSchema=False)
                    .filter(~arrondissement("code_insee")))
    w = larges(cellules(argent))
    com = w.filter(F.col("niveau_geo") == "commune")
    # BPE : une commune présente dans la BPE sans un domaine n'a aucun équipement de ce domaine
    com = com.select(*[F.when(F.col("nb_equipements").isNotNull() & F.col(c).isNull(), F.lit(0.0))
                       .otherwise(F.col(c)).alias(c) if c in EQUIPEMENTS[1:] else F.col(c) for c in com.columns])
    separees = (argent.filter((F.col("jeu") == "DS_RP_POPULATION_2017") & F.col("statut").isin("W", "K"))
                .select("code_geo", F.lit(True).alias("separee")))
    com = (com.join(separees, "code_geo", "left")
           .withColumn("base_croissance", F.when(F.col("separee").isNull(), F.col("population_2017"))).drop("separee"))
    com = com.withColumn("nb_communes", F.lit(1)).withColumn("couverture", F.lit(1.0))
    sorties = [com.select("*", *taux(com, F.col("population") >= SEUIL_POPULATION))]

    filosofi_supra = w.filter(F.col("niveau_geo") != "commune").select("niveau_geo", "code_geo", *FILOSOFI)
    for niveau, cle in [("departement", "code_departement"), ("region", "code_region")]:
        ref = communes_ref.groupBy(F.col(cle).alias("code_geo")).agg(F.count(F.lit(1)).alias("nb_ref"))
        a = (com.filter(F.col("population").isNotNull()).groupBy(F.col(cle).alias("code_geo"))
             .agg(*[F.sum(c).alias(c) for c in EFFECTIFS], F.count(F.lit(1)).alias("nb_communes"))
             .join(ref, "code_geo", "left")
             .withColumn("couverture", F.round(F.col("nb_communes") / F.col("nb_ref"), 4)).drop("nb_ref")
             .withColumn("niveau_geo", F.lit(niveau)).withColumn("base_croissance", F.col("population_2017"))
             .join(filosofi_supra.filter(F.col("niveau_geo") == niveau).drop("niveau_geo"), "code_geo", "left"))
        sorties.append(a.select("*", *taux(a, F.col("couverture") >= COUVERTURE_MIN)))

    colonnes = (["niveau_geo", "code_geo", "nb_communes", "couverture"] + SORTIE_EFFECTIFS
                + ["croissance_population"] + list(TAUX)
                + FILOSOFI)
    res = sorties[0].select(*colonnes)
    for s in sorties[1:]:
        res = res.unionByName(s.select(*colonnes))
    return res


def executer():
    t0 = time.time()
    spark, url = contexte(ETAPE)
    lot = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    argent = spark.read.parquet(url("argent/insee"))
    annees = {r.jeu: r.a for r in argent.groupBy("jeu").agg(F.max(F.col("dimensions")["TIME_PERIOD"]).alias("a")).collect()}
    ind = (indicateurs(spark, url, argent)
           .withColumn("annee_recensement", F.lit(annees.get("DS_RP_POPULATION_PRINC")).cast("int"))
           .withColumn("annee_filosofi", F.lit(annees.get("DS_FILOSOFI_CC")).cast("int"))
           .withColumn("annee_bpe", F.lit(annees.get("DS_BPE")).cast("int"))
           .withColumn("_source", F.lit("insee-melodi"))
           .withColumn("_date_ingestion", F.current_timestamp())
           .withColumn("_batch_id", F.lit(lot)))
    ind.coalesce(1).write.mode("overwrite").option("header", True).csv(url("or/indicateurs_socio_eco"))
    relu = spark.read.csv(url("or/indicateurs_socio_eco"), header=True, inferSchema=True)
    for r in relu.groupBy("niveau_geo").agg(
            F.count(F.lit(1)).alias("zones"), F.sum("population").alias("pop"),
            F.sum(F.col("taux_chomage").isNotNull().cast("int")).alias("avec_taux"),
            F.sum(F.col("niveau_vie_median").isNotNull().cast("int")).alias("avec_revenu")).orderBy("niveau_geo").collect():
        journal(f"{r.niveau_geo} : {r.zones} zones, population {r.pop:,.0f}, {r.avec_taux} avec taux, "
                f"{r.avec_revenu} avec niveau de vie")
    journal(f"lot {lot} écrit dans or/indicateurs_socio_eco ({time.time() - t0:.0f} s)")


def customfunc(event=None):
    """Point d'entrée d'une action Custom PySpark d'OVHcloud Data Platform."""
    executer()


if __name__ == "__main__":
    executer()
