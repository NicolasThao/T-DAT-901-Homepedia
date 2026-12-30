"""
Pipeline avis, étape sentiment sur OVHcloud : argent/avis -> argent/avis_nlp (langue, sentiment, thèmes de chaque avis).

Remplace nlp.py (PyTorch, local) dans le workflow OVH, avec le même schéma de sortie (ADR-053) :
- langue et thèmes : mêmes règles que nlp.py, bloc recopié (une action OVH ne peut pas importer un autre fichier) ;
- sentiment (textes en français) : note de 1 à 5 par clef-flash, modèle de décision d'OVHcloud AI Endpoints. Il rend
  la probabilité de chaque niveau : sentiment_note = espérance, sentiment = niveau le plus probable,
  sentiment_confiance = sa probabilité, comme nlp.py.

Choix du modèle (banc_sentiment.py, 2026-12-30) : le moins cher qui tienne. clef-flash : 0,03255 €/M jetons en entrée,
rien en sortie, Spearman 0,859 sur 600 avis notés (gpt-oss-20b 0,846, plus cher). Olala-v1.0-mini-7A1B est gratuit mais
écarté : avec réflexion il boucle sans fin sur environ 5 % des avis Reddit, sans réflexion son Spearman tombe à 0,687.

Entrée  : argent/avis/, config/ai_endpoints_key.txt (clé AI Endpoints : hors Git, jamais dans une variable d'action)
Sortie  : argent/avis_nlp/ (Parquet, un ajout par paquet), argent/avis_nlp_validation.json (dossier Spark)

Incrémental : un avis déjà analysé avec le même texte, les mêmes règles et le même modèle n'est pas renvoyé. Chaque
paquet est écrit dès qu'il est fini : une étape interrompue (délai, panne) reprend où elle en était. Un avis dont
l'appel échoue n'est pas écrit : il sera repris au lancement suivant, et controles.py exige 99 % d'avis analysés.

Un seul fichier, sans import local : c'est la forme d'une action « Custom PySpark » d'OVHcloud Data Platform.
Local  : spark-submit pipelines/avis/sentiment.py   (clé dans la variable d'environnement OVH_AI_ENDPOINTS_KEY)
OVH    : action Custom PySpark, entrée customfunc(event)
"""

import hashlib
import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from pyspark.sql import functions as F

ETAPE = "avis_sentiment"
MODELE = "clef-flash"
URL_API = "https://oai.endpoints.kepler.ai.cloud.ovh.net/api/v1/systemone"
FICHIER_CLE = "config/ai_endpoints_key.txt"
MAX_CARACTERES = 2000  # texte envoyé, tronqué comme au banc
REQUETES_PAR_MINUTE = 390  # limite d'AI Endpoints : 400 par minute, par projet et par modèle
PARALLELES = 8         # ~0,5 s par appel : de quoi tenir cette cadence
PAQUET = 1000          # avis par écriture
ATTENTES = (5, 10, 20, 40)  # secondes avant chaque nouvel essai (429, 5xx, réseau, réponse illisible)
REFUS_CLE = ("HTTP 401", "HTTP 403")  # arrêt au premier
MAX_ECHECS_D_AFFILEE = 30   # modèle retiré, panne : inutile d'envoyer le reste
MOTS_MIN_LANGUE = 3
# Question identique à banc_sentiment.py : la mesure du banc ne vaut que pour elle
QUESTIONS = {"note": {
    "type": "score",
    "instructions": "Note que l'habitant auteur de cet avis donnerait à sa commune ou à son quartier",
    "criteria": ["très négatif", "plutôt négatif", "mitigé", "plutôt positif", "très positif"]}}
SCHEMA_NLP = ("_id string, empreinte string, langue string, themes array<string>, sentiment_note double, "
              "sentiment string, sentiment_confiance double, modele string, _date_analyse timestamp")

# --- Règles langue et thèmes : bloc identique à nlp.py ---
# Version des règles langue et thèmes : entre dans l'empreinte, donc la changer fait réanalyser tous les avis
VERSION_REGLES = "2"

# Mots-outils propres à chaque langue. Écartés car communs aux deux : « a » (il a / a city), « on », « or ».
# Les élisions sont découpées (c'est -> c, est ; it's -> it, s).
MOTS_FR = set("le la les un une des du de et est sont pas que qui pour dans sur avec mais ou où je il elle nous vous "
              "ils au aux ce cette ces mon ma mes son sa ses très tres plus bien tout à ça ca en ne y se c j l d n qu "
              "été être avoir aussi leur leurs ville quartier".split())
MOTS_EN = set("the an and is are not that which for in with but i he she we you they it this these my his "
              "her their very more good all city neighborhood neighbourhood area".split())

# Chaque mot-clé commence à une frontière de mot (\b ajouté par RE_THEMES) : sinon « aimer » contient « mer »,
# « marcher » contient « cher », « transport » contient « sport ».
THEMES = {
    "securite": r"s[ée]curit|ins[ée]curit|agress|cambriol|vols?\b|dealer|deal\b|trafic|d[ée]linquan|violen|police|racaille|danger",
    "bruit": r"bruit|bruyant|nuisance|tapage|calme\b|tranquill|silenc",
    "proprete": r"propret|propre\b|sale\b|salet|d[ée]chet|ordure|crotte|tags?\b|graffiti|insalubr",
    # « train » sauf « en train de » ; « gare(s) » sauf « garer »
    "transports": r"transport|tram(?:way)?s?\b|bus\b|m[ée]tro|ter\b|tgv\b|gares?\b|(?<!en )trains?\b|v[ée]lo|piste cyclable|circulation|bouchon|embouteill|stationnement|parking",
    # « marché(s) » accentué seulement : « ça marche » n'est pas un commerce
    "commerces": r"commerce|magasin|boutique|supermarch|marchés?\b|boulanger|restaurant|bars?\b|caf[ée]s?\b",
    "ecoles": r"[ée]cole|coll[eè]ge|lyc[ée]e|cr[eè]che|universit|[ée]tudiant",
    "nature": r"parc\b|jardin|espace(s)? vert|for[eê]t|nature|arbre|verdure|plage|mer\b|montagne|campagne",
    "logement": r"logement|loyer|immobilier|appart|maison|prix\b|cher\b|ch[eè]re|propri[ée]taire|locataire|achat",
    "emploi": r"emploi|travail|ch[oô]mage|boulot|entreprise",
    "sante": r"m[ée]decin|h[oô]pital|sant[ée]|pharmacie|clinique|d[ée]sert m[ée]dical",
    "culture_loisirs": r"culture|cin[ée]ma|th[ée][aâ]tre|mus[ée]e|concert|festival|sport|piscine|loisir|animation",
    "ambiance": r"ambiance|convivial|vivant|dynamique|mort\b|triste|accueil|habitants|voisin|mixit|communaut",
}
RE_THEMES = {t: re.compile(rf"\b(?:{p})", re.IGNORECASE) for t, p in THEMES.items()}
RE_MOTS = re.compile(r"[a-zàâäçéèêëîïôöùûüÿœ]+", re.IGNORECASE)


def langue(texte: str) -> str | None:
    mots = RE_MOTS.findall(texte.lower())
    if len(mots) < MOTS_MIN_LANGUE:
        return None
    fr, en = sum(m in MOTS_FR for m in mots), sum(m in MOTS_EN for m in mots)
    if fr == en:
        return None
    return "fr" if fr > en else "en"


def themes(texte: str) -> list[str]:
    return [t for t, r in RE_THEMES.items() if r.search(texte)]
# --- Fin du bloc identique à nlp.py ---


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


def absent(erreur):
    return any(m in str(erreur) for m in ("PATH_NOT_FOUND", "Path does not exist", "FileNotFoundException", "NoSuchKey"))


def lire_cle(spark, url):
    cle = os.environ.get("OVH_AI_ENDPOINTS_KEY")
    if not cle:
        try:
            cle = "".join(r.value for r in spark.read.text(url(FICHIER_CLE)).collect())
        except Exception as e:
            if not absent(e):
                raise
            raise RuntimeError(f"clé AI Endpoints absente : déposer {FICHIER_CLE} dans le lac") from None
    return cle.strip()


def empreinte(texte):
    config = json.dumps([VERSION_REGLES, MODELE, QUESTIONS, MAX_CARACTERES], sort_keys=True)
    return hashlib.sha256(f"{config}\n{texte}".encode("utf-8")).hexdigest()


def lire_reponse(reponse):
    """(note 1 à 5, niveau le plus probable 1 à 5, sa probabilité), sinon None. L'API compte les niveaux de 0 à 4."""
    try:
        r = reponse["answers"]["note"]
        note, probas = r["score"] + 1, {int(k) + 1: float(p) for k, p in r["probabilities"].items()}
        niveau = max(probas, key=probas.get)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return (round(float(note), 3), niveau, round(probas[niveau], 3)) if 1 <= note <= 5 and 1 <= niveau <= 5 else None


class Cadence:
    """Espace les départs des appels, tous fils confondus, pour rester sous la limite de l'API."""
    def __init__(self, par_minute):
        self.ecart, self.prochain, self.verrou = 60 / par_minute, 0.0, threading.Lock()

    def attendre(self):
        with self.verrou:
            depart = max(self.prochain, time.monotonic())
            self.prochain = depart + self.ecart
        time.sleep(max(0.0, depart - time.monotonic()))


CADENCE = Cadence(REQUETES_PAR_MINUTE)


def noter(texte, cle):
    """(réponse lue, None) ou (None, erreur). Nouvel essai sur 429, 5xx, erreur réseau ou réponse illisible."""
    corps = json.dumps({"model": MODELE, "state": texte[:MAX_CARACTERES], "questions": QUESTIONS}).encode("utf-8")
    erreur = None
    for attente in (0, *ATTENTES):
        time.sleep(attente)
        CADENCE.attendre()
        requete = urllib.request.Request(URL_API, data=corps, headers={
            "Authorization": f"Bearer {cle}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(requete, timeout=30) as r:
                lu = lire_reponse(json.loads(r.read()))
            if lu is not None:
                return lu, None
            erreur = "réponse illisible"
        except urllib.error.HTTPError as e:
            erreur = f"HTTP {e.code}"
            if e.code != 429 and e.code < 500:
                break
        except (OSError, ValueError, http.client.HTTPException) as e:  # réseau, délai, réponse coupée, JSON invalide
            erreur = type(e).__name__
    return None, erreur


def analyser(paquet, cle, arret):
    """Lignes argent/avis_nlp d'un paquet de (_id, texte, empreinte), sans les avis dont l'appel a échoué."""
    verrou, d_affilee, erreurs = threading.Lock(), [0], {}

    def un(avis):
        _id, texte, emp = avis
        lg, note, niveau, confiance = langue(texte), None, None, None
        if lg == "fr":
            if arret.is_set():
                return None
            lu, erreur = noter(texte, cle)
            with verrou:
                d_affilee[0] = d_affilee[0] + 1 if erreur else 0
                if erreur:
                    erreurs[erreur] = erreurs.get(erreur, 0) + 1
                if d_affilee[0] >= MAX_ECHECS_D_AFFILEE or erreur in REFUS_CLE:
                    arret.set()
            if erreur:
                return None
            note, niveau, confiance = lu
        classe = None if niveau is None else "negatif" if niveau <= 2 else "neutre" if niveau == 3 else "positif"
        return (_id, emp, lg, themes(texte), note, classe, confiance, MODELE,
                datetime.now(timezone.utc))

    with ThreadPoolExecutor(PARALLELES) as ex:
        return [ligne for ligne in ex.map(un, paquet) if ligne], erreurs


def rangs(valeurs):
    """Rangs moyens (ex aequo compris)."""
    ordre, r, i = sorted(range(len(valeurs)), key=valeurs.__getitem__), [0.0] * len(valeurs), 0
    while i < len(ordre):
        j = i
        while j + 1 < len(ordre) and valeurs[ordre[j + 1]] == valeurs[ordre[i]]:
            j += 1
        for k in range(i, j + 1):
            r[ordre[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(x, y):
    """Pearson sur les rangs ; None si indéfini (moins de 2 avis, ou notes toutes égales)."""
    if len(x) < 2:
        return None
    a, b = rangs(x), rangs(y)
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    va, vb = sum((u - ma) ** 2 for u in a), sum((v - mb) ** 2 for v in b)
    return sum((u - ma) * (v - mb) for u, v in zip(a, b)) / (va * vb) ** 0.5 if va and vb else None


def dernieres_empreintes(spark, url):
    """{_id: empreinte de sa dernière analyse}. Seule la dernière compte : c'est elle que lisent l'or et l'app."""
    try:
        nlp = spark.read.schema(SCHEMA_NLP).parquet(url("argent/avis_nlp"))
        return {r._id: r.e for r in nlp.groupBy("_id").agg(F.max_by("empreinte", "_date_analyse").alias("e")).collect()}
    except Exception as e:
        if not absent(e):  # une erreur de lecture ne doit pas faire tout réanalyser
            raise
        return {}


def valider(spark, url, avis, a_jour):
    """Toujours écrite, avec le lot argent validé : un ancien résultat ne peut pas resservir (cf. controles.py)."""
    lots = [r._batch_id for r in avis.select("_batch_id").distinct().collect()]
    actuels = spark.read.schema(SCHEMA_NLP).parquet(url("argent/avis_nlp")).filter(F.col("modele") == MODELE)
    actuels = actuels.groupBy("_id").agg(F.max_by("sentiment_note", "_date_analyse").alias("sentiment_note"))
    v = (avis.filter(F.col("note").isNotNull()).select("_id", "note").join(actuels, "_id")
         .filter(F.col("sentiment_note").isNotNull()).collect())
    rho = spearman([r.sentiment_note for r in v], [r.note for r in v])
    res = {"avis_a_jour": a_jour, "avis_notes_compares": len(v), "spearman_sentiment_note": None if rho is None else round(rho, 3),
           "_batch_id": lots[0] if len(lots) == 1 else None, "modele": MODELE,
           "date": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (spark.createDataFrame([(json.dumps(res),)], "value string").coalesce(1)
     .write.mode("overwrite").text(url("argent/avis_nlp_validation.json")))
    journal(f"validation : {json.dumps(res)}")


def executer():
    t0 = time.time()
    spark, url = contexte(ETAPE)
    cle = lire_cle(spark, url)
    avis = spark.read.parquet(url("argent/avis")).filter(~F.col("texte_vide") & ~F.col("doublon"))
    faits = dernieres_empreintes(spark, url)
    a_faire, attendus = [], {}
    for r in avis.select("_id", "texte", "points_positifs", "points_negatifs").toLocalIterator():
        texte = "\n".join(m or "" for m in (r.texte, r.points_positifs, r.points_negatifs)).strip()
        attendus[r._id] = emp = empreinte(texte)
        if faits.get(r._id) != emp:
            a_faire.append((r._id, texte, emp))
    journal(f"{len(attendus)} avis analysables, {len(attendus) - len(a_faire)} déjà analysés, {len(a_faire)} à faire")

    limite = int(parametre("SENTIMENT_LIMITE", "0"))  # essai : nombre maximal d'avis de ce lancement
    if limite:
        a_faire = a_faire[:limite]
    arret, echecs, notes = threading.Event(), 0, 0
    for debut in range(0, len(a_faire), PAQUET):
        paquet = a_faire[debut:debut + PAQUET]
        lignes, erreurs = analyser(paquet, cle, arret)
        echecs += len(paquet) - len(lignes)
        notes += sum(ligne[4] is not None for ligne in lignes)
        if lignes:
            spark.createDataFrame(lignes, SCHEMA_NLP).coalesce(1).write.mode("append").parquet(url("argent/avis_nlp"))
        journal(f"{debut + len(paquet)}/{len(a_faire)} ({time.time() - t0:.0f} s)" + (f", échecs {erreurs}" if erreurs else ""))
        if arret.is_set():
            raise RuntimeError(f"clé refusée ou {MAX_ECHECS_D_AFFILEE} échecs d'affilée ({erreurs}) : relancer reprend ici")
    if echecs and not notes:  # trop peu d'avis pour l'arrêt ci-dessus, mais aucun appel n'a abouti
        raise RuntimeError(f"aucun appel n'a abouti ({erreurs})")
    faits = dernieres_empreintes(spark, url)
    valider(spark, url, avis, sum(faits.get(i) == e for i, e in attendus.items()))
    journal(f"terminé, {echecs} avis en échec à reprendre ({time.time() - t0:.0f} s)")


def customfunc(event=None):
    """Point d'entrée d'une action Custom PySpark d'OVHcloud Data Platform."""
    executer()


if __name__ == "__main__":
    executer()
