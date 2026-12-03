# Point d'équipe — Homepedia, 19 novembre 2026 (veille du Follow-up 2)

> Pour : l'équipe. Ce que j'ai fait, ce que j'ai repris de votre travail, ce qui reste, et comment s'y mettre.
> Tous les chiffres viennent de la base (`docs/followup2/faits.json`) ou d'une commande rejouable.

## 1. En une phrase

Les 4 étapes du sujet tournent de bout en bout en local (collecte → bases → Spark → carte interactive) sur 4 ans de
ventes DVF, et le pipeline Spark du domaine prix est prêt pour OVHcloud Data Platform. **Il n'est pas encore déployé** :
c'est le premier chantier du palier qui commence le 23/11.

## 2. Ce qui est fait

| Étape du sujet | Ce qui existe | Preuve |
|---|---|---|
| Collecte | DVF géolocalisées Etalab 2022-2025 (15 708 373 lignes), référentiel geo.api.gouv.fr (communes, contours), 500 annonces Orpi scrapées | `db/telecharger_dvf.py`, `scraping/orpi/` |
| Bases | PostgreSQL/PostGIS (ventes, communes, contours, indicateurs) + MongoDB (annonces brutes) ; 5 593 305 ventes, qualité marquée (hors marché, prix douteux), jamais supprimée | `db/check.py` : **75/75 PASS** |
| Big data | Pipeline Spark en 3 étapes (bronze → argent → or, puis contrôles) : 274 820 indicateurs (médiane, quartiles, déciles, prix d'un bien, surface, nombre de ventes) par commune, département, région, type de bien et année | 22/22 contrôles du pipeline ; argent Spark = base actuelle, **0 écart** sur les 5,6 M ventes ; chaque indicateur recalculé en SQL, 0 écart |
| Visualisation | App Streamlit : carte région → département → commune, modes Prix et Évolution (2 années au choix), tableau triable et exportable avec les nouveaux indicateurs, provenance des chiffres affichée | `app/test_app.py` : **34 passed** |
| Cloud | Pipeline écrit au format « action PySpark » d'OVHcloud Data Platform, testé sous Spark 3.4 et 4.0 (mêmes résultats) ; procédure de déploiement, commandes OVHcloud Shell, script d'API `ovh/dp.sh` | `docs/deploiement_ovh.md` ; **déployé (MAJ 02/12)** |
| Deck FU2 | 13 slides, chiffres extraits de la base par script, vérifiés automatiquement | `docs/followup2/verif_deck.py` PASS |

Décisions prises (registre de décisions, résumé) :
- Spark tourne sur **OVHcloud Data Platform** (mode serverless : on ne paie que pendant les calculs).
- Priorité au **déploiement automatisé des pipelines** avant les nouvelles sources : ensuite, une source = une étape de plus.
- Données organisées en **3 domaines** (prix, texte, socio-éco) qui traversent **3 couches** bronze / argent / or.
- **Un seul projet OVH partagé à 4**, sur le voucher de Nicolas ; vos projets perso servent de bac à sable.
- Le lac est un **bucket** (un dossier par couche) ; l'app ne lit que PostgreSQL, l'or y est chargé seulement si les
  contrôles sont 100 % PASS. L'app ne dépend donc pas du cloud pour fonctionner.

## 3. Ce que j'ai repris de votre travail

La doc de conception du dépôt `AstroNey/Data` (RECAP, architecture, schéma v4, specs) est la **référence de
conventions** du projet. Ce qui en vient, et où c'est dans le code :

| Repris de la doc AstroNey/Data | Où dans T-DAT-901 |
|---|---|
| Architecture medallion (Landing → Bronze → Silver → Gold → Serving) | couches **bronze / argent / or** de `pipelines/prix/` ; PostgreSQL joue le Serving |
| `code_insee` pivot, texte de 5 caractères | clé de toutes les tables et jointures |
| Lignes douteuses marquées, jamais supprimées | colonnes `hors_marche`, `prix_m2_douteux` (ventes conservées, exclues du calcul) |
| Colonnes techniques `_source`, `_date_ingestion`, `_batch_id` | couches argent et or, table `indicateurs_prix` |
| Grain Gold `(niveau_geo, code_geo, periode)` | clé de `indicateurs_prix` (+ type de bien) |
| L'app ne lit que la couche Serving | l'app ne lit que PostgreSQL, jamais les fichiers |
| Paliers de sources (étape 1 → 3, 12 sources visées) | feuille de route du deck (slides 3 et 13) |
| « Pipeline bout en bout sur 1 source (DVF) avant d'étendre » | c'est exactement le pipeline prix |

Écarts assumés par rapport à la doc :
- pas de Delta Lake ni de couche Landing séparée : un bucket avec 3 dossiers suffit pour l'instant ;
- contours geo.api.gouv.fr au lieu d'Admin Express (déjà chargés, contrôlés) ;
- orchestrateur = workflows de Data Platform au lieu d'Airflow/Prefect (inclus dans la plateforme, rien à héberger) ;
- volet texte : les annonces Orpi sont en place ; la source d'avis (sentiment) arrive au palier 2.

Sources de l'« étape 1 » de la TODO : DVF ✔, contours ✔ (geo.api), revenus INSEE ✔ (03/12), avis textuels ✔ (02/12).

## 4. Ce qui reste

### Mise à jour du 2 décembre 2026

Fait : **déploiement du pipeline prix sur OVHcloud** (Nicolas).

Reste à faire côté data :

| # | Quoi | Piste | Domaine |
|---|---|---|---|
| 1 | ~~Trouver une source de commentaires / avis par zone géographique~~ **choisi** (voir ci-dessous) | 4 sources retenues | texte |
| 2 | ~~Récupérer les données socio-éco INSEE~~ **fait le 03/12** (voir ci-dessous) | API Melodi : Filosofi, recensement, BPE | socio-éco |
| 3 | Écrire les fetch (ingestion bronze) de ces sources | un script par source dans `pipelines/<domaine>/`, sur le modèle de `pipelines/prix/` | texte, socio-éco |
| 4 | Choisir les métriques parmi celles présentées par Nicolas et les calculer | couche or + contrôles PASS/FAIL, puis chargement PostgreSQL | tous |

Ordre conseillé : 1 et 2 en parallèle (choix des sources), puis 3, puis 4. Les métriques retenues conditionnent
les colonnes à garder en argent : les fixer avant d'écrire les étapes argent → or.

### Sources d'avis retenues (décision du 2 décembre 2026)

Volumes mesurés le 02/12 sur échantillons, sauf mention contraire (estimations, à confirmer à la collecte).

| Source | Accès | Rattachement géo | Volume estimé | Rôle |
|---|---|---|---|---|
| [villes-en-france.fr](https://villes-en-france.fr/) | `robots.txt` autorise (`Allow: /`), sitemap des 34 932 communes | code INSEE dans le JSON-LD de la page (`identifier`, 100/100 fiches), URL au code postal | **mesuré** (`scraping/villes_en_france/explore.py`, 80 communes au hasard + 20 grandes villes) : ~110 000 notes (75/80 communes notées, ~3 par village), **~4 000 commentaires rédigés** seulement ; la page n'affiche que les 30 plus détaillés (Lyon : 30 sur 112). Médiane 97 mots, 2007 → 2026, 6 critères notés | couverture de toutes les communes par les notes ; validation du sentiment |
| [villesavivre.fr](https://www.villesavivre.fr/) | `robots.txt` autorise (sauf `/api/`, `/post-avis/`) | code INSEE dans l'URL (`nantes-44109`) | 1 000 – 3 000 (Nantes : 2) | appoint |
| [Forums Routard](https://www.routard.com/forums/) | `/forums/t/*` autorisé ; Discourse, ajouter `.json` à l'URL | région par la sous-catégorie (674/730 fils) ; commune trouvée dans le titre (~500/730) | **mesuré** (`scraping/routard/explore.py`, les 25 sous-catégories France) : 7 111 fils, **730 « vivre / habiter »**, **7 832 messages**, ~840 000 mots (médiane 82 mots/message) ; 2010s : 329 fils, 2020s : 350 | quartiers, régions |
| Reddit (archives Pushshift / [Arctic Shift](https://arctic-shift.photon-reddit.com/)) | archives publiques, pas de scraping | commune par le subreddit ; quartier par le texte | **mesuré** (commentaires bruts) : r/paris 856 k, r/Lyon 252 k, r/toulouse 116 k, r/strasbourg 70 k, r/lille 59 k, r/Nantes 54 k, r/montpellier 43 k, r/bordeaux 41 k, r/grenoble 37 k, r/nicefrance 37 k, r/rennes 21 k, r/Caen 6 k, + villes moyennes et régions (r/Bretagne 42 k…) → ~1,7 M. Pertinents estimés 15 000 – 50 000 (part non mesurée). À exclure : r/nice (mot anglais), r/TOURS (19 k posts pour 4 k commentaires, suspect), r/marseille quasi vide (1,6 k) | volume, traitement Spark |

Total : ~27 000 – 62 000 textes + ~110 000 notes. Biais vers les grandes villes (Reddit) : afficher le nombre d'avis par
zone et ne pas calculer de score sous un seuil.

Écartées :
- **ville-ideale.fr** : meilleur corpus (~200 avis par grande ville, 9 notes /10), mais `robots.txt` bloque tous les robots
  et le site bloque activement (pages vides après ~20 requêtes). Contourner le blocage est exclu. Pourra revenir si le
  site donne son accord.
- **bien-dans-ma-ville.fr** : avis par quartier, mais bloqué par Cloudflare.
- icimarue (0 avis réel), monaviscitoyen (enquêtes nationales), Yelp et Doctissimo (`robots.txt`), Tripadvisor (anti-bot),
  blogs d'agences (promotionnels). Numbeo : notes seulement, pas de texte. Grand Débat National (data.gouv, 2019) : réserve.

Méthodologie de collecte à documenter (sujet : sourcing à justifier) : User-Agent nommant le projet, ≥ 1 s entre
requêtes, cache local, aucune page interdite par `robots.txt`, arrêt immédiat en cas de blocage.

### Données socio-éco INSEE (mise à jour du 3 décembre 2026)

Source : **API Melodi de l'INSEE** (ouverte, sans clé), interrogée par territoire et dernière année (`scraping/insee/collecte.py`) :
les fichiers complets (30 à 120 Mo par jeu, toutes années et tous zonages) se téléchargeaient à ~50 Ko/s.

| Jeu | Millésime | Indicateurs retenus |
|---|---|---|
| Filosofi (`DS_FILOSOFI_CC`) | 2023 | niveau de vie médian (30 794 communes : secret statistique sous ~50 ménages), taux de pauvreté (communes > ~2 000 hab.) ; publiés directement aux niveaux département et région |
| Recensement (`DS_RP_*_PRINC`) | 2023 | population, part des moins de 20 ans et des 65 ans ou plus, taux de chômage et d'activité (15-64 ans), part de propriétaires, de HLM, de logements vacants et de résidences secondaires, part de diplômés du supérieur et de sans-diplôme |
| Équipements (`DS_BPE`) | 2025 | équipements pour 1 000 habitants : total, commerces, santé, enseignement |

Pipeline `pipelines/socio_eco/` (bronze → argent → or → contrôles, même forme que prix et avis), chargé dans la table
PostgreSQL `indicateurs_socio_eco` (commune, département, région) par `db/load_socio_eco.py` si les 22 contrôles passent.
Règles : parts et taux NULL sous 200 habitants ; département et région = effectifs sommés des communes (taux NULL si
moins de 99 % des communes ont des données) ; arrondissements de Paris, Lyon et Marseille exclus (pas des communes INSEE).
Premier lot France entière : 34 875 communes, population 68,1 M, 22/22 contrôles PASS. Abandonné : rapport D9/D1
(aucune commune publiée).

### Planning initial (19/11)

| Palier | Quoi | Prérequis |
|---|---|---|
| Avant le 23/11 | Vous ajouter au projet OVH (Project Admin) et au dépôt GitHub ; confirmer avec le pédago si les vouchers peuvent se cumuler | Nicolas |
| 23/11 – 13/12 | Déployer le pipeline prix (ressources R1-R7, workflow planifié) ; vérifier le coût réel d'un projet au repos ; puis automatiser les autres chaînes | `docs/deploiement_ovh.md` |
| 14/12 – 10/01 | Analyse de texte : caractéristiques des annonces + sentiment sur une source d'avis | pipeline texte sur le même modèle |
| 11/01 – 31/01 | Sources socio-éco (revenus, population, DPE, argiles) + 5 autres → 12 ; pages Fiche territoire et Comparateur | une ingestion par source |
| 01/02 – 07/02 | Gel, documentation (schéma, méthode de nettoyage, IA), répétition | — |

Proposition de répartition (à valider ensemble) : un responsable par domaine, chacun avec son pipeline dans
`pipelines/<domaine>/` sur le modèle de `pipelines/prix/` (un fichier par étape, contrôles PASS/FAIL, test local
avant tout push).

## 5. S'y mettre en local (~20 min)

```powershell
git clone <dépôt> ; cd T-DAT-901
python -m venv .venv ; .venv\Scripts\pip install -r requirements.txt
copy db\.env.example db\.env                                   # puis changer les mots de passe
docker compose -f db/docker-compose.yml --env-file db/.env up -d --wait
.venv\Scripts\python db\load_referentiel.py ; .venv\Scripts\python db\load_contours.py
.venv\Scripts\python db\telecharger_dvf.py ; .venv\Scripts\python db\load_dvf.py     # ~30 min pour 4 ans
.venv\Scripts\python db\load_postgres.py ; .venv\Scripts\python db\load_mongo.py      # annonces Orpi
.venv\Scripts\python db\check.py                                # PASS attendu
.venv\Scripts\streamlit run app\main.py
```

Indicateurs : soit le job Spark local (`bootstrap\.venv\Scripts\python jobs\indicateurs_prix.py`, cf. README), soit le
pipeline dans le conteneur Spark (`docs/deploiement_ovh.md`, section 5) puis `db\ovh.py recuperer --local`.

À lire, dans cet ordre : `README.md`, `docs/schema_bdd.md`, `docs/deploiement_ovh.md`, `docs/followup2/demo.md`.

## 6. Demain (Follow-up 2)

Deck : `docs/followup2/Homepedia_Follow-up_2.pptx` (13 slides, notes du présentateur sur chaque slide).
Démo : `docs/followup2/demo.md` (déroulé, phrases, plan B avec captures). Message clé : tout tourne de bout en bout,
les chiffres sont contrôlés automatiquement, et le pipeline prix est prêt à partir sur OVHcloud dès la semaine prochaine.
