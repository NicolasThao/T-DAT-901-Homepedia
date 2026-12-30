"""
Banc des LLM d'OVHcloud AI Endpoints pour le sentiment des avis (ADR-053, plan avis étape 3).

Chaque modèle note de 1 à 5 les avis qui ont déjà une note donnée par l'habitant (villes-en-france, villesavivre). On
mesure comme nlp.py (mêmes fonctions) : Spearman entre la note du modèle et celle de l'habitant, accord de polarité.
On relève aussi le coût et la durée. Référence : distilcamembert (nlp.py), Spearman 0,756 sur le corpus de Lorentin.

Avis retenus : notés, non vides, non doublons, en français (nlp.langue), comme ceux que nlp.py note.
Reprise : chaque réponse est ajoutée à <sortie>/<modèle>-<configuration>.jsonl, où <configuration> est une empreinte
de la consigne, du format et des paramètres du modèle. Changer l'un d'eux repart donc d'un fichier neuf. Une relance
ne renvoie que les avis sans réponse valide. Résultats : <sortie>/resultats.json (fusionné par modèle) et tableau
dans la console. Le coût compte toutes les réponses facturées, y compris celles d'un lancement précédent.

Clé : OVH_AI_ENDPOINTS_KEY dans db/.env (jamais versionné) ou dans l'environnement. Sans clé, --anonyme envoie une
requête toutes les 31 s (limite anonyme : 2 par minute), pour un essai sur quelques avis.

    python pipelines/avis/banc_sentiment.py --echantillon 20
    python pipelines/avis/banc_sentiment.py                     # tous les avis notés, les 3 modèles
    python pipelines/avis/banc_sentiment.py --modeles gpt-oss-20b --anonyme --echantillon 3
"""

import argparse
import hashlib
import json
import math
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nlp import langue, texte_complet, valider_notes  # noqa: E402  mêmes règles et même mesure que l'étape NLP

RACINE = Path(__file__).resolve().parents[2]
URL = "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1/chat/completions"
URL_DECISION = "https://oai.endpoints.kepler.ai.cloud.ovh.net/api/v1/systemone"
SOURCES_NOTEES = ("villes-en-france", "villesavivre")
# Prix en € par million de jetons (entrée, sortie) et paramètres propres au modèle. Catalogue AI Endpoints lu le
# 2026-12-04 (catalog.endpoints.ai.ovh.net/rest/v1/models_v2). Qwen raisonne même en effort « low » (1 302 jetons de
# réflexion pour une note) ; « none » la coupe (0 jeton, 0,5 s), chat_template_kwargs est refusé (HTTP 400). Essais du
# 2026-12-04. Olala (gratuit) et clef-flash ajoutés le 2026-12-30 (catalogue relu ce jour). clef-flash n'est pas un LLM
# de dialogue mais un modèle de décision : il rend la probabilité de chaque niveau, sans jeton de sortie.
MODELES = {
    "Mistral-Small-3.2-24B-Instruct-2506": {"prix": (0.09, 0.28), "params": {}},
    "gpt-oss-20b": {"prix": (0.04, 0.15), "params": {"reasoning_effort": "low"}},
    "Qwen3.5-9B": {"prix": (0.10, 0.15), "params": {"reasoning_effort": "none"}},
    "Olala-v1.0-mini-7A1B": {"prix": (0, 0), "params": {"reasoning_effort": "low"}},
    "clef-flash": {"prix": (0.03255, 0), "decision": True, "params": {"questions": {"note": {
        "type": "score",
        "instructions": "Note que l'habitant auteur de cet avis donnerait à sa commune ou à son quartier",
        "criteria": ["très négatif", "plutôt négatif", "mitigé", "plutôt positif", "très positif"]}}}},
}
TEMPERATURE = 0
CONSIGNE = (
    "Tu lis l'avis d'un habitant sur sa commune ou son quartier. Donne la note de 1 à 5 que l'auteur attribuerait "
    "à son lieu de vie d'après ce texte : 1 = très négatif, 2 = plutôt négatif, 3 = mitigé, 4 = plutôt positif, "
    "5 = très positif. Réponds uniquement en JSON."
)
FORMAT = {"type": "json_schema", "json_schema": {"name": "note", "strict": True, "schema": {
    "type": "object", "properties": {"note": {"type": "integer", "minimum": 1, "maximum": 5}},
    "required": ["note"], "additionalProperties": False}}}
ESSAIS = 6
REFUS_CLE = ("HTTP 401", "HTTP 403")
MAX_4XX_D_AFFILEE = 5  # paramètre refusé par le modèle, par exemple : inutile d'envoyer tout le corpus


class ArretModele(Exception):
    pass


def cle_api():
    cle = os.environ.get("OVH_AI_ENDPOINTS_KEY")
    fichier = RACINE / "db" / ".env"
    if not cle and fichier.exists():
        for ligne in fichier.read_text(encoding="utf-8").splitlines():
            ligne = ligne.strip().removeprefix("export ").strip()
            if ligne.startswith("OVH_AI_ENDPOINTS_KEY="):
                cle = ligne.split("=", 1)[1].strip().strip("\"'")
    return cle or None


def fichier_reponses(sortie: Path, modele: str) -> Path:
    config = json.dumps([CONSIGNE, FORMAT, TEMPERATURE, MODELES[modele]["params"]], sort_keys=True)
    return sortie / f"{modele}-{hashlib.sha256(config.encode('utf-8')).hexdigest()[:8]}.jsonl"


def avis_notes(lac: Path, max_caracteres: int) -> pd.DataFrame:
    a = pd.read_parquet(lac / "argent/avis")
    a["source"] = a["source"].astype(str)
    a = a[a["source"].isin(SOURCES_NOTEES) & a["note"].notna() & ~a["texte_vide"] & ~a["doublon"]].copy()
    a["texte_complet"] = texte_complet(a)
    a = a[a["texte_complet"].map(langue) == "fr"].copy()
    a["texte_envoye"] = a["texte_complet"].str.slice(0, max_caracteres)
    a["empreinte"] = a["texte_envoye"].map(lambda t: hashlib.sha256(t.encode("utf-8")).hexdigest())
    return a[["_id", "source", "note", "texte_envoye", "empreinte"]].reset_index(drop=True)


def lire_reponses(fichier: Path) -> pd.DataFrame:
    colonnes = ["_id", "empreinte", "note_llm", "erreur", "duree_s", "prompt_tokens", "completion_tokens",
                "reasoning_tokens"]
    if not fichier.exists():
        return pd.DataFrame(columns=colonnes)
    rep = pd.DataFrame([json.loads(l) for l in fichier.read_text(encoding="utf-8").splitlines() if l.strip()])
    for col in colonnes:  # absentes quand aucun appel n'a abouti, par exemple
        if col not in rep:
            rep[col] = None
    return rep


def deja_notes(fichier: Path) -> set:
    rep = lire_reponses(fichier)
    rep = rep[rep["note_llm"].notna()]
    return set(zip(rep["_id"], rep["empreinte"]))


def lire_note(brut: str):
    """La note si la réponse est un JSON {"note": entier de 1 à 5}, sinon None (3.9 ou true ne sont pas arrondis)."""
    try:
        note = json.loads(brut)["note"]
    except (ValueError, KeyError, TypeError):
        return None
    return note if isinstance(note, int) and not isinstance(note, bool) and 1 <= note <= 5 else None


def lire_decision(j: dict):
    """Note de 1 à 5 (espérance, donc décimale) tirée du niveau 0 à 4 d'un modèle de décision, sinon None."""
    try:
        note = j["answers"]["note"]["score"] + 1
    except (KeyError, TypeError):
        return None
    return round(note, 3) if 1 <= note <= 5 else None


def noter(session, modele: str, texte: str, cle: str | None) -> dict:
    """Un appel ; nouvel essai sur 429, 5xx, erreur réseau ou réponse 200 mal formée (attente doublée à chaque fois)."""
    corps = {"model": modele, "temperature": TEMPERATURE, "response_format": FORMAT, **MODELES[modele]["params"],
             "messages": [{"role": "system", "content": CONSIGNE}, {"role": "user", "content": texte}]}
    decision = MODELES[modele].get("decision", False)
    if decision:
        corps = {"model": modele, "state": texte, **MODELES[modele]["params"]}
    entetes = {"Authorization": f"Bearer {cle}"} if cle else {}
    attente, erreur = 5, None
    for _ in range(ESSAIS):
        t0 = time.time()
        try:
            r = session.post(URL_DECISION if decision else URL, json=corps, headers=entetes, timeout=120)
            if r.status_code == 429 or r.status_code >= 500:
                erreur = f"HTTP {r.status_code}"
            elif r.status_code != 200:
                return {"erreur": f"HTTP {r.status_code} : {r.text[:200]}"}
            else:
                j = r.json()
                brut = json.dumps(j["answers"]) if decision else j["choices"][0]["message"]["content"]
                u = j.get("usage") or {}
                res = {"brut": brut, "duree_s": round(time.time() - t0, 2),
                       "prompt_tokens": u.get("prompt_tokens", u.get("input_tokens", 0)),
                       "completion_tokens": u.get("completion_tokens", u.get("output_tokens", 0)),
                       "reasoning_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0),
                       "note_llm": lire_decision(j) if decision else lire_note(brut)}
                if res["note_llm"] is None:
                    res["erreur"] = "réponse illisible"
                return res
        except requests.RequestException as e:
            erreur = type(e).__name__
        except (ValueError, KeyError, IndexError, TypeError) as e:  # 200 sans « choices » exploitable
            erreur = f"réponse mal formée ({type(e).__name__})"
        time.sleep(attente)
        attente *= 2
    return {"erreur": f"{erreur} après {ESSAIS} essais"}


def executer_modele(modele: str, avis: pd.DataFrame, sortie: Path, cle: str | None, paralleles: int,
                    anonyme: bool) -> None:
    fichier = fichier_reponses(sortie, modele)
    faits = deja_notes(fichier)
    a_faire = avis[[(i, e) not in faits for i, e in zip(avis["_id"], avis["empreinte"])]]
    print(f"{modele} ({fichier.name}) : {len(avis)} avis, {len(avis) - len(a_faire)} déjà notés, "
          f"{len(a_faire)} à faire", flush=True)
    verrou, compte, refus, d_affilee = threading.Lock(), [0], threading.Event(), [0]
    session = requests.Session()

    def un(ligne):
        if refus.is_set():
            return
        res = {"_id": ligne["_id"], "empreinte": ligne["empreinte"], **noter(session, modele, ligne["texte_envoye"], cle)}
        erreur = str(res.get("erreur", ""))
        with verrou:
            d_affilee[0] = d_affilee[0] + 1 if erreur.startswith("HTTP 4") else 0
            if erreur.startswith(REFUS_CLE) or d_affilee[0] >= MAX_4XX_D_AFFILEE:
                refus.set()
            with fichier.open("a", encoding="utf-8") as f:
                f.write(json.dumps(res, ensure_ascii=False) + "\n")
            compte[0] += 1
            if compte[0] % 100 == 0 or compte[0] == len(a_faire):
                print(f"  {compte[0]}/{len(a_faire)}", flush=True)
        if anonyme:
            time.sleep(31)

    lignes = [r for _, r in a_faire.iterrows()]
    if anonyme:
        for ligne in lignes:
            un(ligne)
    else:
        with ThreadPoolExecutor(paralleles) as ex:
            list(ex.map(un, lignes))
    if refus.is_set():
        raise ArretModele(f"{modele} arrêté : clé refusée (401/403) ou {MAX_4XX_D_AFFILEE} erreurs 4xx d'affilée, "
                          f"cf. le champ « erreur » de {fichier.name}")


def sans_nan(x):
    """NaN (Spearman indéfini : un seul avis, notes toutes égales) -> None, pour un JSON valide."""
    if isinstance(x, dict):
        return {k: sans_nan(v) for k, v in x.items()}
    return None if isinstance(x, float) and math.isnan(x) else x


def bilan(modele: str, avis: pd.DataFrame, sortie: Path) -> dict:
    toutes = lire_reponses(fichier_reponses(sortie, modele))
    # Coût : toutes les réponses facturées de ces avis, y compris illisibles ou d'un lancement précédent
    facturees = toutes[toutes["_id"].isin(avis["_id"])]
    jetons = {c: int(pd.to_numeric(facturees[c]).fillna(0).sum())
              for c in ("prompt_tokens", "completion_tokens", "reasoning_tokens")}
    # Mesure : dernière réponse par avis (une relance peut avoir réussi après un échec)
    rep = toutes.drop_duplicates(["_id", "empreinte"], keep="last")
    v = avis.merge(rep, on=["_id", "empreinte"], how="left", indicator=True)
    repondus = v[v["_merge"] == "both"]
    ok = repondus.dropna(subset=["note_llm"]).copy()
    ok["sentiment_note"] = ok["note_llm"].astype(float)
    ok["sentiment"] = ok["note_llm"].map(  # round : note décimale de clef-flash
        lambda n: "negatif" if round(n) <= 2 else "neutre" if round(n) == 3 else "positif")
    prix_e, prix_s = MODELES[modele]["prix"]
    res = {"modele": modele, "configuration": fichier_reponses(sortie, modele).stem, "avis": int(len(avis)),
           "notes": int(len(ok)), "echecs": int(len(repondus) - len(ok)), "non_traites": int(len(v) - len(repondus)),
           "jetons_entree": jetons["prompt_tokens"], "jetons_sortie": jetons["completion_tokens"],
           "jetons_reflexion": jetons["reasoning_tokens"],
           "cout_eur": round((jetons["prompt_tokens"] * prix_e + jetons["completion_tokens"] * prix_s) / 1e6, 4),
           "duree_mediane_s": float(pd.to_numeric(ok["duree_s"]).median()) if len(ok) else None}
    if len(ok) >= 2:
        res |= valider_notes(ok)
    return sans_nan(res)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--lac", type=Path, default=RACINE / "data" / "lac")
    p.add_argument("--sortie", type=Path, default=RACINE / "data" / "banc_sentiment")
    p.add_argument("--modeles", default=",".join(MODELES), help="noms séparés par des virgules")
    p.add_argument("--echantillon", type=int, help="nombre d'avis tirés au hasard (graine --graine)")
    p.add_argument("--graine", type=int, default=42)
    p.add_argument("--paralleles", type=int, default=5)
    p.add_argument("--max-caracteres", type=int, default=2000, help="texte envoyé tronqué à cette longueur")
    p.add_argument("--anonyme", action="store_true", help="sans clé : 1 requête toutes les 31 s")
    args = p.parse_args()

    modeles = [m.strip() for m in args.modeles.split(",") if m.strip()]
    inconnus = [m for m in modeles if m not in MODELES]
    if inconnus:
        p.error(f"modèles inconnus : {inconnus} (connus : {', '.join(MODELES)})")
    cle = cle_api()
    if not cle and not args.anonyme:
        raise SystemExit("OVH_AI_ENDPOINTS_KEY absente (db/.env ou environnement) ; --anonyme pour un essai sans clé")
    avis = avis_notes(args.lac, args.max_caracteres)
    if args.echantillon:
        avis = avis.sample(min(args.echantillon, len(avis)), random_state=args.graine).reset_index(drop=True)
    print(f"{len(avis)} avis notés en français : {avis['source'].value_counts().to_dict()}")
    args.sortie.mkdir(parents=True, exist_ok=True)

    fichier_res = args.sortie / "resultats.json"
    anciens = json.loads(fichier_res.read_text(encoding="utf-8")) if fichier_res.exists() else []
    resultats = {r["modele"]: r for r in anciens}
    for modele in modeles:
        try:
            executer_modele(modele, avis, args.sortie, None if args.anonyme else cle, args.paralleles, args.anonyme)
        except ArretModele as e:
            print(e, flush=True)
        resultats[modele] = bilan(modele, avis, args.sortie)
    fichier_res.write_text(json.dumps(list(resultats.values()), indent=2, ensure_ascii=False, allow_nan=False),
                           encoding="utf-8")

    print(f"\n{'modèle':38} {'notés':>6} {'échecs':>6} {'Spearman':>8} {'polarité':>8} {'hors neutres':>12} "
          f"{'coût €':>7} {'s/appel':>7}")
    for r in (resultats[m] for m in modeles):
        print(f"{r['modele']:38} {r['notes']:>6} {r['echecs']:>6} {r.get('spearman_sentiment_note', '-')!s:>8} "
              f"{r.get('accord_polarite', '-')!s:>8} {r.get('accord_polarite_hors_neutres', '-')!s:>12} "
              f"{r['cout_eur']:>7} {r['duree_mediane_s']!s:>7}")
    print("référence distilcamembert (nlp.py, corpus de Lorentin) : Spearman 0,756")


if __name__ == "__main__":
    main()
