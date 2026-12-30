"""
Pipeline avis, étape 3 : contrôles PASS/FAIL des couches argent, NLP et or. Échoue (exception) si un contrôle échoue :
le workflow s'arrête en erreur et db/load_avis.py refuse de charger un lot or non validé.

Entrée  : argent/avis/, argent/avis_nlp/, argent/avis_nlp_validation.json, or/indicateurs_avis/
Sortie  : or/controles_avis/ (un CSV : controle, ok, detail, _batch_id = lot or contrôlé)

Seuils fixés avant de regarder les résultats :
- au plus 5 % d'avis non rattachés à un territoire ;
- au moins 99 % des avis analysables passés par l'étape NLP ;
- corrélation de Spearman >= 0,4 entre le sentiment calculé et la note donnée par l'habitant (sinon le modèle ne
  mesure pas ce qu'on affiche).

Un seul fichier, sans import local : c'est la forme d'une action « Custom PySpark » d'OVHcloud Data Platform.
Local  : spark-submit pipelines/avis/controles.py
OVH    : action Custom PySpark, entrée customfunc(event)
"""

import os

from pyspark.sql import Window
from pyspark.sql import functions as F

ETAPE = "avis_controles"
PART_MAX_NON_RATTACHES = 0.05
COUVERTURE_NLP_MIN = 0.99
SPEARMAN_MIN = 0.4
SEUIL_AVIS = 5  # même valeur que argent_vers_or.py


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


def controles_argent(spark, url):
    a = spark.read.parquet(url("argent/avis"))
    r = a.agg(
        F.count(F.lit(1)).alias("n"), F.countDistinct("_id").alias("ids"), F.countDistinct("_batch_id").alias("lots"),
        F.sum(F.col("niveau_geo").isNull().cast("int")).alias("non_rattaches"),
        F.sum((F.col("texte_vide").isNull() | F.col("doublon").isNull()).cast("int")).alias("sans_marque"),
        F.sum((F.col("date_publication").isNull() | (F.col("date_publication") < F.lit("2000-01-01").cast("date"))
               | (F.col("date_publication") > F.current_date())).cast("int")).alias("dates_hors"),
        F.sum((F.col("note").isNotNull() & ~F.col("note").between(1, 5)).cast("int")).alias("notes_hors"),
        F.sum(((F.col("niveau_geo") == "commune") & F.col("code_departement").isNull()).cast("int")).alias("communes_sans_dep"),
        F.sum((F.col("auteur_hash").isNotNull() & (F.length("auteur_hash") != 64)).cast("int")).alias("hash_hors"),
    ).first()
    sources = sorted(x.source for x in a.select("source").distinct().collect())
    part = r.non_rattaches / r.n if r.n else 1
    return [
        ("argent : avis présents", r.n > 0, f"{r.n} avis, sources {sources}"),
        ("argent : un seul lot", r.lots == 1, f"{r.lots} lots"),
        ("argent : _id unique", r.ids == r.n, f"{r.ids} ids / {r.n} lignes"),
        ("argent : marques texte_vide et doublon renseignées", r.sans_marque == 0, f"{r.sans_marque} sans marque"),
        (f"argent : au plus {PART_MAX_NON_RATTACHES:.0%} d'avis non rattachés", part <= PART_MAX_NON_RATTACHES,
         f"{r.non_rattaches} ({part:.1%})"),
        ("argent : avis de commune avec département (référentiel)", r.communes_sans_dep == 0, f"{r.communes_sans_dep}"),
        ("argent : dates entre 2000 et aujourd'hui", r.dates_hors == 0, f"{r.dates_hors} hors bornes"),
        ("argent : notes des habitants entre 1 et 5", r.notes_hors == 0, f"{r.notes_hors} hors bornes"),
        ("argent : pseudonymes hachés (SHA-256)", r.hash_hors == 0, f"{r.hash_hors} empreintes invalides"),
    ]


def controles_nlp(spark, url):
    a = spark.read.parquet(url("argent/avis")).filter(~F.col("texte_vide") & ~F.col("doublon"))
    nlp = (spark.read.parquet(url("argent/avis_nlp"))
           .withColumn("r", F.row_number().over(Window.partitionBy("_id").orderBy(F.col("_date_analyse").desc())))
           .filter("r = 1"))
    n_a = a.count()
    hors = nlp.filter(F.col("sentiment_note").isNotNull() & ~F.col("sentiment_note").between(1, 5)).count()
    lot_argent = [r._batch_id for r in a.select("_batch_id").distinct().collect()]
    v = spark.read.option("multiLine", True).json(url("argent/avis_nlp_validation.json")).first()
    v = v.asDict() if v is not None else {}
    rho = v.get("spearman_sentiment_note")
    # Compté par l'étape NLP : dernière analyse faite sur le texte, les règles et le modèle courants. Compter les _id
    # présents laisserait passer des résultats périmés (ancien modèle, réanalyse en échec).
    couverts = v.get("avis_a_jour") or 0
    couverture = couverts / n_a if n_a else 0
    return [
        ("nlp : validation calculée sur le lot argent courant", [v.get("_batch_id")] == lot_argent,
         f"validation {v.get('_batch_id')}, argent {lot_argent}"),
        (f"nlp : au moins {COUVERTURE_NLP_MIN:.0%} des avis analysables analysés et à jour", couverture >= COUVERTURE_NLP_MIN,
         f"{couverts}/{n_a} ({couverture:.1%})"),
        ("nlp : sentiment entre 1 et 5 étoiles", hors == 0, f"{hors} hors bornes"),
        (f"nlp : sentiment corrélé aux notes des habitants (Spearman >= {SPEARMAN_MIN})",
         rho is not None and rho >= SPEARMAN_MIN,
         f"rho = {rho} sur {v.get('avis_notes_compares', 0)} avis notés"),
    ]


def controles_or(spark, url):
    ind = spark.read.csv(url("or/indicateurs_avis"), header=True, inferSchema=True)
    lots = [r._batch_id for r in ind.select("_batch_id").distinct().collect()]
    tot = {r.niveau_geo: r.n for r in ind.groupBy("niveau_geo").agg(F.sum("nb_avis").alias("n")).collect()}
    parts = [c for c in ind.columns if c.startswith("part_")]
    sentiments = [c for c in ind.columns if c.startswith("sentiment_")]
    hors_parts = ind.filter(F.greatest(*[F.coalesce(F.col(c), F.lit(0)) for c in parts]) > 1).count()
    hors_sent = ind.filter(
        (F.greatest(*[F.coalesce(F.col(c), F.lit(3)) for c in sentiments]) > 5)
        | (F.least(*[F.coalesce(F.col(c), F.lit(3)) for c in sentiments]) < 1)).count()
    score_sous_seuil = ind.filter(F.col("sentiment_moyen").isNotNull() & (F.col("nb_avis_analyses") < SEUIL_AVIS)).count()
    return lots, [
        ("or : un seul lot", len(lots) == 1, ", ".join(map(str, lots))),
        ("or : mêmes avis aux échelles commune et département", tot.get("commune") == tot.get("departement"),
         f"commune {tot.get('commune')}, département {tot.get('departement')}"),
        ("or : la région compte au moins les avis du département",
         (tot.get("region") or 0) >= (tot.get("departement") or 0), f"région {tot.get('region')}"),
        ("or : parts entre 0 et 1", hors_parts == 0, f"{hors_parts} zones hors bornes"),
        ("or : sentiments entre 1 et 5", hors_sent == 0, f"{hors_sent} zones hors bornes"),
        (f"or : aucun score sous {SEUIL_AVIS} avis analysés", score_sous_seuil == 0, f"{score_sous_seuil} zones"),
    ]


def executer():
    spark, url = contexte(ETAPE)
    resultats = controles_argent(spark, url) + controles_nlp(spark, url)
    lots, resultats_or = controles_or(spark, url)
    resultats += resultats_or
    for nom, ok, detail in resultats:
        journal(f"{'PASS' if ok else 'FAIL'}  {nom}  ({detail})")
    lot = lots[0] if len(lots) == 1 else "incoherent"
    rapport = spark.createDataFrame([(nom, bool(ok), str(detail), lot) for nom, ok, detail in resultats],
                                    "controle string, ok boolean, detail string, _batch_id string")
    rapport.coalesce(1).write.mode("overwrite").option("header", True).csv(url("or/controles_avis"))
    echecs = [nom for nom, ok, _ in resultats if not ok]
    journal(f"{'FAIL' if echecs else 'PASS'} — {len(resultats) - len(echecs)}/{len(resultats)} contrôles OK (lot or {lot})")
    if echecs:
        raise RuntimeError(f"{len(echecs)} contrôle(s) en échec : {'; '.join(echecs)}")


def customfunc(event=None):
    """Point d'entrée d'une action Custom PySpark d'OVHcloud Data Platform."""
    executer()


if __name__ == "__main__":
    executer()
