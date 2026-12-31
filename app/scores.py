"""Classement « Où ouvrir » et fragilités « Où agir ». Sans Streamlit ni base : testable seul."""

import numpy as np
import pandas as pd

POIDS = ["Ignorer", "Un peu", "Important", "Décisif"]

# (indicateur, critère, sens, point fort, point à surveiller)
CRITERES = [
    ("dens", "Un marché actif", 1, "marché très actif", "peu de ventes"),
    ("local", "Des locaux abordables", -1, "locaux abordables", "locaux chers"),
    ("nv", "Le pouvoir d’achat", 1, "bon pouvoir d’achat", "revenus modestes"),
    ("pop", "Une clientèle nombreuse", 1, "clientèle nombreuse", "peu peuplé"),
    ("avis", "Des habitants satisfaits", 1, "habitants satisfaits", "avis mitigés"),
    ("arg", "Peu de risques argile", -1, "sols peu exposés", "sols argileux"),
]
# Poids conseillés par activité, dans l'ordre des critères
ACTIVITES = {
    "boulangeries": (2, 3, 1, 3, 1, 0),
    "salles de sport": (1, 3, 2, 3, 2, 0),
    "agences immobilières": (3, 1, 2, 2, 1, 1),
    "crèches": (1, 2, 3, 2, 3, 2),
}
PAR_REGION = 2  # ouvertures au plus par région quand on répartit le réseau

# (indicateur, nom, description, piste d'action, détail)
FRAGILITES = [
    ("pauv", "Pauvreté", "pauvreté", "Renforcer l’accompagnement de proximité",
     "Ouvrir ou étendre les permanences sociales là où elles manquent."),
    ("eff", "Taux d’effort", "logement trop cher pour les revenus", "Prioriser le logement abordable",
     "Orienter les prochains programmes vers la location sociale et l’accession aidée."),
    ("chom", "Chômage", "chômage", "Rapprocher l’emploi",
     "Vérifier la desserte en transports vers les bassins d’emploi voisins."),
    ("pass", "Passoires thermiques", "logements énergivores", "Cibler la rénovation énergétique",
     "Contacter en premier les propriétaires de logements classés F ou G."),
]
HORS_BUDGET = "hors budget"
SEUIL_FRAGILE = .7  # les 30 % de communes les plus touchées


def position(serie):
    """Place de chaque zone entre 0 (la plus basse) et 1 (la plus haute) ; NaN sans donnée."""
    return (serie.rank(method="min") - 1) / max(serie.notna().sum() - 1, 1)


def majuscule(phrase):
    return phrase[:1].upper() + phrase[1:]


def classement(df, poids, budget, nombre, repartir):
    """Note chaque zone sur 100 et retient les meilleures.

    Ajoute score, fort, faible, exclue (pourquoi la zone ne peut pas être classée, "" sinon) et rang (1 à `nombre`, NaN
    sinon). Une zone sans ventes, ou dont on ne peut pas vérifier le budget, n'est jamais classée. Un critère sans donnée pour une zone ne compte pas dans sa note, et
    c'est écrit dans `faible`.
    """
    places = pd.DataFrame({c: position(df[c]) if sens > 0 else 1 - position(df[c]) for c, _, sens, _, _ in CRITERES})
    p = pd.Series(dict(zip(places.columns, poids)), dtype=float)
    total = places.notna().mul(p).sum(axis=1)
    res = df.copy()
    res["score"] = np.floor(100 * places.mul(p).sum(axis=1) / total.where(total > 0) + .5).where(df["prix"].notna())
    res["exclue"] = np.select(
        [df["prix"].isna(), df["local"].isna(), df["local"] > budget, res["score"].isna()],
        ["pas de données de vente", "prix des locaux inconnu", HORS_BUDGET, "pas de données pour vos critères"], "")

    forts, faibles = [], []
    for code in df.index:
        vus = [(places.at[code, c], p[c], fort, faible) for c, _, _, fort, faible in CRITERES
               if p[c] > 0 and pd.notna(places.at[code, c])]
        bons = sorted((v for v in vus if v[0] >= .6), key=lambda v: -v[0] * v[1])[:2]
        forts.append(majuscule(", ".join(v[2] for v in bons) or "profil équilibré"))
        bas = min((v for v in vus if v[0] < .38), default=None, key=lambda v: v[0])
        notes = ["À surveiller : " + bas[3]] if bas else []
        if p["avis"] > 0 and pd.isna(places.at[code, "avis"]):
            notes.append("Pas assez d’avis, critère non compté")
        faibles.append(". ".join(notes))
    res["fort"], res["faible"] = forts, faibles

    res = res.sort_values(["score", "pop"], ascending=False, na_position="last")
    rangs, par_region = {}, {}
    for code, z in res.iterrows():
        if len(rangs) == nombre:
            break
        if z["exclue"] or (repartir and par_region.get(z["region"], 0) >= PAR_REGION):
            continue
        par_region[z["region"]] = par_region.get(z["region"], 0) + 1
        rangs[code] = len(rangs) + 1
    res["rang"] = pd.Series(rangs, dtype=float)
    return res


def fragilites(df, actives):
    """Ajoute nb_fragilites et une colonne frag_<clé> par fragilité active, puis trie : les plus touchées d'abord.
    Renvoie (tableau, {clé: seuil}). Une commune est fragile si elle est parmi les 30 % les plus touchées."""
    res, seuils = df.copy(), {}
    for cle, *_ in FRAGILITES:
        seuils[cle] = df[cle].quantile(SEUIL_FRAGILE)
        res[f"frag_{cle}"] = (df[cle] >= seuils[cle]) & (cle in actives)
    res["nb_fragilites"] = res[[f"frag_{c}" for c, *_ in FRAGILITES]].sum(axis=1)
    return res.sort_values(["nb_fragilites", "pop"], ascending=False), seuils


def classes(serie, n=6):
    """(bornes, rang de classe par zone) : n classes de même effectif ; NaN sans donnée."""
    valeurs = np.sort(serie.dropna().to_numpy())
    if not len(valeurs):
        return [], serie * np.nan
    bornes = sorted({float(valeurs[i * len(valeurs) // n]) for i in range(1, n)})
    return bornes, serie.map(lambda v: np.searchsorted(bornes, v, side="right"), na_action="ignore")
