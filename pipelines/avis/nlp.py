"""
Pipeline avis, étape NLP : argent/avis -> argent/avis_nlp (langue, sentiment, thèmes de chaque avis).

Étape Python, pas Spark : le modèle de sentiment (PyTorch) tourne sur CPU dans un seul processus. Dépendances :
pipelines/avis/requirements-nlp.txt. Lancement : python pipelines/avis/nlp.py [--lac data/lac] [--limite N]

1. Langue : mots-outils français vs anglais (fr, en, ou NULL si texte trop court / indécidable). Pas de modèle :
   la règle est lisible et suffit à écarter les posts de touristes en anglais.
2. Sentiment (textes en français seulement) : modèle pré-entraîné cmarkea/distilcamembert-base-sentiment
   (DistilCamemBERT affiné sur des avis en ligne notés de 1 à 5 étoiles). Sortie : probabilité de chaque classe,
   sentiment_note = espérance en étoiles (1 à 5), sentiment = négatif (classe 1-2), neutre (3), positif (4-5).
   Texte tronqué à 256 jetons (le début d'un avis porte l'essentiel ; 2 fois plus rapide que 512).
   Essayé et écarté : quantification int8 du modèle (2,5 fois plus rapide mais même classe que le modèle
   d'origine sur 23 % des textes seulement).
3. Thèmes : lexique de mots-clés par thème (THEMES), un avis peut en avoir plusieurs. Transparent et contrôlable ;
   pas de score de sentiment par thème à ce stade.

Lignes analysées : avis non vides et non doublons. Incrémental : un avis déjà analysé avec le même texte
(empreinte SHA-256 du texte et de VERSION_REGLES) n'est pas recalculé ; les résultats s'ajoutent par paquets dans argent/avis_nlp/ (un fichier
Parquet par paquet), on peut donc interrompre et relancer.

Validation : sur les avis qui ont une note donnée par l'habitant (villes-en-france, villesavivre), corrélation de
Spearman entre sentiment_note et la note, et accord de polarité ; écrite dans argent/avis_nlp_validation.json à
chaque lancement, avec le lot argent validé (spearman_sentiment_note NULL s'il n'y a aucun avis noté comparable).
"""

import argparse
import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parents[2]
MODELE = "cmarkea/distilcamembert-base-sentiment"
LONGUEUR_MAX = 256
PAQUET = 256
MOTS_MIN_LANGUE = 3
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


def empreinte(texte: str) -> str:
    return hashlib.sha256(f"{VERSION_REGLES}\n{texte}".encode("utf-8")).hexdigest()


def texte_complet(df: pd.DataFrame) -> pd.Series:
    morceaux = df[["texte", "points_positifs", "points_negatifs"]].fillna("")
    return (morceaux["texte"] + "\n" + morceaux["points_positifs"] + "\n" + morceaux["points_negatifs"]).str.strip()


def deja_faits(dossier: Path) -> pd.DataFrame:
    if not dossier.exists() or not any(dossier.glob("*.parquet")):
        return pd.DataFrame(columns=["_id", "empreinte"])
    # Dernière analyse seulement : c'est elle que lisent l'or et l'app, une plus ancienne ne compte pas comme faite
    nlp = pd.read_parquet(dossier, columns=["_id", "empreinte", "_date_analyse"])
    return nlp.sort_values("_date_analyse").drop_duplicates("_id", keep="last")[["_id", "empreinte"]]


def classifieur():
    from transformers import pipeline  # import tardif : lourd, inutile si tout est déjà analysé
    return pipeline("text-classification", model=MODELE, top_k=None, truncation=True, max_length=LONGUEUR_MAX)


def analyser(df: pd.DataFrame, clf) -> pd.DataFrame:
    sortie = df[["_id", "empreinte"]].copy()
    sortie["langue"] = df["texte_complet"].map(langue)
    sortie["themes"] = df["texte_complet"].map(themes)
    probas = [None] * len(df)
    fr = [i for i, l in enumerate(sortie["langue"]) if l == "fr"]
    if fr:
        res = clf(df["texte_complet"].iloc[fr].tolist(), batch_size=16)
        for i, r in zip(fr, res):
            probas[i] = {int(d["label"][0]): d["score"] for d in r}
    sortie["sentiment_note"] = [round(sum(k * p for k, p in pr.items()), 3) if pr else None for pr in probas]
    classe = [max(pr, key=pr.get) if pr else None for pr in probas]
    sortie["sentiment"] = [None if c is None else "negatif" if c <= 2 else "neutre" if c == 3 else "positif"
                           for c in classe]
    sortie["sentiment_confiance"] = [round(max(pr.values()), 3) if pr else None for pr in probas]
    sortie["modele"] = MODELE
    sortie["_date_analyse"] = datetime.now(timezone.utc)
    return sortie


def spearman(x: pd.Series, y: pd.Series) -> float:
    """Corrélation de Spearman = Pearson sur les rangs (rangs moyens pour les ex aequo) ; évite scipy."""
    return float(x.rank().corr(y.rank()))


def valider(lac: Path, avis: pd.DataFrame, a_jour: int) -> dict:
    """Écrit toujours le fichier, avec le lot argent validé : un ancien résultat ne peut pas resservir.
    Sans avis noté comparable, spearman_sentiment_note = None et le contrôle échoue."""
    lot = str(avis["_batch_id"].iloc[0]) if len(avis) else None
    dossier = lac / "argent/avis_nlp"
    v = pd.DataFrame(columns=["_id", "source", "note", "sentiment_note", "sentiment"])
    if dossier.exists() and any(dossier.glob("*.parquet")):
        nlp = pd.read_parquet(dossier).sort_values("_date_analyse").drop_duplicates("_id", keep="last")
        v = avis[["_id", "source", "note"]].merge(nlp[["_id", "sentiment_note", "sentiment"]], on="_id")
        v = v.dropna(subset=["note", "sentiment_note"])
    res = {"avis_a_jour": a_jour, "avis_notes_compares": int(len(v)), "spearman_sentiment_note": None, "_batch_id": lot,
           "date": datetime.now(timezone.utc).isoformat(timespec="seconds"), "modele": MODELE}
    if not v.empty:
        res |= valider_notes(v)
    fichier = lac / "argent/avis_nlp_validation.json"
    if fichier.is_dir():  # écrit par Spark (sentiment.py) lors d'un passage précédent
        shutil.rmtree(fichier)
    fichier.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    return res


def valider_notes(v: pd.DataFrame) -> dict:
    polarite_note = v["note"].map(lambda n: "negatif" if n <= 2 else "neutre" if n < 4 else "positif")
    return {
        "spearman_sentiment_note": round(spearman(v["sentiment_note"], v["note"]), 3),
        "accord_polarite": round(float((polarite_note == v["sentiment"]).mean()), 3),
        "accord_polarite_hors_neutres": round(float(
            (polarite_note == v["sentiment"])[(polarite_note != "neutre") & (v["sentiment"] != "neutre")].mean()), 3),
        "par_source": {s: {"n": int(len(g)), "spearman": round(spearman(g["sentiment_note"], g["note"]), 3)}
                       for s, g in v.groupby("source")},
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--lac", type=Path, default=RACINE / "data" / "lac")
    p.add_argument("--limite", type=int, help="nombre max d'avis à analyser dans ce lancement")
    args = p.parse_args()

    avis = pd.read_parquet(args.lac / "argent/avis")
    avis["source"] = avis["source"].astype(str)
    a = avis[~avis["texte_vide"] & ~avis["doublon"]].copy()
    a["texte_complet"] = texte_complet(a)
    a["empreinte"] = a["texte_complet"].map(empreinte)
    faits = deja_faits(args.lac / "argent/avis_nlp")
    cle_faits = set(zip(faits["_id"], faits["empreinte"]))
    a_faire = a[[(i, e) not in cle_faits for i, e in zip(a["_id"], a["empreinte"])]]
    if args.limite:
        a_faire = a_faire.head(args.limite)
    print(f"{len(a)} avis analysables, {len(cle_faits)} déjà analysés, {len(a_faire)} à faire")

    if len(a_faire):
        clf = classifieur()
        dossier = args.lac / "argent/avis_nlp"
        dossier.mkdir(parents=True, exist_ok=True)
        lot = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for n, debut in enumerate(range(0, len(a_faire), PAQUET)):
            paquet = analyser(a_faire.iloc[debut:debut + PAQUET], clf)
            paquet.to_parquet(dossier / f"{lot}-{n:05d}.parquet", index=False)
            print(f"  {min(debut + PAQUET, len(a_faire))}/{len(a_faire)}", flush=True)

    a_jour = len(a.merge(deja_faits(args.lac / "argent/avis_nlp"), on=["_id", "empreinte"]))
    res = valider(args.lac, avis, a_jour)
    print("validation :", json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
