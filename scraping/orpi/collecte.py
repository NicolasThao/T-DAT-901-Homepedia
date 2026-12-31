"""
Collecte des annonces de vente Orpi -> couche bronze du domaine annonces.

Source : sitemap officiel (robots.txt autorise /annonce-vente-*, relu le 2026-12-31). Chaque page embarque un bloc JSON
complet dans l'attribut data-estate="{...}" : plus fiable que les classes CSS (cf. docs/methodologie.md).

Tirage : --par-departement logements (maison, appartement, immeuble) au hasard dans chaque departement, lu dans le code
postal de l'URL ; un departement qui en a moins est pris en entier. Les departements avancent ensemble : une collecte
interrompue reste equilibree. nb_logements_departement (taille du departement dans le sitemap) permet de reponderer.

Regles : User-Agent identifiable, ~1 requete/s, pas de parallelisme, un echec n'est pas retente ; arret apres
MAX_ECHECS_CONSECUTIFS echecs (blocage probable : on n'insiste pas) ; une annonce retiree n'en est pas un. Reprise : une annonce deja dans le fichier est
sautee et compte dans le total de son departement ; relancer complete donc sans doublon.
Telephone et e-mail de l'agence ne sont pas gardes ; ceux ecrits dans la description sont masques.

Local :
    python collecte.py [--par-departement 100] [--limite 10]
    Sortie par defaut : scraping/orpi/data/orpi/listings_raw.jsonl

OVHcloud Data Platform : action Custom (Python 3.11, requirement requests==2.34.2), entree customfunc(event). Un seul
    fichier, sans import local. Le bronze du bucket (HOMEPEDIA_BUCKET, defaut « homepedia ») est telecharge au debut,
    renvoye toutes les SAUVEGARDE_S secondes et a la fin, meme en cas d'erreur. Variables du workflow :
    ORPI_PAR_DEPARTEMENT (defaut 100), ORPI_LIMITE (pages au plus, pour un essai), ORPI_DEPART_A_VIDE (1 au premier
    lancement seulement : bucket sans fichier Orpi). Une seule execution a la fois (concurrent_execution false).
"""

import argparse
import html as htmlmod
import json
import os
import random
import re
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests

USER_AGENT = "T-DAT-901-Epitech-bootstrap (usage pedagogique, contact: projet Homepedia Epitech)"
INDEX_SITEMAPS = "https://www.orpi.com/sitemap-index.xml"
CLE_BRONZE = "bronze/annonces/orpi/annonces.jsonl"
PAUSE_S = 1.0
ALEA_S = 0.3
MAX_ECHECS_CONSECUTIFS = 10
MAX_RETIREES_CONSECUTIVES = 50  # normal en fin de tirage : il ne reste que les annonces retirees des petits departements
RETIREE = "annonce retiree"
PAR_DEPARTEMENT = 100
SAUVEGARDE_S = 300  # OVH : intervalle minimal entre deux envois du fichier au bucket
RE_LOGEMENT = re.compile(r"/annonce-vente-(?:maison|appartement|immeuble)-.*?-(\d{5})-")
RE_TELEPHONE = re.compile(r"(?<!\d)(?:(?:\+|00)33[ .\-]?(?:\(0\)[ .\-]?)?|0)[1-9](?:[ .\-]?\d{2}){4}\d?(?!\d)")  # un chiffre de trop : faute de frappe vue
RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w")


# --- Lecture d'une page -----------------------------------------------------------------------------------------
def masquer_contacts(texte: str | None) -> str | None:
    return texte and RE_EMAIL.sub("[e-mail]", RE_TELEPHONE.sub("[téléphone]", texte))


def extract_estate_json(page_html: str) -> dict | None:
    marker = 'data-estate="'
    start = page_html.find(marker)
    if start == -1:
        return None
    start += len(marker)
    end = page_html.find('"', start)
    if end == -1:
        return None
    raw = page_html[start:end]
    decoded = htmlmod.unescape(raw)
    try:
        return json.loads(decoded)
    except json.JSONDecodeError:
        return None


def parse_listing(page_html: str, url: str) -> dict:
    estate = extract_estate_json(page_html)
    if estate is None:
        return {"url": url, "extraction_ok": False}

    city = estate.get("city") or {}
    department = estate.get("department") or {}
    region = estate.get("region") or {}
    agency = estate.get("agency") or {}
    reputation = agency.get("reputation") or {}

    return {
        "url": url,
        "extraction_ok": True,
        "id": estate.get("id"),
        "reference": estate.get("reference"),
        "type_bien": estate.get("type"),
        "sous_type": estate.get("subType"),
        "transaction": estate.get("transaction"),
        "prix": estate.get("price"),
        "surface_habitable_m2": estate.get("liveableSurface"),
        "surface_terrain_m2": estate.get("lotSurface"),
        "surface_sejour_m2": estate.get("livingroomSurface"),
        "nb_pieces": estate.get("nbRooms"),
        "nb_chambres": estate.get("nbBedrooms"),
        "nb_salles_de_bain": estate.get("nbWashrooms"),
        "nb_places_parking": estate.get("nbParkingSpaces"),
        "ascenseur": estate.get("elevator"),
        "jardin": estate.get("garden"),
        "garage": estate.get("garage"),
        "piscine": estate.get("swimmingPool"),
        "cave": estate.get("cellar"),
        "grenier": estate.get("attic"),
        "terrasse": estate.get("terrace"),
        "balcon": estate.get("balcony"),
        "acces_handicape": estate.get("disabledAccess"),
        "etat_general": estate.get("generalCondition"),
        "dpe_disponible": estate.get("dpeDisplay"),
        "dpe_classe_conso": estate.get("consumptionIndex"),
        "dpe_classe_emission": estate.get("emissionIndex"),
        "dpe_conso_valeur": estate.get("consumptionValue"),
        "dpe_emission_valeur": estate.get("emissionValue"),
        "dpe_date": estate.get("dpeDate"),
        "description": masquer_contacts(estate.get("longAd")),
        "date_mise_en_marche": estate.get("onMarketSince"),
        "code_postal": estate.get("zipCode"),
        "commune": city.get("name"),
        "commune_texte": city.get("edito"),
        "departement_code": department.get("id"),
        "departement_nom": department.get("name"),
        "departement_texte": department.get("edito"),
        "region_nom": region.get("name"),
        "longitude": estate.get("longitude"),
        "latitude": estate.get("latitude"),
        "agence_nom": agency.get("name"),
        "agence_adresse": " ".join(
            filter(None, [agency.get("address1"), agency.get("zipcode"), agency.get("city")])
        ),
        "agence_note": reputation.get("notation"),
        "agence_nb_avis": reputation.get("votesCount"),
    }


# --- Tirage -----------------------------------------------------------------------------------------------------
def departement(url: str) -> str | None:
    """Departement d'un logement d'apres le code postal de l'URL ; None : autre bien, ou annonce hors de France."""
    m = RE_LOGEMENT.search(url)
    if not m or m[1].startswith("00"):
        return None
    cp = m[1]
    if cp.startswith("20"):
        return "2A" if cp < "20200" else "2B"
    return cp[:3] if cp.startswith("97") else cp[:2]


def tirage(urls: list[str], deja: Counter, vues: set[str], par_departement: int, seed: int):
    """Donne (departement, url) a visiter, un par departement a chaque tour. L'appelant tient `deja` a jour :
    un departement qui a atteint par_departement n'est plus servi, une page morte est remplacee par la suivante."""
    candidats = defaultdict(list)
    for url in sorted(set(urls) - vues):
        if dep := departement(url):
            candidats[dep].append(url)
    for dep, liste in candidats.items():
        random.Random(f"{seed}#{dep}").shuffle(liste)
    while True:
        servis = 0
        for dep in sorted(candidats):
            if candidats[dep] and deja[dep] < par_departement:
                servis += 1
                yield dep, candidats[dep].pop()
        if not servis:
            return


# --- Collecte ---------------------------------------------------------------------------------------------------
def telecharger(session, url: str) -> str:
    r = session.get(url, timeout=60)
    r.raise_for_status()
    r.encoding = "utf-8"
    return r.text


def urls_sitemap(session) -> list[str]:
    index = re.findall(r"<loc>\s*(.*?)\s*</loc>", telecharger(session, INDEX_SITEMAPS))
    ventes = [u for u in index if "biens-a-vendre" in u]
    if not ventes:
        raise RuntimeError(f"aucun sitemap de ventes dans {INDEX_SITEMAPS} : le site a change")
    urls = []
    for u in ventes:
        time.sleep(PAUSE_S)
        urls += [htmlmod.unescape(x) for x in re.findall(r"<loc>\s*(.*?)\s*</loc>", telecharger(session, u))]
    return urls


def lire_page(session, url: str) -> tuple[dict | None, str]:
    """(annonce, "ok") ou (None, raison de l'echec)."""
    try:
        r = session.get(url, timeout=15)
    except requests.RequestException as e:
        return None, f"erreur reseau ({type(e).__name__})"
    if r.status_code in (404, 410) or (r.status_code == 200 and r.url != url):
        return None, RETIREE
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"
    r.encoding = r.apparent_encoding or "utf-8"
    annonce = parse_listing(r.text, url)
    return (annonce, "ok") if annonce["extraction_ok"] and annonce["id"] is not None else (None, "JSON absent")


def collecter(fichier: Path, par_departement: int = PAR_DEPARTEMENT, limite: int | None = None, seed: int = 42,
              sauvegarde=lambda: None, session=None) -> Counter:
    """Complete `fichier` ; sauvegarde() est appelee apres chaque annonce ecrite."""
    if session is None:
        session = requests.Session()
        session.headers["User-Agent"] = USER_AGENT
    fichier.parent.mkdir(parents=True, exist_ok=True)
    deja, vues, ids = Counter(), set(), set()
    if fichier.exists():
        with fichier.open(encoding="utf-8") as f:
            for annonce in (json.loads(ligne) for ligne in f if ligne.strip()):
                vues.add(annonce["url"])
                ids.add(annonce["id"])
                deja[annonce.get("departement_tirage") or departement(annonce["url"])] += 1
    urls = urls_sitemap(session)
    tailles = Counter(d for d in map(departement, set(urls)) if d)
    print(f"sitemap : {len(urls)} annonces, {sum(tailles.values())} logements dans {len(tailles)} departements ; "
          f"deja collectees : {len(ids)}", flush=True)

    lot = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bilan, echecs, retirees = Counter(), 0, 0
    with fichier.open("a", encoding="utf-8") as f:
        for n, (dep, url) in enumerate(tirage(urls, deja, vues, par_departement, seed), 1):
            if limite and n > limite:
                break
            time.sleep(PAUSE_S + random.uniform(0, ALEA_S))
            annonce, etat = lire_page(session, url)
            if annonce is None:
                bilan[etat] += 1
                if etat == RETIREE:
                    retirees += 1
                else:
                    echecs += 1
                print(f"[{n}] {etat} {url}", flush=True)
                if echecs >= MAX_ECHECS_CONSECUTIFS or retirees >= MAX_RETIREES_CONSECUTIVES:
                    raise RuntimeError(f"{echecs} echecs et {retirees} annonces retirees d'affilee, blocage probable : arret ({dict(bilan)})")
                continue
            echecs = retirees = 0
            if annonce["id"] in ids:  # meme annonce sous une autre URL
                bilan["doublon"] += 1
                continue
            ids.add(annonce["id"])
            deja[dep] += 1
            bilan["ok"] += 1
            annonce |= {"departement_tirage": dep, "nb_logements_departement": tailles[dep], "_source": "orpi",
                        "_batch_id": lot, "_date_collecte": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            f.write(json.dumps(annonce, ensure_ascii=False) + "\n")
            f.flush()
            sauvegarde()
            if bilan["ok"] % 100 == 0:
                print(f"[{n}] {bilan['ok']} annonces ajoutees", flush=True)
    incomplets = {d: deja[d] for d in sorted(tailles) if deja[d] < par_departement}
    print(f"bilan : {dict(bilan)} ; {len(ids)} annonces au total ; {len(incomplets)} departements sous "
          f"{par_departement} : {incomplets}", flush=True)
    return bilan


# --- OVHcloud Data Platform -------------------------------------------------------------------------------------
def parametre(nom, defaut=None):
    """Variable de l'action : sur OVH, dictionnaire PARAMS du SDK (variables d'environnement de l'action ou du
    workflow), sinon os.environ (local, conteneur). Meme bloc que les etapes de pipelines/."""
    try:
        from forepaas.core.settings import PARAMS
        if PARAMS.get(nom) not in (None, ""):
            return str(PARAMS[nom])
    except ImportError:
        pass
    return os.environ.get(nom, defaut)


def customfunc(event=None):
    """Point d'entree de l'action. Toute anomalie leve une exception : job en echec, lisible dans le journal."""
    from forepaas.dwh import connect

    bucket = connect(f"data_store/{parametre('HOMEPEDIA_BUCKET') or 'homepedia'}")
    limite = parametre("ORPI_LIMITE")
    with tempfile.TemporaryDirectory(prefix="orpi_") as d:
        fichier = Path(d) / "annonces.jsonl"
        if bucket.exists(CLE_BRONZE):
            bucket.fget(CLE_BRONZE, str(fichier))
            print(f"reprise : {CLE_BRONZE} ({fichier.stat().st_size} octets)", flush=True)
        elif (parametre("ORPI_DEPART_A_VIDE") or "") != "1":
            # Un fichier cru absent a tort (droits, nom du bucket) ecraserait le bronze a la premiere sauvegarde
            raise RuntimeError(f"{CLE_BRONZE} absent du bucket. Premier lancement ? Mettre ORPI_DEPART_A_VIDE=1 "
                               "pour ce lancement seulement")
        dernier_envoi = time.monotonic()

        def sauvegarde(forcer=False):
            nonlocal dernier_envoi
            if forcer or time.monotonic() - dernier_envoi >= SAUVEGARDE_S:
                bucket.fput(CLE_BRONZE, str(fichier))
                dernier_envoi = time.monotonic()
                print(f"sauvegarde : {CLE_BRONZE} ({fichier.stat().st_size} octets)", flush=True)

        try:
            collecter(fichier, int(parametre("ORPI_PAR_DEPARTEMENT") or PAR_DEPARTEMENT),
                      int(limite) if limite else None, sauvegarde=sauvegarde)
        finally:  # ce qui est collecte est garde, meme en cas d'erreur
            if fichier.exists() and fichier.stat().st_size:
                sauvegarde(forcer=True)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--par-departement", type=int, default=PAR_DEPARTEMENT, help="logements vises par departement")
    p.add_argument("--limite", type=int, help="nombre de pages visitees au plus (essai)")
    p.add_argument("--seed", type=int, default=42)
    # Calcule ici et non au chargement du module : sur OVH le fichier n'est pas dans le depot
    p.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "data" / "orpi" / "listings_raw.jsonl")
    args = p.parse_args()
    collecter(args.out, args.par_departement, args.limite, args.seed)


if __name__ == "__main__":
    main()
