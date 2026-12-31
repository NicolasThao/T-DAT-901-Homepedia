"""Mots qui reviennent dans les avis : lexique, comptage et ton. Sans Streamlit, testable seul.

Les mots les plus fréquents d'un avis brut sont « merci », « bonjour », « cherche » : on compte donc une liste choisie
d'expressions sur le cadre de vie, rangées par thème. Un mot compte une fois par avis, quel que soit le nombre de
répétitions.
"""

import re
from functools import lru_cache

# {thème de donnees.THEMES: {mot affiché: motif d'un mot entier}}, sans accents ni majuscules. "" : voir EXPRESSIONS
LEXIQUE = {
    "logement": {"loyer": r"loyers?", "appartement": r"apparts?|appartements?", "maison": r"maisons?", "studio": r"studios?",
                 "colocation": r"coloc(?:ation)?s?", "immobilier": r"immobiliere?s?", "trop cher": "",
                 "propriétaire": r"proprietaires?", "logement social": r"hlm"},
    "transports": {"métro": r"metros?", "tramway": r"tram(?:way)?s?", "bus": r"bus", "train": r"trains?|ter|tgv",
                   "gare": r"gares?", "vélo": r"velos?", "voiture": r"voitures?", "stationnement": r"parkings?|stationnement",
                   "bouchons": r"bouchons?|embouteillages?", "pistes cyclables": "",
                   "circulation": r"circulation", "aéroport": r"aeroport"},
    "ecoles": {"école": r"ecoles?", "lycée": r"lycees?", "collège": r"colleges?", "université": r"universites?|facs?",
               "étudiants": r"etudiante?s?", "crèche": r"creches?"},
    "ambiance": {"ambiance": r"ambiance", "vivant": "", "dynamique": r"dynamiques?", "convivial": r"convivia(?:l|le|ux|lite)",
                 "voisins": r"voisins?|voisinage", "village": r"villages?", "touristes": r"touristes?|touristiques?",
                 "centre-ville": "", "banlieue": r"banlieues?", "associations": r"associations?|associatif",
                 "accueillant": r"accueillante?s?", "qualité de vie": ""},
    "emploi": {"emploi": r"emplois?", "travail": r"travail|boulot", "chômage": r"chomage|chomeurs?", "entreprises": r"entreprises?",
               "salaires": r"salaires?"},
    "commerces": {"commerces": r"commerces?|magasins?|boutiques?", "restaurants": r"restaurants?|restos?", "bars": r"bars?",
                  "cafés": r"cafes?", "marché": "",
                  "supermarché": r"supermarches?|supermarkets?", "boulangerie": r"boulanger(?:ie|ies|s)?"},
    "securite": {"sécurité": r"securite", "insécurité": r"insecurite", "police": r"police|policiers?",
                 "agressions": r"agressions?|agressee?s?", "cambriolages": r"cambriol\w+", "drogue": r"drogues?|deale(?:rs?|urs?)|stupefiants?",
                 "vols": r"voleurs?", "incivilités": r"incivilites?", "délinquance": r"delinquan\w+"},
    "nature": {"parc": r"parcs?", "campagne": r"campagne", "nature": r"nature", "montagne": r"montagnes?", "plage": r"plages?",
               "mer": r"mer", "forêt": r"forets?", "espaces verts": r"verdure", "jardin": r"jardins?",
               "soleil": r"soleil|ensoleille\w*"},
    "bruit": {"calme": r"calmes?", "bruit": r"bruits?|bruyante?s?", "tranquille": r"tranquil\w+", "nuisances": r"nuisances?|tapage"},
    "culture_loisirs": {"sport": r"sports?|sporti\w+", "culture": r"culture|culturel(?:le|s|les)?", "musée": r"musees?",
                        "cinéma": r"cinemas?", "concerts": r"concerts?", "festival": r"festivals?", "piscine": r"piscines?",
                        "théâtre": r"theatres?", "randonnée": r"randonnees?|randos?", "patrimoine": r"patrimoine|monuments?"},
    "proprete": {"propreté": r"proprete", "saleté": r"sales?|salete|crade", "déchets": r"dechets?|poubelles?|ordures?",
                 "pollution": r"pollution|polluee?s?", "rats": r"rats?"},
    "sante": {"médecins": r"medecins?", "hôpital": r"hopita(?:l|ux)|chu", "pharmacie": r"pharmacies?", "santé": r"sante",
              "désert médical": ""},
}
# Motifs de plusieurs mots, en plus du motif ci-dessus. « marché » seul serait ambigu : « ça a marché », « bon marché »
EXPRESSIONS = {
    "trop cher": r"(?<!pas )(?<!moins )trop cher(?:e|s|es)?", "logement social": r"logements? socia(?:l|ux)", "stationnement": r"se garer",
    "pistes cyclables": r"pistes? cyclables?", "centre-ville": r"centre[- ]ville", "qualité de vie": r"(?:qualite|cadre) de vie",
    # l'adjectif, pas le verbe : « en vivant ici », « des personnes vivant à Paris »
    "vivant": r"(?<!en )(?<!y )(?<!gens )(?<!personnes )vivante?s?(?! (?:a|au|aux|dans|en|ici|seule?s?|sur)\b)",
    "marché": r"marches (?:de|du|couverts?|locaux)|(?:le|un|au|du|petit|grand) marche"
              r"(?! (?:immobilier|locatif|de l'immobilier|de la location|du travail|du logement|de l'emploi|noir|est tendu))", "vols": r"vols? (?:a (?:l|la|main)|de (?:velos?|voitures?|scooters?|telephones?|portables?))",
    "espaces verts": r"espaces? verts?", "propreté": r"propres? et|tres propres?", "désert médical": r"deserts? medica(?:l|ux)",
}
THEME_DU_MOT = {mot: theme for theme, mots in LEXIQUE.items() for mot in mots}
_SEULS = [(mot, re.compile(motif)) for mots in LEXIQUE.values() for mot, motif in mots.items() if motif]
_EXPRESSIONS = re.compile(r"\b(?:" + "|".join(f"({m})" for m in EXPRESSIONS.values()) + r")\b")
_ACCENTS = str.maketrans("àâäáãçéèêëîïíìôöóòõùûüúÿñ’", "aaaaaceeeeiiiiooooouuuuyn'")


def simplifier(texte):
    """Minuscules sans accents, apostrophes droites, sans la tournure « en train de » (rien à voir avec le rail)."""
    simple = texte.lower().translate(_ACCENTS).replace("œ", "oe")
    return re.sub(r"\ben train d(?:e\b|')", " ", simple)


@lru_cache(maxsize=None)  # le vocabulaire d'un corpus est petit devant son nombre de mots
def _mot_seul(jeton):
    return next((mot for mot, motif in _SEULS if motif.fullmatch(jeton)), None)


def mots_cites(texte):
    simple = simplifier(texte)
    cites = {_mot_seul(j) for j in set(re.findall(r"[a-z]+", simple))} - {None}
    noms = list(EXPRESSIONS)
    return cites | {noms[m.lastindex - 1] for m in _EXPRESSIONS.finditer(simple)}


def compter(avis):
    """[{mot, theme, avis, positifs, negatifs, ton}] du plus au moins cité ; `avis` : [(texte, sentiment)].

    Le ton est celui des avis qui citent le mot (la note porte sur l'avis entier, pas sur le mot) : « positif » si la
    moitié au moins sont positifs, « negatif » s'ils sont plus souvent négatifs que positifs, « partage » sinon.
    """
    compte = {}
    for texte, sentiment in avis:
        for mot in mots_cites(texte):
            c = compte.setdefault(mot, {"mot": mot, "theme": THEME_DU_MOT[mot], "avis": 0, "positifs": 0, "negatifs": 0})
            c["avis"] += 1
            c["positifs"] += sentiment == "positif"
            c["negatifs"] += sentiment == "negatif"
    for c in compte.values():
        c["ton"] = ("negatif" if c["negatifs"] > c["positifs"] else
                    "positif" if 2 * c["positifs"] >= c["avis"] else "partage")
    return sorted(compte.values(), key=lambda c: (-c["avis"], c["mot"]))
