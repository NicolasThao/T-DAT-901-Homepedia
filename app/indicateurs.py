"""
Les 20 indicateurs de l'app : catalogue, format d'affichage et valeurs par territoire. Sans Streamlit : testable seul.

Un indicateur est soit entièrement réel (lu dans PostgreSQL), soit entièrement d'exemple (inventé, tant que sa table
n'est pas remplie) : jamais un mélange des deux. `Tableau.exemples` donne la liste des indicateurs d'exemple ; tout ce
qui s'affiche ou s'exporte doit la respecter. Une zone sans donnée réelle vaut NaN, elle n'est jamais complétée.
"""

import random
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

import donnees

SEUIL_VENTES = SEUIL_AVIS = 30  # en dessous, pas de valeur (mêmes seuils que les pages Prix et Avis)


@dataclass(frozen=True)
class Indicateur:
    cle: str
    theme: str
    nom: str
    unite: str
    sens: int  # 1 : plus c'est haut, mieux c'est ; -1 : l'inverse ; 0 : ni l'un ni l'autre
    definition: str
    lecture: str  # comment lire la valeur, affiché après la définition
    decimales: int = 0
    signe: bool = False


INDICATEURS = [Indicateur(*i) for i in [
    ("prix", "Prix", "Prix au m²", "€/m²", 0, "Prix médian : la moitié des ventes se fait en dessous, l’autre au-dessus.",
     "Plus il est haut, plus acheter coûte cher. Il compare des zones, pas des logements précis."),
    ("evo", "Prix", "Évolution sur un an", "%", 1, "Variation du prix au m² par rapport à l’année précédente.",
     "Au-dessus de 0, les prix montent. En dessous, ils baissent.", 1, True),
    ("disp", "Prix", "Dispersion des prix", "%", -1,
     "Écart entre le quart des ventes le moins cher et le quart le plus cher, rapporté au prix médian.",
     "Forte : d’un logement à l’autre, le m² se paie très différemment. Faible : les prix sont homogènes."),
    ("bien", "Prix", "Prix d’un bien", "€", 0, "Prix médian d’un logement vendu, toutes surfaces confondues.",
     "C’est le budget à prévoir pour un achat typique dans la zone."),
    ("surf", "Prix", "Surface", "m²", 0, "Surface médiane des logements vendus.",
     "Une grande surface signale souvent un marché de maisons."),
    ("vol", "Activité du marché", "Ventes sur un an", "", 1, "Ventes d’un seul logement retenues pour calculer le prix.",
     "Elles donnent la taille du marché. Les zones peuplées en ont forcément plus."),
    ("dens", "Activité du marché", "Densité des ventes", "pour 1 000 hab.", 1,
     "Ventes rapportées à la population, pour comparer grands et petits territoires.",
     "Élevée : le marché est actif. Faible : les biens changent rarement de mains.", 1),
    ("neuf", "Activité du marché", "Part du neuf", "%", 0, "Part des logements vendus sur plan, avant la fin des travaux, parmi les ventes.",
     "Élevée : la zone construit et se renouvelle.", 1),
    ("mais", "Activité du marché", "Part des maisons", "%", 0,
     "Part des maisons parmi les ventes, le reste étant des appartements.",
     "Proche de 100 % : marché de maisons. Proche de 0 % : marché d’appartements."),
    ("local", "Implantation", "Prix des locaux d’activité", "€/m²", -1,
     "Prix médian au m² des commerces, bureaux et locaux industriels vendus.",
     "Plus il est bas, moins l’achat d’un local coûte cher. Ce n’est pas un loyer."),
    ("terr", "Implantation", "Terrains à bâtir", "€/m²", -1, "Prix médian au m² des terrains à bâtir.",
     "Plus il est bas, moins le terrain pour construire coûte cher."),
    ("pop", "Population et revenus", "Population", "hab.", 1, "Nombre d’habitants.",
     "Elle donne la taille de la clientèle possible."),
    ("chom", "Population et revenus", "Chômage", "%", -1, "Part des actifs sans emploi, au recensement.",
     "Plus il est haut, plus l’emploi manque localement.", 1),
    ("nv", "Population et revenus", "Niveau de vie", "€/an", 1,
     "Revenu disponible médian par personne, ajusté à la taille du foyer.",
     "Plus il est haut, plus les habitants peuvent dépenser."),
    ("pauv", "Population et revenus", "Pauvreté", "%", -1, "Part des habitants sous le seuil de pauvreté.",
     "Plus elle est haute, plus il y a d’habitants aux revenus très modestes.", 1),
    ("eff", "Population et revenus", "Taux d’effort", "ans", -1,
     "Années de niveau de vie médian nécessaires pour payer un bien médian.",
     "6 ans veut dire : un logement médian coûte six fois le niveau de vie annuel d’une personne. Plus c’est haut, plus il est difficile d’acheter.", 1),
    ("pass", "Logement et risques", "Passoires thermiques", "%", -1,
     "Part des logements classés F ou G, parmi ceux qui ont un diagnostic.",
     "Ces logements coûtent cher à chauffer. Plus la part est haute, plus il y a de travaux à soutenir.", 1),
    ("reno", "Logement et risques", "Annonces à rénover", "%", 0, "Part des annonces Orpi qui signalent des travaux, estimée sur un échantillon : à environ 6 points près, 12 dans les petits départements.",
     "Élevée : des biens souvent moins chers, mais avec un budget travaux.", 1),
    ("arg", "Logement et risques", "Exposition aux argiles", "%", -1,
     "Part des maisons en zone d’exposition moyenne ou forte au retrait-gonflement des argiles.",
     "Ces sols bougent avec la sécheresse et peuvent fissurer les maisons. Plus la part est basse, mieux c’est."),
    ("avis", "Perception", "Avis positifs", "%", 1, "Part des avis d’habitants et de visiteurs au ton positif.",
     "Plus elle est haute, plus les avis en ligne parlent en bien du territoire."),
]]
PAR_CLE = {i.cle: i for i in INDICATEURS}
CLES = list(PAR_CLE)
THEMES = list(dict.fromkeys(i.theme for i in INDICATEURS))
SANS_DVF = {"57", "67", "68"}  # Moselle, Bas-Rhin, Haut-Rhin : ventes non publiées dans DVF
TIRES_DE_DVF = {"prix", "evo", "disp", "bien", "surf", "vol", "dens", "neuf", "mais", "local", "terr"}
COMPLEMENTAIRES = ("neuf", "local", "terr", "chom", "nv", "pauv", "eff", "pass", "reno", "arg")


@dataclass
class Tableau:
    """Une ligne par zone (index = code) : nom, region et les 20 indicateurs."""
    valeurs: pd.DataFrame
    annee: int
    exemples: frozenset = field(default_factory=frozenset)

    def libelle(self, cle):
        """Nom de colonne pour un tableau ou un export : la mention « exemple » suit la donnée hors de l'app."""
        i = PAR_CLE[cle]
        details = [d for d in (i.unite, "exemple" if cle in self.exemples else "") if d]
        return i.nom + (f" ({', '.join(details)})" if details else "")


# --- Format -------------------------------------------------------------------------------------

def nombre(v, decimales=0):
    return f"{v:,.{decimales}f}".replace(",", "\u202f").replace(".", ",").replace("-", "−")


def texte(cle, v, unite=True):
    i = PAR_CLE[cle]
    if v is None or pd.isna(v):
        return "Pas assez d’avis" if cle == "avis" else "Pas de données"
    signe = "+" if i.signe and round(v, i.decimales) > 0 else ""
    return signe + nombre(v, i.decimales) + (f"\u00a0{i.unite}" if unite and i.unite else "")


# --- Valeurs d'exemple ----------------------------------------------------------------------------

def _alea(code, cle):
    """Nombre entre 0 et 1, toujours le même pour une zone et un indicateur."""
    return random.Random(f"{code}#{cle}").random()


def _exemple(code, prix, population):
    """Valeurs inventées mais plausibles des indicateurs complémentaires (formules de la maquette)."""
    riche, urbain = np.clip((prix - 1000) / 4000, 0, 1), np.clip(population / 1_700_000, 0, 1)
    pauvrete = float(np.clip(15.5 - 5 * riche + 7 * _alea(code, "pauv"), 5, 34))
    return {
        "neuf": 2 + 7 * _alea(code, "neuf") + 4 * urbain + 3 * riche,
        "local": round((prix * (.52 + .42 * _alea(code, "local")) + 260) / 10) * 10,
        "terr": round(28 + 260 * riche + 55 * _alea(code, "terr")),
        "nv": round((20600 + 5600 * riche + 2300 * _alea(code, "nv")) / 10) * 10,
        "pauv": pauvrete,
        "chom": 5.2 + 3.2 * _alea(code, "chom") + (pauvrete - 12) * .14,
        "pass": 9 + 15 * _alea(code, "pass") - 3 * riche,
        "reno": 7 + 15 * _alea(code, "reno"),
        "arg": 8 + 74 * _alea(code, "arg"),
    }


# --- Assemblage -----------------------------------------------------------------------------------

def _dvf(niveau, codes, population, annee):
    """Indicateurs tirés des ventes. Sous SEUIL_VENTES ventes : seulement le nombre et la densité des ventes."""
    ventes = donnees.ventes(niveau, codes)
    lignes = {}
    for code in codes:
        prix, nb, q1, q3, bien, surface = ventes.get((code, "Tous", annee), (None, 0, None, None, None, None))
        ligne = {"vol": nb or np.nan}  # aucune vente : zone non couverte par DVF (Alsace, Moselle) ou commune sans vente
        if nb and population.get(code):
            ligne["dens"] = 1000 * nb / population[code]
        if nb >= SEUIL_VENTES:
            maisons, appartements = (ventes.get((code, t, annee), (None, 0))[1] for t in ("Maison", "Appartement"))
            ligne |= {"prix": prix, "bien": bien, "surf": surface, "mais": 100 * maisons / (maisons + appartements)}
            if q1 is not None and q3 is not None:
                ligne["disp"] = 100 * (q3 - q1) / prix
            avant, nb_avant, *_ = ventes.get((code, "Tous", annee - 1), (None, 0))
            if nb_avant >= SEUIL_VENTES:
                ligne["evo"] = 100 * (prix / avant - 1)
        lignes[code] = ligne
    return lignes


def tableau(niveau, parent=None):
    """Tableau des zones d'une échelle (toute la métropole, ou les communes du département `parent`)."""
    annee = next(iter(donnees.periodes()), None)  # None : prix pas encore calculés
    zones = donnees.territoires(niveau, parent)
    codes = [z["code"] for z in zones]
    population = donnees.population(niveau, parent)
    df = pd.DataFrame.from_dict(_dvf(niveau, codes, population, annee), orient="index").reindex(codes)
    df.insert(0, "nom", [z["nom"] for z in zones])
    df.insert(1, "region", [z["region"] for z in zones])
    df = df.reindex(columns=["nom", "region", *CLES])
    df["pop"] = pd.Series(population, dtype=float)
    # Pas assez d'avis par commune : l'indicateur s'arrête au département
    df["avis"] = pd.Series({} if niveau == "commune" else donnees.avis_positifs(niveau, SEUIL_AVIS), dtype=float)

    # Réel ou exemple : décidé à l'échelle des départements, donc pareil sur tous les écrans
    reels = donnees.complements("departement", annee, SEUIL_VENTES)
    exemples = {c for c in COMPLEMENTAIRES if c not in reels and c != "eff"}
    valeurs = donnees.complements(niveau, annee, SEUIL_VENTES) if reels else {}
    for cle in reels:
        df[cle] = pd.Series(valeurs.get(cle, {}), dtype=float)

    defaut = {}
    if exemples:
        if niveau == "region":  # une région d'exemple = moyenne de ses départements d'exemple
            deps = tableau("departement")
            for cle in exemples:
                d = deps.valeurs
                df[cle] = (d[cle] * d["pop"]).groupby(d["region"]).sum() / d.groupby("region")["pop"].sum()
        else:
            if niveau == "commune":
                defaut = donnees.ventes("departement", [parent]).get((parent, "Tous", annee), ())
            prix = df["prix"].fillna(defaut[0] if defaut else 2000)
            inventes = pd.DataFrame.from_dict(
                {c: _exemple(c, prix[c], df["pop"].fillna(0)[c]) for c in codes}, orient="index")
            for cle in exemples:
                df[cle] = inventes[cle]
    # Le taux d'effort dépend du niveau de vie : il est d'exemple si celui-ci l'est
    bien = df["bien"]
    if "nv" in exemples:
        exemples.add("eff")
        bien = bien.fillna(defaut[4] if defaut else 160_000)
    df["eff"] = bien / df["nv"]
    df[CLES] = df[CLES].astype(float)
    return Tableau(df, annee, frozenset(exemples))


def series_prix(codes):
    """DataFrame années x départements des prix au m² (NaN sous SEUIL_VENTES ventes)."""
    ventes = donnees.ventes("departement", codes)
    lignes = {(c, a): v[0] for (c, t, a), v in ventes.items() if t == "Tous" and v[1] >= SEUIL_VENTES}
    serie = pd.Series(lignes, dtype=float)
    return serie.unstack(level=0).sort_index() if len(serie) else pd.DataFrame()


def prix_par_pieces(code, annee, prix):
    """([(« T1 », prix au m²)], exemple ?). Vide si le département n'a pas de prix."""
    if pd.isna(prix):
        return [], False
    libelles = ["T1", "T2", "T3", "T4", "T5+"]
    reels = donnees.prix_par_pieces(code, annee)
    if reels:
        return [(n, p if nb >= SEUIL_VENTES else None) for n, (p, nb) in zip(libelles, reels)], False
    return [(n, prix * k) for n, k in zip(libelles, (1.32, 1.14, 1, .93, .88))], True
