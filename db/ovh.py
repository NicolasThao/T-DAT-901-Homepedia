"""
Passerelle entre le poste local et le lac du pipeline prix (bucket OVHcloud Data Platform, ou data/lac en local).

  python db/ovh.py envoyer     bronze : fichiers DVF (db/data/dvf) + référentiel des communes (exporté de la base)
                               --sans-dvf : référentiel seul (suffit au domaine avis, cf. pipelines/avis/)
                               --avis : bronze avis de data/lac seulement (pas la base), sauf Reddit (cf. AVIS_LOCAL)
  python db/ovh.py recuperer   or : tables du dernier lot validé (TABLES_OR) -> tables de même nom (l'app lit la base)
                               --avis : avis analysés du dernier lot -> data/lac_ovh, puis db/load_avis.py --lac data/lac_ovh
                               --annonces : annonces Orpi -> scraping/orpi/data/orpi (lot précédent gardé)
  python db/ovh.py etat        contenu du lac par couche
  python db/ovh.py deposer-cle clé AI Endpoints (OVH_AI_ENDPOINTS_KEY de db/.env) -> config/ du bucket, lue par
                               pipelines/avis/sentiment.py : jamais dans une variable d'action, commitée dans Git
  Option --local : le lac est le dossier data/lac (mêmes chemins que le bucket), pour tester sans OVHcloud.

`recuperer` ne charge un lot que si le rapport or/controles est entièrement PASS et porte sur ce même lot.
Le chargement remplace les tables en une transaction (rejouable) ; `_source` dit d'où viennent les chiffres.

Accès au bucket (db/.env, cf. db/.env.example ; clés API générées dans l'IAM de Data Platform) :
  OVH_S3_ENDPOINT=https://<projet>.eu.dataplatform.ovh.net/datastore   OVH_BUCKET=project-<id>/homepedia
  OVH_ACCESS_KEY=...   OVH_SECRET_KEY=...
"""

import argparse
import csv
import io
import shutil
import sys
from datetime import datetime

from config import DB_DIR, _env, postgres
from telecharger_dvf import ANNEES, DOSSIER as DOSSIER_DVF

ORPI_JSONL = DB_DIR.parent / "scraping" / "orpi" / "data" / "orpi" / "listings_raw.jsonl"  # même chemin que load_postgres.py
LAC_LOCAL = DB_DIR.parent / "data" / "lac"
COPIE_AVIS = DB_DIR.parent / "data" / "lac_ovh"  # à part de data/lac : ne remplace jamais un lot calculé sur le poste
SOURCE = {"ovh": "dvf-ovhcloud", "local": "dvf-lac-local"}
# Bronze avis collecté sur le poste (scraping/*/collecte.py). Reddit n'y est pas : sur OVHcloud, le workflow
# collecte-avis écrit lui-même bronze/avis/reddit/ dans le bucket, un envoi local l'écraserait.
AVIS_LOCAL = ["bronze/avis/routard/fils.jsonl", "bronze/avis/villes_en_france/fiches.jsonl",
              "bronze/avis/villesavivre/communes.jsonl"]
CLE_ANNONCES = "bronze/annonces/orpi/annonces.jsonl"  # écrit par scraping/orpi/collecte.py (workflow collecte-annonces)
CLE_IA = "config/ai_endpoints_key.txt"  # même chemin que FICHIER_CLE de pipelines/avis/sentiment.py
COUCHES_AVIS = ["argent/avis", "argent/avis_nlp", "argent/notes_communes", "or/indicateurs_avis", "or/controles_avis"]
TABLES_OR = ["indicateurs_prix", "indicateurs_marche", "densite_ventes"]  # or/<table>/ -> table de même nom
REFERENTIEL = """
    SELECT c.code_insee, c.code_departement, d.code_region
    FROM commune c LEFT JOIN departement d ON d.code_departement = c.code_departement
    ORDER BY c.code_insee"""


class LacLocal:
    def __init__(self, racine=LAC_LOCAL):
        self.racine = racine

    def taille(self, cle):
        f = self.racine / cle
        return f.stat().st_size if f.exists() else None

    def envoyer(self, fichier, cle):
        (self.racine / cle).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(fichier, self.racine / cle)

    def lister(self, prefixe):
        base = self.racine / prefixe
        return sorted(str(p.relative_to(self.racine)).replace("\\", "/") for p in base.rglob("*") if p.is_file()) \
            if base.exists() else []

    def lire(self, cle):
        return (self.racine / cle).read_bytes()


class LacOVH:
    def __init__(self):
        import boto3
        from botocore.client import Config
        env = _env()
        manquantes = [k for k in ("OVH_S3_ENDPOINT", "OVH_ACCESS_KEY", "OVH_SECRET_KEY", "OVH_BUCKET") if not env.get(k)]
        if manquantes:
            raise SystemExit(f"db/.env : variables manquantes {manquantes} (cf. db/.env.example)")
        # Un « bucket » créé dans Lakehouse Manager n'est pas un bucket S3 : c'est un dossier du bucket racine
        # project-<id> (constaté le 2026-11-30). OVH_BUCKET vaut donc « project-<id>/homepedia » ; le préfixe est
        # ajouté à chaque clé et retiré des listes, le reste du code manipule « bronze/... », « or/... ».
        self.bucket, _, dossier = env["OVH_BUCKET"].partition("/")
        self.prefixe = dossier.strip("/") + "/" if dossier.strip("/") else ""
        self.s3 = boto3.client(
            "s3", endpoint_url=env["OVH_S3_ENDPOINT"], region_name="forepaas",
            aws_access_key_id=env["OVH_ACCESS_KEY"], aws_secret_access_key=env["OVH_SECRET_KEY"],
            config=Config(signature_version="s3v4", request_checksum_calculation="when_required"))

    def taille(self, cle):
        from botocore.exceptions import ClientError
        try:
            return self.s3.head_object(Bucket=self.bucket, Key=self.prefixe + cle)["ContentLength"]
        except ClientError:
            return None

    def envoyer(self, fichier, cle):
        self.s3.upload_file(str(fichier), self.bucket, self.prefixe + cle)

    def lister(self, prefixe):
        cles = []
        pages = self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self.prefixe + prefixe)
        for page in pages:
            cles += [o["Key"].removeprefix(self.prefixe) for o in page.get("Contents", [])]
        return sorted(cles)

    def lire(self, cle):
        return self.s3.get_object(Bucket=self.bucket, Key=self.prefixe + cle)["Body"].read()


def envoyer(lac, avec_dvf=True):
    export = DB_DIR / "data" / "referentiel_communes.csv"
    export.parent.mkdir(parents=True, exist_ok=True)
    with postgres() as conn, open(export, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["code_insee", "code_departement", "code_region"])
        w.writerows(conn.execute(REFERENTIEL))
    fichiers = [(export, "bronze/referentiel/communes.csv")]
    if avec_dvf:
        fichiers += [(DOSSIER_DVF / f"{a}.csv.gz", f"bronze/dvf/{a}.csv.gz") for a in ANNEES]
    for fichier, cle in fichiers:
        if not fichier.exists():
            raise SystemExit(f"{fichier} absent : lancer d'abord python db/telecharger_dvf.py")
        if lac.taille(cle) == fichier.stat().st_size and not cle.endswith("communes.csv"):
            print(f"déjà présent   {cle}")
            continue
        lac.envoyer(fichier, cle)
        print(f"envoyé         {cle} ({fichier.stat().st_size / 1e6:.0f} Mo)")


def envoyer_avis(lac):
    absents = [cle for cle in AVIS_LOCAL if not (LAC_LOCAL / cle).exists()]
    if absents:
        raise SystemExit(f"absents de data/lac : {absents} (lancer d'abord scraping/<source>/collecte.py)")
    if isinstance(lac, LacLocal):
        raise SystemExit("--avis --local : le bronze avis est déjà dans data/lac")
    for cle in AVIS_LOCAL:
        lac.envoyer(LAC_LOCAL / cle, cle)
        print(f"envoyé         {cle} ({(LAC_LOCAL / cle).stat().st_size / 1e6:.1f} Mo)")


def deposer_cle(lac):
    cle = (_env().get("OVH_AI_ENDPOINTS_KEY") or "").strip().strip("\"'")
    if not cle or cle.startswith("<"):
        raise SystemExit("OVH_AI_ENDPOINTS_KEY absente de db/.env")
    if isinstance(lac, LacLocal):
        raise SystemExit("deposer-cle --local : en local, sentiment.py lit la variable d'environnement")
    lac.s3.put_object(Bucket=lac.bucket, Key=lac.prefixe + CLE_IA, Body=cle.encode("utf-8"))
    print(f"clé déposée    {CLE_IA} (valeur non affichée)")


def lire_csv_spark(lac, prefixe):
    """Lignes du CSV écrit par Spark sous `prefixe` (un dossier contenant un ou plusieurs part-*.csv)."""
    parts = [c for c in lac.lister(prefixe + "/") if c.rsplit("/", 1)[-1].startswith("part-") and c.endswith(".csv")]
    if not parts:
        raise SystemExit(f"aucun fichier dans {prefixe}/ : lancer d'abord le pipeline (cf. docs/deploiement_ovh.md)")
    lignes = []
    for p in parts:
        lignes += list(csv.DictReader(io.StringIO(lac.lire(p).decode("utf-8"))))
    return lignes


def recuperer(lac, source):
    rapport = lire_csv_spark(lac, "or/controles")
    echecs = [r["controle"] for r in rapport if r["ok"].lower() != "true"]
    lots_rapport = {r["_batch_id"] for r in rapport}
    tables = {t: lire_csv_spark(lac, f"or/{t}") for t in TABLES_OR}
    lots = {r["_batch_id"] for lignes in tables.values() for r in lignes}
    if echecs or len(lots_rapport) != 1 or lots != lots_rapport:
        raise SystemExit(f"lot refusé : contrôles en échec {echecs}, lot contrôlé {lots_rapport}, lot or {lots}")
    lot = lots.pop()

    with postgres() as conn:
        conn.execute((DB_DIR / "postgres" / "schema.sql").read_text(encoding="utf-8"))
        with conn.transaction(), conn.cursor() as cur:
            for table, lignes in tables.items():
                colonnes = list(lignes[0])
                cur.execute(f"TRUNCATE {table}")
                with cur.copy(f"COPY {table} ({', '.join(colonnes)}) FROM STDIN") as copy:
                    for r in lignes:
                        copy.write_row([source if c == "_source" else (r[c] if r[c] != "" else None) for c in colonnes])
    print(f"lot {lot} validé ({len(rapport)} contrôles PASS), _source = {source} : "
          + ", ".join(f"{t} {len(lignes)} lignes" for t, lignes in tables.items()))
    print("vérification indépendante : python db/check.py et python pipelines/prix/parite_marche.py")


def recuperer_avis(lac):
    if isinstance(lac, LacLocal):
        raise SystemExit("recuperer --avis --local : le lot est déjà dans data/lac, lancer python db/load_avis.py")
    couches = {c: [cle for cle in lac.lister(c + "/") if cle.endswith((".parquet", ".csv"))] for c in COUCHES_AVIS}
    vides = [c for c, cles in couches.items() if not cles]
    if vides:
        raise SystemExit(f"absents du bucket : {vides} (workflow avis à relancer, cf. docs/deploiement_ovh.md)")
    shutil.rmtree(COPIE_AVIS, ignore_errors=True)  # sinon les fichiers d'un ancien lot se mélangent au nouveau
    for couche, cles in couches.items():
        for cle in cles:
            (COPIE_AVIS / cle).parent.mkdir(parents=True, exist_ok=True)
            (COPIE_AVIS / cle).write_bytes(lac.lire(cle))
        print(f"téléchargé     {couche} ({len(cles)} fichiers)")
    print("à charger avec : python db/load_avis.py --lac data/lac_ovh")


def recuperer_annonces(lac):
    """Bronze Orpi du bucket -> fichier lu par nettoyage.py et load_mongo.py ; le lot présent est gardé à côté."""
    if isinstance(lac, LacLocal):
        raise SystemExit("recuperer --annonces --local : en local, lancer scraping/orpi/collecte.py")
    if not lac.taille(CLE_ANNONCES):
        raise SystemExit(f"{CLE_ANNONCES} absent du bucket : lancer d'abord le workflow collecte-annonces")
    contenu = lac.lire(CLE_ANNONCES)
    if ORPI_JSONL.exists() and ORPI_JSONL.read_bytes() != contenu:
        date = datetime.fromtimestamp(ORPI_JSONL.stat().st_mtime)
        garde = ORPI_JSONL.with_name(f"listings_raw_{date:%Y%m%d_%H%M%S}.jsonl")
        shutil.copy2(ORPI_JSONL, garde)
        print(f"lot précédent gardé : {garde.name}")
    ORPI_JSONL.parent.mkdir(parents=True, exist_ok=True)
    ORPI_JSONL.write_bytes(contenu)
    print(f"téléchargé     {CLE_ANNONCES} ({len(contenu.splitlines())} annonces) -> {ORPI_JSONL}")
    print("à charger avec : scraping/orpi/nettoyage.py, db/load_postgres.py, db/load_mongo.py")


def etat(lac):
    for couche in ("bronze", "argent", "or"):
        cles = lac.lister(couche + "/")
        print(f"{couche:7} {len(cles)} fichiers")
        for c in cles[:12]:
            print(f"        {c}")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("commande", choices=["envoyer", "recuperer", "etat", "deposer-cle"])
    p.add_argument("--local", action="store_true", help="lac = data/lac au lieu du bucket OVHcloud")
    p.add_argument("--sans-dvf", action="store_true", help="envoyer : référentiel des communes seulement")
    p.add_argument("--avis", action="store_true", help="envoyer : bronze avis local seulement (sauf Reddit) ; recuperer : avis analysés, dans data/lac_ovh")
    p.add_argument("--annonces", action="store_true", help="recuperer : annonces Orpi, à la place du fichier local (gardé)")
    args = p.parse_args()
    lac = LacLocal() if args.local else LacOVH()
    if args.commande == "envoyer" and args.avis:
        envoyer_avis(lac)
    elif args.commande == "envoyer":
        envoyer(lac, avec_dvf=not args.sans_dvf)
    elif args.commande == "recuperer" and args.avis:
        recuperer_avis(lac)
    elif args.commande == "recuperer" and args.annonces:
        recuperer_annonces(lac)
    elif args.commande == "recuperer":
        recuperer(lac, SOURCE["local" if args.local else "ovh"])
    elif args.commande == "deposer-cle":
        deposer_cle(lac)
    else:
        etat(lac)


if __name__ == "__main__":
    sys.exit(main())
