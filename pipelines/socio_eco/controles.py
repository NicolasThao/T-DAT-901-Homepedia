"""
Pipeline socio-éco, étape 3 : contrôles PASS/FAIL des couches argent et or. Échoue (exception) si un contrôle échoue :
le workflow s'arrête en erreur et db/load_socio_eco.py refuse de charger un lot or non validé.

Entrée  : argent/insee/, or/indicateurs_socio_eco/, bronze/referentiel/communes.csv
Sortie  : or/controles_socio_eco/ (un CSV : controle, ok, detail, _batch_id = lot or contrôlé)

Seuils fixés avant de regarder les résultats :
- au moins 99 % des communes du référentiel avec une population (une collecte sur échantillon échoue ici : c'est
  voulu, elle ne doit pas être chargée) ; chaque jeu couvre au moins 99 % des communes qui ont une population ;
- au plus 1 % d'observations communales hors référentiel ;
- population de la France entre 66 et 70 millions (double compte, ex. Paris et ses arrondissements, ou trou) ;
- croissance annuelle 2017-2023 : entre 0 et 1 % pour la France ; NULL pour les communes séparées depuis 2017 ; plus de
  10 % par an en plus ou en moins pour au plus 1 commune sur 1 000 parmi celles d'au moins 2 000 habitants (seuil de
  0 commune au départ, relevé le 31/12/2026 : Bezannes, 2 121 à 5 039 habitants à périmètre constant, est un cas réel) ;
- corrélation de Spearman >= 0,4 entre niveau de vie médian et part de diplômés du supérieur des communes (0,71
  mesuré sur l'échantillon du 03/12/2026) : sinon les mesures sont mal appariées.

Un seul fichier, sans import local : c'est la forme d'une action « Custom PySpark » d'OVHcloud Data Platform.
Local  : spark-submit pipelines/socio_eco/controles.py
OVH    : action Custom PySpark, entrée customfunc(event)
"""

import os

from pyspark.sql import Window
from pyspark.sql import functions as F

ETAPE = "socio_eco_controles"
JEUX = ["DS_FILOSOFI_CC", "DS_RP_POPULATION_PRINC", "DS_RP_EMPLOI_LR_PRINC", "DS_RP_LOGEMENT_PRINC",
        "DS_RP_DIPLOMES_PRINC", "DS_BPE", "DS_RP_POPULATION_2017"]
COUVERTURE_MIN = 0.99
PART_MAX_HORS_REFERENTIEL = 0.01
POPULATION_FRANCE = (66e6, 70e6)
SPEARMAN_MIN = 0.4
SEUIL_POPULATION = 200  # même valeur que argent_vers_or.py
CROISSANCE_FRANCE = (0, 0.01)  # par an
CROISSANCE_MAX, PART_MAX_CROISSANCE = 0.10, 0.001  # par an ; communes d'au moins 2 000 habitants
NIVEAU_VIE = (8000, 100000)  # euros par an
NEGATIVES_PAR_DEFINITION = ["S_DIR_TAX_DI"]  # Filosofi : impôts directs, retranchés du revenu disponible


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


def controles_argent(spark, url):
    a = spark.read.parquet(url("argent/insee"))
    cle = F.to_json(F.map_from_entries(F.array_sort(F.map_entries("dimensions"))))
    r = a.agg(
        F.count(F.lit(1)).alias("n"), F.countDistinct("_batch_id").alias("lots"),
        F.countDistinct("jeu", "niveau_geo", "code_geo", cle).alias("uniques"),
        F.sum(((F.col("niveau_geo") == "commune") & F.col("hors_referentiel")).cast("int")).alias("hors_ref"),
        F.sum((F.col("niveau_geo") == "commune").cast("int")).alias("n_com"),
        F.sum(((F.col("valeur") < 0) & ~F.coalesce(F.col("dimensions")["FILOSOFI_MEASURE"], F.lit(""))
               .isin(*NEGATIVES_PAR_DEFINITION)).cast("int")).alias("negatives"),
        F.sum(F.col("niveau_geo").isNull().cast("int")).alias("sans_niveau"),
    ).first()
    jeux = sorted(x.jeu for x in a.select("jeu").distinct().collect())
    part_hors = r.hors_ref / r.n_com if r.n_com else 1
    return [
        ("argent : un seul lot", r.lots == 1, f"{r.lots} lots"),
        (f"argent : les {len(JEUX)} jeux présents", set(JEUX) <= set(jeux), f"{jeux}"),
        ("argent : observation unique (jeu, territoire, dimensions)", r.uniques == r.n, f"{r.uniques} / {r.n}"),
        ("argent : niveau géographique reconnu", r.sans_niveau == 0, f"{r.sans_niveau} sans niveau"),
        (f"argent : au plus {PART_MAX_HORS_REFERENTIEL:.0%} d'observations communales hors référentiel",
         part_hors <= PART_MAX_HORS_REFERENTIEL, f"{r.hors_ref} ({part_hors:.2%})"),
        (f"argent : valeurs positives ou nulles (hors {NEGATIVES_PAR_DEFINITION})", r.negatives == 0, f"{r.negatives} négatives"),
    ]


def controles_couverture(spark, url):
    ind = spark.read.csv(url("or/indicateurs_socio_eco"), header=True, inferSchema=True)
    a = spark.read.parquet(url("argent/insee")).filter((F.col("niveau_geo") == "commune") & ~F.col("hors_referentiel"))
    n_ref = (spark.read.csv(url("bronze/referentiel/communes.csv"), header=True)
             .filter(~arrondissement("code_insee")).count())
    com = ind.filter((F.col("niveau_geo") == "commune") & F.col("population").isNotNull()).select("code_geo")
    n_pop = com.count()
    res = [(f"couverture : au moins {COUVERTURE_MIN:.0%} des communes du référentiel avec une population",
            n_ref > 0 and n_pop / n_ref >= COUVERTURE_MIN, f"{n_pop}/{n_ref} ({n_pop / n_ref:.1%})")]
    par_jeu = {r.jeu: r.n for r in a.join(com.withColumnRenamed("code_geo", "code_insee"), "code_insee", "left_semi")
               .groupBy("jeu").agg(F.countDistinct("code_insee").alias("n")).collect()}
    for jeu in JEUX:
        n = par_jeu.get(jeu, 0)
        res.append((f"couverture : {jeu} pour au moins {COUVERTURE_MIN:.0%} de ces communes",
                    n_pop > 0 and n / n_pop >= COUVERTURE_MIN, f"{n}/{n_pop}"))
    return res


def controles_or(spark, url):
    ind = spark.read.csv(url("or/indicateurs_socio_eco"), header=True, inferSchema=True)
    lots = [r._batch_id for r in ind.select("_batch_id").distinct().collect()]
    pop = {r.niveau_geo: r.p for r in ind.groupBy("niveau_geo").agg(F.sum("population").alias("p")).collect()}
    parts = [c for c in ind.columns if c.startswith(("part_", "taux_chomage", "taux_activite"))]
    hors_parts = ind.filter(F.greatest(*[F.coalesce(F.col(c), F.lit(0)) for c in parts]) > 1).count()
    eq = [c for c in ind.columns if c.startswith("equip_")]
    hors_eq = ind.filter(F.least(*[F.coalesce(F.col(c), F.lit(0)) for c in eq]) < 0).count()
    hors_nv = ind.filter(~F.col("niveau_vie_median").between(*NIVEAU_VIE)).count()
    hors_pauv = ind.filter(~F.col("taux_pauvrete").between(0, 100)).count()
    sous_seuil = ind.filter((F.col("niveau_geo") == "commune") & (F.col("population") < SEUIL_POPULATION)
                            & F.col("taux_chomage").isNotNull()).count()
    com = ind.filter((F.col("niveau_geo") == "commune") & F.col("niveau_vie_median").isNotNull()
                     & F.col("part_diplome_sup").isNotNull())
    rang = lambda c: F.percent_rank().over(Window.orderBy(c))  # noqa: E731
    rho = (com.select(rang("niveau_vie_median").alias("a"), rang("part_diplome_sup").alias("b"))
           .agg(F.corr("a", "b")).first()[0])
    p_fr = pop.get("commune") or 0
    # France recalculée depuis l'argent : la population de 2017 n'est pas dans l'or
    a_2017 = spark.read.parquet(url("argent/insee")).filter(
        (F.col("jeu") == "DS_RP_POPULATION_2017") & (F.col("niveau_geo") == "commune") & ~F.col("hors_referentiel"))
    p_2017 = a_2017.agg(F.sum("valeur")).first()[0] or 0
    separees = a_2017.filter(F.col("statut").isin("W", "K")).select("code_geo")
    n_separees = separees.count()
    separees_avec = (ind.filter((F.col("niveau_geo") == "commune") & F.col("croissance_population").isNotNull())
                     .join(separees, "code_geo", "left_semi").count())
    croissance = (p_fr / p_2017) ** (1 / 6) - 1 if p_2017 else None
    grandes = ind.filter((F.col("niveau_geo") == "commune") & (F.col("population") >= 2000)
                         & F.col("croissance_population").isNotNull())
    n_grandes, hors_croissance = grandes.count(), grandes.filter(F.abs("croissance_population") > CROISSANCE_MAX).count()
    return lots, [
        ("or : un seul lot", len(lots) == 1, ", ".join(map(str, lots))),
        ("or : même population aux trois échelles", pop.get("commune") == pop.get("departement") == pop.get("region"),
         f"{pop}"),
        (f"or : population de la France entre {POPULATION_FRANCE[0] / 1e6:.0f} et {POPULATION_FRANCE[1] / 1e6:.0f} M",
         POPULATION_FRANCE[0] <= p_fr <= POPULATION_FRANCE[1], f"{p_fr:,.0f}"),
        ("or : croissance annuelle 2017-2023 de la France plausible",
         croissance is not None and CROISSANCE_FRANCE[0] <= croissance <= CROISSANCE_FRANCE[1],
         f"{croissance:.3%} par an" if croissance is not None else "n/a"),
        ("or : pas de croissance pour les communes séparées depuis 2017", n_separees > 0 and separees_avec == 0,
         f"{n_separees} communes, {separees_avec} avec une croissance"),
        (f"or : croissance sous {CROISSANCE_MAX:.0%} par an, sauf 1 commune de 2 000 habitants sur 1 000",
         n_grandes > 0 and hors_croissance <= PART_MAX_CROISSANCE * n_grandes, f"{hors_croissance} / {n_grandes}"),
        ("or : parts et taux entre 0 et 1", hors_parts == 0, f"{hors_parts} zones hors bornes"),
        ("or : équipements positifs", hors_eq == 0, f"{hors_eq} zones"),
        (f"or : niveau de vie médian entre {NIVEAU_VIE[0]} et {NIVEAU_VIE[1]} €", hors_nv == 0, f"{hors_nv} zones"),
        ("or : taux de pauvreté entre 0 et 100 %", hors_pauv == 0, f"{hors_pauv} zones"),
        (f"or : aucun taux sous {SEUIL_POPULATION} habitants", sous_seuil == 0, f"{sous_seuil} communes"),
        (f"or : niveau de vie corrélé aux diplômés du supérieur (Spearman >= {SPEARMAN_MIN})",
         rho is not None and rho >= SPEARMAN_MIN, f"rho = {rho:.3f} sur {com.count()} communes" if rho else "n/a"),
    ]


def executer():
    spark, url = contexte(ETAPE)
    resultats = controles_argent(spark, url) + controles_couverture(spark, url)
    lots, resultats_or = controles_or(spark, url)
    resultats += resultats_or
    for nom, ok, detail in resultats:
        journal(f"{'PASS' if ok else 'FAIL'}  {nom}  ({detail})")
    lot = lots[0] if len(lots) == 1 else "incoherent"
    rapport = spark.createDataFrame([(nom, bool(ok), str(detail), lot) for nom, ok, detail in resultats],
                                    "controle string, ok boolean, detail string, _batch_id string")
    rapport.coalesce(1).write.mode("overwrite").option("header", True).csv(url("or/controles_socio_eco"))
    echecs = [nom for nom, ok, _ in resultats if not ok]
    journal(f"{'FAIL' if echecs else 'PASS'} — {len(resultats) - len(echecs)}/{len(resultats)} contrôles OK (lot or {lot})")
    if echecs:
        raise RuntimeError(f"{len(echecs)} contrôle(s) en échec : {'; '.join(echecs)}")


def customfunc(event=None):
    """Point d'entrée d'une action Custom PySpark d'OVHcloud Data Platform."""
    executer()


if __name__ == "__main__":
    executer()
