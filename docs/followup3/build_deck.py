"""
Follow-up 3 — génère Homepedia_Follow-up_3.pptx dans la mise en page du follow-up 2.

Les primitives (fond, texte, rect, entete…) et les couleurs viennent de ../followup2/build_deck.py, sans copie.
Chiffres : faits.json (faits.py). Écrans : captures/ (captures.py).
Usage : docs/followup2/.venv/Scripts/python docs/followup3/build_deck.py
"""
import importlib.util
import json
from pathlib import Path

from pptx import Presentation
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches

ICI = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("fu2", ICI.parent / "followup2" / "build_deck.py")
fu2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fu2)

F = json.loads((ICI / "faits.json").read_text(encoding="utf-8"))
SORTIE = ICI / "Homepedia_Follow-up_3.pptx"

fond, texte, rect, trait, image, notes = fu2.fond, fu2.texte, fu2.rect, fu2.trait, fu2.image, fu2.notes
n = fu2.n
BLEU, BLEU_CLAIR, ORANGE, VERT = fu2.BLEU, fu2.BLEU_CLAIR, fu2.ORANGE, fu2.VERT
BLANC, ENCRE, GRIS, FILET = fu2.BLANC, fu2.ENCRE, fu2.GRIS, fu2.FILET
TITRE, CORPS, LEGER = fu2.TITRE, fu2.CORPS, fu2.LEGER
L, H, MARGE, LARGEUR = fu2.L, fu2.H, fu2.MARGE, fu2.LARGEUR


def pied(slide, sombre=False):
    texte(slide, MARGE, H - Inches(0.55), Inches(6), Inches(0.3), "HOMEPEDIA_  ·  Follow-up 3",
          taille=12, police=CORPS, couleur=BLANC if sombre else GRIS).name = "chrome pied"


fu2.pied = pied  # entete() du follow-up 2 appelle pied()
entete = fu2.entete


def nouvelle(prs, dense=False):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    fond(s, BLANC)
    if dense:
        s._element.cSld.set("name", "dense")
    return s


# --- Slides --------------------------------------------------------------------------------

def s01_titre(prs):
    s = nouvelle(prs)
    fond(s, BLEU)
    fu2.carres_deco(s)
    texte(s, MARGE, Inches(2.5), Inches(10), Inches(1.6), [[("HOMEPEDIA", {}), ("_", {"couleur": ORANGE})]],
          taille=110, police=TITRE, couleur=BLANC)
    texte(s, MARGE, Inches(4.25), Inches(10), Inches(0.5),
          [[("< ", {"couleur": VERT}), ("EXPLORING HOUSING INSIGHTS", {}), (" />", {"couleur": VERT})]],
          taille=22, police=LEGER, couleur=BLANC)
    texte(s, MARGE, Inches(6.2), Inches(8), Inches(0.4), "Follow-up 3  ·  8 janvier 2027  ·  T-DAT-901",
          taille=16, police=CORPS, couleur=BLANC)
    notes(s, """
Bonjour. Point d'avancement Homepedia, troisième et dernier follow-up avant le rendu du 7 février 2027.
Plan : ce qu'on a fait de vos retours, les données et les pipelines qui tournent sur OVHcloud,
l'application et ses deux questions métier, puis ce qui reste jusqu'au rendu.
""")


def s02_etapes(prs):
    s = nouvelle(prs)
    entete(s, 2, "Où on en est", f"Les {F['etapes_sujet']} étapes du sujet sont en place")
    colonnes = [("COLLECTE", [f"{F['sources']} sources", "objectif atteint"]),
                ("BASES DE DONNÉES", ["PostgreSQL", "MongoDB"]),
                ("TRAITEMENT", ["Spark", "sur OVHcloud"]),
                ("VISUALISATION", [f"{F['indicateurs_app']} indicateurs", f"{F['ecrans']} écrans"])]
    gap = Inches(0.4)
    w = (LARGEUR - 3 * gap) / 4
    for i, (etape, etat) in enumerate(colonnes):
        x = MARGE + i * (w + gap)
        rect(s, x, Inches(3.0), w, Inches(0.09), remplissage=BLEU)
        texte(s, x, Inches(3.35), w, Inches(0.7), etape, taille=30, police=TITRE)
        texte(s, x, Inches(4.15), w, Inches(1.0), etat, taille=22, police=LEGER, couleur=GRIS)
    notes(s, f"""
Le sujet impose 4 étapes : collecte, organisation en bases, analyse big data, visualisation interactive.
- Collecte : {F['sources_fu2']} sources au follow-up 2, {F['sources']} aujourd'hui. C'est le nombre demandé par le sujet.
- Bases : PostgreSQL/PostGIS pour le tabulaire et le spatial, MongoDB pour les textes (annonces et avis).
- Big data : les pipelines prix et avis ont été exécutés en entier sur OVHcloud Data Platform.
- Visualisation : {F['ecrans']} écrans et {F['indicateurs_app']} indicateurs, tous calculés sur des données réelles.
""")


def s03_retours(prs):
    """Retours du follow-up 2 : même gabarit de lignes à filets que les fiches domaine."""
    s = nouvelle(prs, dense=True)
    entete(s, 3, "Vos retours du 20/11", "Ce qu'on a fait de vos retours")
    lignes = [
        ("Accélérer l'alimentation", "Pipelines prix et avis exécutés sur OVHcloud", True),
        ("Carte et filtres côte à côte", "Écran Carte refait, légende sous la carte", True),
        ("Changer d'année sans défiler", "Sélecteur en haut de la page Prix", True),
        ("Détail des données ailleurs", "Écran Données, avec export", True),
        ("Avis façon « Bien dans ma ville »", "Une note par thème sur la fiche", True),
        ("Lancement simple, serveur web", "D'ici le 17/01", False),
        ("Découvrir Airflow", "Fiche comparative d'ici le 17/01", False),
    ]
    y, h = Inches(2.1), Inches(0.62)
    for i, (retour, reponse, fait) in enumerate(lignes):
        trait(s, MARGE, y, L - MARGE, y, couleur=BLEU if i == 0 else FILET, epaisseur=1.5 if i == 0 else 1.0)
        rect(s, MARGE, y + h / 2 - Inches(0.08), Inches(0.16), Inches(0.16), remplissage=BLEU if fait else None,
             contour=None if fait else ORANGE, epaisseur=1.25)
        texte(s, MARGE + Inches(0.4), y, Inches(5.2), h, retour, taille=22, police=TITRE, ancre=MSO_ANCHOR.MIDDLE)
        texte(s, MARGE + Inches(5.8), y, LARGEUR - Inches(5.8), h, reponse, taille=18, police=LEGER,
              couleur=ENCRE if fait else ORANGE, ancre=MSO_ANCHOR.MIDDLE)
        y += h
    trait(s, MARGE, y, L - MARGE, y)
    notes(s, f"""
On est partis de vos retours du 20 novembre. Carré plein : fait. Carré vide : pas encore.
- Alimentation : c'était le point à accélérer. Le pipeline prix et le pipeline avis ont tourné en entier sur OVHcloud,
  avec leurs contrôles (slide 6).
- Visualisation : l'application a été refaite en {F['ecrans']} écrans. Carte et filtres côte à côte, légende sous la carte,
  année accessible sans défiler, tableau détaillé et export dans un écran à part.
- Avis : sur chaque fiche, une note par thème (sécurité, transports, commerces…) comme « Bien dans ma ville ».
- Déjà fait aussi : les bases n'utilisent plus les ports par défaut, et leur configuration est dans un fichier à part.
Il reste deux points, prévus d'ici le 17 janvier : un lancement en une commande derrière un serveur web, et la fiche Airflow.
""")


def s04_sources(prs):
    s = nouvelle(prs)
    entete(s, 4, "Collecte", f"{F['sources']} sources sur {F['sources']}")
    cases = ["Ventes DVF", "Référentiel géo", "Annonces Orpi", "Reddit", "Routard", "villes-en-france", "villesavivre",
             "INSEE recensement", "INSEE revenus", "INSEE équipements", "Diagnostics ADEME", "Risque argiles"]
    assert len(cases) == F["sources"]
    gap = Inches(0.25)
    cw, ch = (LARGEUR - 3 * gap) / 4, Inches(1.05)
    for i, nom in enumerate(cases):
        rang, col = divmod(i, 4)
        ancienne = i < F["sources_fu2"]
        x, y = MARGE + col * (cw + gap), Inches(2.3) + rang * (ch + gap)
        rect(s, x, y, cw, ch, remplissage=BLEU if ancienne else fu2.BLEU_PALE)
        texte(s, x + Inches(0.25), y, cw - Inches(0.4), ch, nom, taille=24, police=TITRE,
              couleur=BLANC if ancienne else ENCRE, ancre=MSO_ANCHOR.MIDDLE)
    for j, (couleur, libelle) in enumerate([(BLEU, "en novembre"), (fu2.BLEU_PALE, "depuis")]):
        x, y = MARGE + j * Inches(3.0), Inches(6.2)
        rect(s, x, y + Inches(0.06), Inches(0.22), Inches(0.22), remplissage=couleur)
        texte(s, x + Inches(0.35), y, Inches(2.6), Inches(0.4), libelle, taille=16, couleur=GRIS)
    notes(s, f"""
Le sujet demande une douzaine de sources, dont une textuelle. On en a {F['sources']}.
- Ventes DVF (DGFiP, publiées par Etalab) : {n(F['dvf_lignes'])} lignes, {n(F['dvf_ventes'])} ventes sur {F['annees_dvf']} ans.
- Référentiel geo.api.gouv.fr : {n(F['communes'])} communes et leurs contours.
- Annonces Orpi : {n(F['annonces'])} annonces, tirées au hasard, 100 logements au plus par département.
- Avis : {n(F['avis'])} textes venus de {F['sources_avis']} sources, Reddit, Routard, villes-en-france et villesavivre.
  Pour Reddit la collecte est partielle : 12 forums de villes sur 31, le service d'archives étant en panne.
- INSEE : recensement (population, chômage), revenus (niveau de vie, pauvreté) et équipements, pour {n(F['communes_insee'])} communes.
- ADEME : {n(F['dpe'])} diagnostics énergétiques. SDES : exposition des maisons au retrait-gonflement des argiles.
Toutes se rejoignent sur le code INSEE de la commune.
""")


def s05_architecture(prs):
    s = nouvelle(prs, dense=True)
    entete(s, 5, "Architecture des données", "Trois domaines remplissent les trois couches")
    x_lib, w_lib, gap = MARGE, Inches(1.9), Inches(0.6)
    w = (LARGEUR - w_lib - 2 * gap) / 3
    xs = [x_lib + w_lib + i * (w + gap) for i in range(3)]
    y_tete = Inches(2.15)
    for i, (nom, role, couleur) in enumerate(fu2.COUCHES):
        rect(s, xs[i], y_tete, w, Inches(0.09), remplissage=couleur)
        texte(s, xs[i], y_tete + Inches(0.2), w, Inches(0.35), nom, taille=20, police=TITRE, couleur=couleur)
        texte(s, xs[i], y_tete + Inches(0.55), w, Inches(0.3), role, taille=13, couleur=GRIS)
        if i < 2:
            texte(s, xs[i] + w, y_tete + Inches(0.15), gap, Inches(0.4), "→", taille=20, police=LEGER,
                  couleur=ORANGE, align=PP_ALIGN.CENTER)
    domaines = [
        ("Prix", [f"{n(F['dvf_lignes'])} lignes DVF", f"{n(F['dvf_ventes'])} ventes", "Prix, neuf, locaux, terrains"]),
        ("Texte", [f"{n(F['avis'])} avis, {n(F['annonces'])} annonces", "Textes rattachés à leur commune", "Sentiment, thèmes, travaux"]),
        ("Socio-éco", ["INSEE, ADEME, SDES", f"{n(F['communes_insee'])} communes", "Revenus, chômage, énergie, argiles"]),
    ]
    y, h = Inches(3.15), Inches(0.82)
    for r, (domaine, cellules) in enumerate(domaines):
        yr = y + r * h
        trait(s, MARGE, yr, L - MARGE, yr, couleur=BLEU if r == 0 else FILET, epaisseur=1.5 if r == 0 else 1.0)
        texte(s, x_lib, yr, w_lib, h, domaine, taille=24, police=TITRE, couleur=ENCRE, ancre=MSO_ANCHOR.MIDDLE)
        for i, cellule in enumerate(cellules):
            texte(s, xs[i], yr, w - Inches(0.1), h, cellule, taille=16, police=LEGER, couleur=ENCRE, ancre=MSO_ANCHOR.MIDDLE)
    trait(s, MARGE, y + 3 * h, L - MARGE, y + 3 * h)
    texte(s, MARGE, Inches(6.0), LARGEUR, Inches(0.45),
          [[("Croisement : ", {"police": TITRE, "couleur": BLEU}),
            ("le code INSEE relie les trois domaines, zone par zone", {})]], taille=20, police=LEGER)
    notes(s, f"""
C'est le même schéma qu'au follow-up 2, la différence est qu'il est maintenant rempli.
- Bronze : la donnée brute, conservée telle que reçue. Argent : nettoyée et rattachée à une commune. Or : les indicateurs lus par l'app.
- Rien n'est supprimé au nettoyage : une ligne douteuse est marquée, puis écartée du calcul.
- Les trois domaines se croisent dans une vue, une ligne par zone. Exemple : le taux d'effort divise le prix médian d'un bien
  (domaine prix) par le niveau de vie médian (domaine socio-éco).
- {F['controles_bdd']} contrôles automatiques vérifient les bases. Au 2 janvier, {F['controles_bdd_ok']} passent.
  {F['annonces_hors_france']} annonces sont situées à l'étranger : elles sont repérées et ne comptent dans aucun indicateur.
""")


def s06_cloud(prs):
    s = nouvelle(prs)
    entete(s, 6, "Plateforme cloud", "Nos pipelines tournent sur OVHcloud")
    colonnes = [
        ("PRIX", f"{F['ovh_prix_controles']} / {F['ovh_prix_controles']}", "contrôles", f"{F['ovh_prix_min']} min de calcul"),
        ("AVIS", f"{F['ovh_avis_controles']} / {F['ovh_avis_controles']}", "contrôles", f"{n(F['avis_analyses'])} avis analysés"),
        ("ANNONCES", n(F["annonces"]), "annonces", "collectées"),
    ]
    gap = Inches(0.9)
    w = (LARGEUR - 2 * gap) / 3
    for i, (etiquette, gros, petit, detail) in enumerate(colonnes):
        x = MARGE + i * (w + gap)
        rect(s, x, Inches(2.5), w, Inches(0.09), remplissage=BLEU)
        texte(s, x, Inches(2.8), w, Inches(0.4), etiquette, taille=16, couleur=ORANGE)
        texte(s, x, Inches(3.2), w, Inches(1.0), gros, taille=54, police=TITRE, couleur=BLEU)
        texte(s, x, Inches(4.2), w, Inches(0.9), [petit, detail], taille=20, police=LEGER, couleur=GRIS, interligne=1.1)
    trait(s, MARGE, Inches(5.5), L - MARGE, Inches(5.5))
    texte(s, MARGE, Inches(5.7), LARGEUR, Inches(0.5),
          [[("À venir : ", {"police": TITRE, "couleur": BLEU}), ("exécution planifiée", {})]], taille=22, police=LEGER)
    notes(s, f"""
Au follow-up 2, le pipeline prix était prêt mais lancé sur notre poste. Il tourne maintenant sur OVHcloud Data Platform.
- Prix : {F['ovh_prix_min']} min {F['ovh_prix_s']} s pour {n(F['dvf_lignes'])} lignes, le 31/12. On a recalculé les indicateurs en SQL de notre côté :
  {F['ovh_prix_ecarts']} écart sur {n(F['ovh_prix_lignes_comparees'])} lignes.
- Avis : bronze, argent, sentiment, or, puis {F['ovh_avis_controles']} contrôles, le 30/12. Le sentiment est donné par un modèle de langue
  hébergé chez OVHcloud, appelé depuis le pipeline.
- Annonces : le collecteur a tourné sur la plateforme et déposé son fichier dans le lac, à une requête par seconde.
Si un contrôle échoue, le pipeline s'arrête et l'application garde les données précédentes.
Aujourd'hui on lance ces pipelines à la main. L'exécution planifiée est la prochaine étape. Le domaine socio-éco tourne encore sur notre poste.
""")


def fiche(prs, numero, libelle, titre, lignes, indicateurs, dans_app, contenu_notes):
    """Fiche domaine du follow-up 2 ; les carrés pleins signifient maintenant « dans l'app »."""
    fu2.fiche_pipeline(prs, numero, libelle, titre, lignes, [(i, True) for i in indicateurs], dans_app, contenu_notes)
    s = list(prs.slides)[-1]
    for forme in list(s.shapes):  # légende à deux états du follow-up 2 : il n'y a plus d'indicateur à ajouter
        if forme.has_text_frame and forme.text_frame.text == "existe, lancé à la main":
            forme.text_frame.paragraphs[0].runs[0].text = "dans l'application"
            y_plein = forme.top
        elif forme.has_text_frame and forme.text_frame.text == "à ajouter":
            y_vide = forme.top
            forme._element.getparent().remove(forme._element)
    for forme in list(s.shapes):
        if forme.left == MARGE and forme.width == Inches(0.13) and abs(forme.top - y_vide) < Inches(0.1):
            forme._element.getparent().remove(forme._element)
    assert y_plein < y_vide


def s07_prix(prs):
    fiche(prs, 7, "Domaine prix", "Domaine 1 : le marché immobilier local",
          [("OBJECTIF", "Niveau, dynamisme, dispersion et coût d'implantation de chaque marché"),
           ("ENTRÉE", "DVF Etalab 2022-2025 (logements, locaux, terrains), référentiel géo"),
           ("TRAITEMENT", "Regroupement par vente, filtres, agrégats Spark par zone, type et année")],
          ["Prix au m², évolution", "Dispersion des prix", "Prix d'un bien, surface", "Ventes, densité", "Prix du T1 au T5+",
           "Part du neuf, maisons", "Locaux d'activité au m²", "Terrains à bâtir"],
          "Carte, fiche territoire, classement des zones où ouvrir",
          f"""
Au follow-up 2, la moitié des indicateurs de ce domaine restait à ajouter. Ils sont tous dans l'application.
- {n(F['dvf_lignes'])} lignes DVF deviennent {n(F['dvf_ventes'])} ventes, puis {n(F['indicateurs_prix'])} indicateurs de prix
  et {n(F['indicateurs_marche'])} lignes d'indicateurs de marché (neuf, locaux, terrains).
- Les locaux d'activité au m² servent directement la question « où ouvrir ».
- Sous {F['seuil']} ventes, l'application n'affiche pas de prix : mieux vaut une zone vide qu'un chiffre fragile.
- Limite à connaître : DVF ne couvre pas la Moselle, le Bas-Rhin et le Haut-Rhin. Ces départements sont hachurés sur la carte.
""")


def s08_texte(prs):
    fiche(prs, 8, "Domaine texte", "Domaine 2 : ce que disent les habitants",
          [("OBJECTIF", "Qualifier la perception des territoires et l'état des logements"),
           ("ENTRÉE", f"{n(F['avis'])} avis ({F['sources_avis']} sources), {n(F['annonces'])} annonces Orpi"),
           ("TRAITEMENT", "Langue, thèmes, sentiment par un modèle de langue, puis agrégats par zone")],
          ["Avis positifs", "Note par thème", "Nuage de mots", "Notes d'habitants", "Annonces à rénover"],
          "Carte, fiche territoire, critère « habitants satisfaits »",
          f"""
C'est le domaine qui n'existait pas au follow-up 2.
- {n(F['avis_analyses'])} avis analysés, dont {n(F['avis_francais'])} en français, les seuls à recevoir un sentiment.
- Comment on a vérifié le modèle : sur {n(F['avis_notes_compares'])} avis où l'habitant a aussi mis une note, le sentiment et la note
  vont dans le même sens (corrélation de Spearman {str(F['avis_spearman']).replace('.', ',')}). Cela ne dit rien de Reddit ni du Routard, qui n'ont pas de note.
- Annonces à rénover : on cherche dans la description les phrases qui annoncent des travaux. La valeur est connue à environ 6 points près
  par département : seuls les gros écarts ont un sens.
- Couverture : {F['departements_avis']} départements ont au moins {F['seuil']} avis analysés, {F['departements_a_renover']} ont au moins {F['seuil']} annonces.
  Ailleurs, l'application écrit qu'il n'y a pas assez de données.
""")


def s09_socio(prs):
    fiche(prs, 9, "Domaine socio-éco", "Domaine 3 : socio-éco et risques",
          [("OBJECTIF", "Répondre aux deux questions métier : franchises et inégalités"),
           ("ENTRÉE", "INSEE (recensement, revenus, équipements), DPE ADEME, argiles SDES"),
           ("TRAITEMENT", "Une ingestion par source, jointure INSEE, croisement avec les prix")],
          ["Population, chômage", "Niveau de vie", "Pauvreté", "Taux d'effort", "Passoires thermiques", "Exposition aux argiles",
           "Score d'implantation"],
          "Écrans Où ouvrir et Où agir, carte, comparaison de zones",
          f"""
Ce domaine était prévu pour la fin janvier, il est déjà dans l'application.
- INSEE : {n(F['communes_insee'])} communes sur {n(F['communes'])}.
- ADEME : {n(F['dpe'])} diagnostics, {str(F['dpe_passoires_pct']).replace('.', ',')} % de passoires (classes F et G).
- Argiles : {n(F['maisons_argiles'])} maisons en zone d'exposition moyenne ou forte. C'est la question climat du sujet.
- Un changement par rapport au plan : l'écart de revenus D9/D1 n'est pas publié par l'INSEE à la commune. On l'a remplacé par le taux de pauvreté.
- Le score d'implantation combine les critères avec des poids que l'utilisateur règle lui-même.
""")


def s10_application(prs):
    s = nouvelle(prs)
    entete(s, 10, "Application", "Six écrans pour deux questions métier")
    ecrans = [("Où ouvrir", "Classer les zones", True), ("Où agir", "Repérer les fragilités", True),
              ("Carte", f"{F['indicateurs_app']} indicateurs", False), ("Fiche", "Une zone en détail", False),
              ("Comparer", "Jusqu'à cinq zones", False), ("Données", "Exporter", False)]
    assert len(ecrans) == F["ecrans"]
    gap = Inches(0.6)
    w = (LARGEUR - 2 * gap) / 3
    for i, (titre, detail, question) in enumerate(ecrans):
        rang, col = divmod(i, 3)
        x, y = MARGE + col * (w + gap), Inches(2.45) + rang * Inches(2.05)
        rect(s, x, y, w, Inches(0.09), remplissage=ORANGE if question else BLEU)
        texte(s, x, y + Inches(0.3), w, Inches(0.8), titre, taille=40, police=TITRE, couleur=ORANGE if question else BLEU)
        texte(s, x, y + Inches(1.05), w, Inches(0.5), detail, taille=20, police=LEGER, couleur=GRIS)
    notes(s, f"""
Au follow-up 2 il y avait une page, la carte. L'application a maintenant {F['ecrans']} écrans.
En orange, les deux questions métier du sujet qu'on a choisies :
- Où ouvrir les prochaines franchises de mon entreprise ?
- Comment réduire les inégalités dans mon département ?
En bleu, les écrans qui servent à vérifier et à creuser. Chaque indicateur a une bulle qui dit ce qu'il mesure et comment le lire.
Les {F['indicateurs_app']} indicateurs sont tous calculés sur des données réelles. {F['tests_app']} tests vérifient l'application.
""")


def demo(prs, numero, libelle, titre, capture, gros, legende, suite, contenu_notes):
    """Gabarit démo du follow-up 2 : l'écran à gauche, un chiffre et une phrase à droite."""
    s = nouvelle(prs)
    entete(s, numero, libelle, titre)
    pic = image(s, ICI / "captures" / f"{capture}.png", MARGE, Inches(2.0), Inches(7.8), Inches(4.65))
    x = pic.left + pic.width + Inches(0.5)
    w = L - MARGE - x
    texte(s, x, Inches(2.2), w, Inches(1.2), gros, taille=66, police=TITRE, couleur=BLEU)
    texte(s, x, Inches(3.4), w, Inches(1.3), legende, taille=20, police=LEGER, couleur=ENCRE, interligne=1.05)
    fu2.soulignement(s, x, Inches(5.1))
    texte(s, x, Inches(5.35), w, Inches(1.2), suite, taille=24, police=TITRE, couleur=ORANGE)
    notes(s, contenu_notes)


def s11_ouvrir(prs):
    demo(prs, 11, "Démo", "Où ouvrir mes 10 prochaines boulangeries ?", "ouvrir", "63 / 100", "La Sarthe arrive en tête avec ces réglages",
         "Bascule sur l'application →", """
[BASCULER SUR L'APP, http://localhost:8511, déroulé dans docs/followup3/demo.md]
1. La question se lit dans le titre : nombre d'ouvertures et type de commerce se règlent là.
2. À gauche, ce qui compte pour l'utilisateur. Ici, des locaux abordables et une clientèle nombreuse.
3. La Sarthe est première, suivie de la Loire-Atlantique et du Var. Chaque zone dit pourquoi elle est là et ce qu'il faut surveiller.
4. Bouger un curseur : le classement et la carte changent tout de suite.
5. Les zones hachurées dépassent le budget ou n'ont pas de données, elles ne sont pas classées.
Le score aide à choisir où regarder, il ne remplace pas une étude de marché.
Si la démo ne répond pas : rester sur cette capture, puis passer aux deux suivantes.
""")


def s12_agir(prs):
    demo(prs, 12, "Démo", "Comment réduire les inégalités dans l'Hérault ?", "agir", "64", "communes sur 341 fragiles sur au moins deux indicateurs",
         "Commencer par Mèze", """
1. On choisit un département, ici l'Hérault.
2. Une commune est dite fragile sur un indicateur quand elle fait partie des 30 % les plus touchées du département.
3. 64 communes sur 341 cumulent au moins deux fragilités, 634 641 habitants y vivent.
4. L'écran propose par où commencer, et des pistes pour chaque commune : Mèze cumule pauvreté, taux d'effort et chômage.
Limite affichée à l'écran : l'INSEE ne publie pas tout pour les petites communes. La pauvreté est connue pour 114 communes sur 341.
Une commune sans donnée peut donc être plus fragile qu'affiché.
""")


def s13_fiche(prs):
    demo(prs, 13, "Démo", "Une fiche par territoire, du prix aux avis", "fiche", "7,4 ans", "de niveau de vie pour acheter un bien médian dans l'Hérault",
         "Tout sur une page", """
1. Trois réponses en une phrase : est-ce le moment d'acheter, est-ce un bon endroit où ouvrir, peut-on s'y loger.
2. Le prix au m² depuis 2022, comparé à la médiane des départements : 3 254 €/m² contre 1 973 en 2025.
3. Le prix du T1 au T5 et plus.
4. En descendant : 1 596 avis analysés, 48 % positifs, avec une note par thème. Point fort culture et loisirs, point faible propreté.
5. Plus bas encore, tous les indicateurs, avec la place du département parmi les autres, et la fiche à télécharger.
""")


def s14_feuille_de_route(prs):
    s = nouvelle(prs)
    entete(s, 14, "Feuille de route", "Un mois pour fiabiliser et documenter")
    paliers = [("08/01 – 17/01", "Automatiser", "Pipelines planifiés, lancement en une commande"),
               ("18/01 – 31/01", "Compléter", "Socio-éco sur OVHcloud, avis Reddit"),
               ("01/02 – 07/02", "Rendu", "Gel, documentation"),
               ("09/02", "Soutenance", "Répétition avant")]
    y = Inches(3.5)
    trait(s, MARGE, y, L - MARGE, y, couleur=ENCRE, epaisseur=1.5)
    texte(s, MARGE, y - Inches(0.75), Inches(3), Inches(0.4), [[("▼ ", {"taille": 12}), ("Aujourd'hui · 08/01", {})]],
          taille=16, couleur=ORANGE)
    w = LARGEUR / 4
    for i, (dates, titre, detail) in enumerate(paliers):
        x = MARGE + i * w
        rect(s, x, y - Inches(0.1), Inches(0.2), Inches(0.2), remplissage=ORANGE if i >= 2 else BLEU)
        texte(s, x, y + Inches(0.4), w - Inches(0.3), Inches(0.4), dates, taille=16, couleur=BLEU)
        texte(s, x, y + Inches(0.9), w - Inches(0.3), Inches(0.6), titre, taille=28, police=TITRE)
        texte(s, x, y + Inches(1.6), w - Inches(0.3), Inches(1.0), detail, taille=19, police=LEGER, couleur=GRIS)
    notes(s, """
Les trois domaines annoncés au follow-up 2 sont dans l'application. Le mois qui reste sert à fiabiliser, pas à ajouter des écrans.
1. 08/01 – 17/01 : exécution planifiée des pipelines prix et avis, lancement de l'application en une commande derrière un serveur web,
   fiche comparative sur Airflow.
2. 18/01 – 31/01 : pipeline socio-éco porté sur OVHcloud comme les deux autres, et suite de la collecte Reddit si le service d'archives revient.
3. 01/02 – 07/02 : plus de nouvelle fonction. Documentation (schéma, méthode de nettoyage, modèle de sentiment) et rendu le 7 février.
4. 09/02 : soutenance.
Merci. Vos questions ?
""")


def main():
    prs = Presentation()
    prs.slide_width, prs.slide_height = L, H
    for f in (s01_titre, s02_etapes, s03_retours, s04_sources, s05_architecture, s06_cloud, s07_prix, s08_texte, s09_socio,
              s10_application, s11_ouvrir, s12_agir, s13_fiche, s14_feuille_de_route):
        f(prs)
    prs.save(SORTIE)
    print(f"-> {SORTIE.name} ({len(prs.slides)} slides)")


if __name__ == "__main__":
    main()
