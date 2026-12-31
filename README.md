# T-DAT-901 — Homepedia

Analyse du marché immobilier français (Epitech).

**Pour voir l'application sur un nouveau PC : section 3, chemin A** (~25 min). Les sections 1 (Spark) et 2 ne servent qu'aux exercices du bootstrap.

Ce dépôt contient :

| Dossier | Contenu |
|---|---|
| `bootstrap/` | Exercices du bootstrap : 3 jobs PySpark sur les ventes immobilières, modélisation en étoile de KaDo |
| `scraping/orpi/` | Collecte des annonces de vente Orpi, par département (poste ou OVHcloud) |
| `db/` | Bases PostgreSQL/PostGIS + MongoDB (Docker), chargements et contrôles |
| `jobs/` | Jobs Spark de l'app : prix au m² médian par commune, département, région |
| `pipelines/` | Pipelines Spark déployés sur OVHcloud Data Platform (bronze → argent → or), cf. [`docs/deploiement_ovh.md`](docs/deploiement_ovh.md) |
| `ovh/` | `dp.sh` : jeton, export/import de configuration et lancement de jobs Data Platform par API |
| `app/` | Application Streamlit : où ouvrir, où agir, carte, fiche territoire, comparateur, données |
| `docs/` | Fiches explicatives (PySpark, scraping, technos BDD) et schéma de la base |

Résultats et méthodologie du Follow-up 1 : [`bootstrap/docs/followup1.md`](bootstrap/docs/followup1.md).

---

## 1. Prérequis

| Outil | Version | Pour |
|---|---|---|
| Python | 3.14 | tout |
| Java (JDK) | 17 | jobs Spark locaux seulement (pas pour voir l'app) |
| Docker + Docker Compose | récent | bases de données (section 3) |

Il y a **deux environnements Python** :

| venv | requirements | Sert à |
|---|---|---|
| `bootstrap/.venv` | `bootstrap/requirements.txt` (pyspark, pandas) | jobs Spark |
| `.venv` (racine) | `requirements.txt` (psycopg, pymongo, requests, beautifulsoup4) | scripts `db/` et `scraping/` |

### Installation (une seule fois)

Windows (PowerShell), depuis la racine du dépôt :

```powershell
# Environnement Spark
python -m venv bootstrap\.venv
bootstrap\.venv\Scripts\pip install -r bootstrap\requirements.txt

# JDK 17 dans ~\.jdk (retrouvé automatiquement par bootstrap/spark_session.py)
bootstrap\.venv\Scripts\python -c "import jdk; jdk.install('17')"

# Environnement bases de données + scraping
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

macOS / Linux : mêmes commandes avec `bin/` au lieu de `Scripts\`. Installer un JDK 17 et définir `JAVA_HOME` (la détection automatique de `spark_session.py` ne concerne que Windows).

> Si le chemin du JDK installé diffère de `~\.jdk\jdk-17.0.20.1+1`, définir `JAVA_HOME` à la main : `$env:JAVA_HOME = "C:\chemin\vers\jdk-17..."`.

### Données (non versionnées)

Les fichiers de données ne sont pas dans git (trop volumineux). Les récupérer sur le Sharepoint du bootstrap et les placer ici :

```
bootstrap/data/
├── KaDo.csv
├── france_total_real_estate_sales_2022.csv.zip
└── france_total_real_estate_sales_2022.csv      ← le zip décompressé (lu par les jobs Spark)
```

```powershell
Expand-Archive bootstrap\data\france_total_real_estate_sales_2022.csv.zip -DestinationPath bootstrap\data
```

---

## 2. Lancer les jobs PySpark

Depuis la racine du dépôt, avec le venv Spark :

```powershell
bootstrap\.venv\Scripts\python bootstrap\scripts\job1_map_prix_m2.py
bootstrap\.venv\Scripts\python bootstrap\scripts\job2_reduce_valeur_departement.py
bootstrap\.venv\Scripts\python bootstrap\scripts\job3_sortbykey_top10_communes.py
```

Chaque job prend quelques minutes. **Les lancer un par un** : en parallèle sur une même machine, la mémoire sature et le worker Python de Spark plante.

| Job | Primitive | Calcule | Sortie (`bootstrap/data/processed/`) |
|---|---|---|---|
| `job1_map_prix_m2.py` | `map()` | Prix au m² de chaque ligne Appartement / Maison | `ventes_prix_m2.csv` |
| `job2_reduce_valeur_departement.py` | `reduceByKey()` | Valeur foncière par département, brute et dédoublonnée par mutation | `valeur_fonciere_par_departement.csv` |
| `job3_sortbykey_top10_communes.py` | `sortByKey()` | Top 10 des communes les plus chères (médiane €/m², ventes d'un seul logement, ≥ 5 ventes) par département | `top10_communes_par_departement.csv` |

La lecture et le nettoyage du CSV (format des montants, codes département, clé de mutation) sont communs aux 3 jobs : `bootstrap/dvf.py`.

### Ce qu'on doit voir

Job 2 (extrait) :

```
LIGNES (ventes valides Appartement/Maison) 1156643
MUTATIONS UNIQUES 915401
LIGNES EN DOUBLON (autres lots d'une meme mutation) 241242 (20.9%)
...
TOTAL DEDUP 254484347536.01
```

Job 3 (extrait) :

```
VERIFICATION - top 3 du departement 75 (Paris)
('75', (1, '75106', 'PARIS 06', 15000.0, 921))
('75', (2, '75107', 'PARIS 07', 14846.15, 1073))
```

### Problèmes fréquents

| Message | Cause | Solution |
|---|---|---|
| `JAVA_HOME is not set` / `Java gateway process exited` | JDK introuvable | Installer le JDK 17 (section 1) ou définir `JAVA_HOME` |
| `Path does not exist: ...france_total_real_estate_sales_2022.csv` | Zip pas décompressé | `Expand-Archive` (section 1) |
| `Python worker exited unexpectedly (crashed)` | Mémoire saturée (plusieurs jobs ou gros programmes en même temps) | Fermer ce qui consomme, relancer le job seul |
| `WARN Shell: Did not find winutils.exe` | Binaires Hadoop absents sous Windows | Avertissement sans conséquence ici, à ignorer |

---

## 3. Bases de données

Les bases sont vides après l'installation : aucune donnée n'est dans git. Deux chemins, selon le besoin :

| Chemin | Pour | Durée |
|---|---|---|
| **A. Voir le front** | Lancer l'app avec les données déjà calculées sur OVHcloud | ~25 min |
| **B. Tout recalculer** | Repartir des sources, lancer tous les contrôles | une demi-journée |

### Avant de commencer (les deux chemins)

1. Installer Python 3.14 et Docker (section 1). Java n'est utile que pour les jobs Spark locaux.
2. Créer l'environnement et le fichier d'identifiants :

```powershell
git clone https://github.com/NicolasThao/T-DAT-901-Homepedia.git ; cd T-DAT-901-Homepedia
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
Copy-Item db\.env.example db\.env
```

3. Dans `db/.env`, choisir deux mots de passe (`POSTGRES_PASSWORD`, `MONGO_PASSWORD`, lettres et chiffres seulement) et coller les quatre valeurs `OVH_S3_ENDPOINT`, `OVH_BUCKET`, `OVH_ACCESS_KEY`, `OVH_SECRET_KEY`, **à demander à Nicolas en privé** (jamais dans git, le dépôt est public). `OVH_AI_ENDPOINTS_KEY` ne sert qu'à relancer l'analyse des avis.
4. Démarrer Docker Desktop, puis les bases :

```powershell
docker compose -f db/docker-compose.yml --env-file db/.env up -d --wait
```

Les mots de passe sont fixés au premier démarrage : les changer ensuite dans `db/.env` ne suffit pas, il faut recréer les bases vides (`docker compose -f db/docker-compose.yml --env-file db/.env down -v`, qui **efface leurs données**).

### A. Voir le front

Dans cet ordre, chaque commande a besoin des précédentes :

```powershell
.venv\Scripts\python db\load_referentiel.py              # communes et contours (API de l'État, lente : ~10 min ; relancer reprend)
.venv\Scripts\python db\load_contours.py                 # contours des départements et régions (~1 min)
.venv\Scripts\python db\ovh.py recuperer                 # prix, marché, carte de chaleur, depuis OVHcloud
.venv\Scripts\python db\ovh.py recuperer --avis          # avis analysés, depuis OVHcloud -> data/lac_ovh
.venv\Scripts\python db\load_avis.py --lac data/lac_ovh  # avis dans MongoDB et PostgreSQL
.venv\Scripts\python db\ovh.py envoyer --local --sans-dvf   # liste des communes, lue par les deux collectes suivantes
.venv\Scripts\python scraping\sdes\collecte.py           # argiles
.venv\Scripts\python scraping\ademe\collecte.py          # DPE (~3 min)
.venv\Scripts\python db\load_logement.py                 # passoires thermiques, maisons exposées aux argiles

.venv\Scripts\streamlit run app\main.py                  # http://localhost:8501
```

À ce stade, l'app fonctionne et 5 indicateurs sur 20 restent en valeurs d'exemple : quatre viennent de l'INSEE, pas encore sur OVHcloud. Pour les vrais chiffres sans refaire la collecte, demander à Nicolas ses deux dossiers `data/lac/or/indicateurs_socio_eco` et `data/lac/or/controles_socio_eco` (8 Mo), les placer au même endroit, puis relancer l'app après :

```powershell
.venv\Scripts\python db\load_socio_eco.py                # population, chômage, niveau de vie, pauvreté
```

Si la commande répond `column "croissance_population" ... does not exist`, le code est plus ancien que le lot : récupérer `master` une fois la PR #15 fusionnée, puis relancer.

### B. Tout recalculer depuis les sources

Après le chemin A. Il faut ~10 Go de disque et, pour Spark, 5 Go de mémoire libre dans Docker.

```powershell
# Ventes DVF
.venv\Scripts\python db\telecharger_dvf.py    # DVF géolocalisées 2022-2025 (Etalab, ~415 Mo) -> db/data/dvf/
.venv\Scripts\python db\load_dvf.py           # ventes (~8 min par année)

# Annonces Orpi (récupérer et nettoyer d'abord le lot, section 5) et KaDo (KaDo.csv du Sharepoint, section 1)
.venv\Scripts\python db\load_postgres.py      # annonces Orpi
.venv\Scripts\python db\load_mongo.py         # annonces Orpi brutes dans MongoDB
.venv\Scripts\python db\load_kado.py          # KaDo en schéma en étoile (~4 min)

# INSEE : population, chômage, niveau de vie, pauvreté
.venv\Scripts\python db\ovh.py envoyer --local   # lac local data/lac : communes et DVF
.venv\Scripts\python scraping\insee\collecte.py  # une heure au moins ; relancer reprend
.venv\Scripts\python scraping\insee\collecte.py --jeux DS_FILOSOFI_CC --niveau departement
.venv\Scripts\python scraping\insee\collecte.py --jeux DS_FILOSOFI_CC --niveau region
$img = "spark:4.0.1-scala2.13-java17-python3-ubuntu"
foreach ($etape in "bronze_vers_argent", "argent_vers_or", "controles") {
  docker run --rm -v ${PWD}:/work -w /work $img /opt/spark/bin/spark-submit --driver-memory 5g pipelines/socio_eco/$etape.py
}
.venv\Scripts\python db\load_socio_eco.py     # refuse un lot dont un contrôle a échoué

# Contrôles : PASS seulement quand tout ce qui précède est chargé
.venv\Scripts\python db\check.py                       # plusieurs minutes : relit les fichiers DVF
.venv\Scripts\python pipelines\prix\parite_marche.py   # locaux et terrains : recalcul depuis les fichiers DVF bruts
```

- **Prix sans accès OVHcloud** : `bootstrap\.venv\Scripts\python jobs\indicateurs_prix.py` (Spark local, ~2 min, après `load_dvf.py`) remplace `db\ovh.py recuperer`, pour les prix seulement.
- **Recalculer les prix ou les avis** (collectes, Spark, analyse des textes) : [`docs/deploiement_ovh.md`](docs/deploiement_ovh.md) et [`docs/schema_bdd.md`](docs/schema_bdd.md), section 7.

### À savoir

PostgreSQL écoute sur le port **15433** de la machine et MongoDB sur **27117** (`POSTGRES_PORT`, `MONGO_PORT` dans `db/.env`) : des ports non standards, pour tourner à côté d'un autre Postgres ou Mongo local. Si l'un d'eux est déjà pris (`docker ps`), changer la valeur dans `db/.env`. Tous les chargements sont rejouables : les relancer ne crée pas de doublons.

Le job Spark télécharge une fois le driver JDBC PostgreSQL dans `jobs/lib/` (SHA-1 vérifié). Il ne passe pas par `spark.jars.packages`, qui exige `winutils.exe` sous Windows.

---

## 4. Lancer l'application

Bases démarrées et chargées (section 3, chemin A), puis :

```powershell
.venv\Scripts\streamlit run app\main.py       # s'ouvre sur http://localhost:8501
.venv\Scripts\python -m pytest app        # tests de l'app, attendu : 164 passed (160 passed, 4 skipped si indicateurs_logement n'est pas chargée)
```

### Les écrans et leurs données

L'app s'ouvre sur « Où ouvrir ».

| Écran | Fichier | Contenu |
|---|---|---|
| Où ouvrir | `page_ouvrir.py` | Classement des départements selon l'activité, six critères pondérés et un budget (`scores.py`) |
| Où agir | `page_agir.py` | Communes d'un département qui cumulent des fragilités |
| Carte | `page_carte.py` | Les 20 indicateurs, par région, département ou commune |
| Fiche, Comparer | `page_fiche.py`, `page_comparer.py` | Un département en détail ; jusqu'à cinq côte à côte |
| Données | `page_donnees.py` | Croiser deux indicateurs, filtrer, exporter ; liens vers les pages Prix et Avis détaillées |

**Valeurs d'exemple** : un indicateur dont la table n'est pas encore remplie est **inventé** (`indicateurs.py`) et porte la mention « exemple » à l'écran et dans les exports. L'en-tête en donne la liste. Dès que `indicateurs_socio_eco`, `indicateurs_marche` ou `indicateurs_logement` contient des valeurs, l'indicateur devient réel sans toucher au code (cache d'une heure : relancer l'app pour le voir tout de suite). Avec toutes les tables chargées, il ne reste que « annonces à rénover » en exemple, tant que le lot Orpi par département n'est pas chargé (section 5, vue `indicateurs_annonces`). Sur la fiche, la répartition du prix du T1 au T5+ suit la même règle. Ne jamais citer une valeur d'exemple comme un résultat.

**Nuage de mots de la fiche** : compté dans les vrais textes d'avis (MongoDB, collection `avis`), sur les mêmes avis que les autres chiffres de la section. Les mots bruts les plus fréquents étant « merci » et « bonjour », on compte une liste choisie de mots du cadre de vie (`mots.py`, à compléter au besoin). Un mot compte une fois par avis et s'affiche à partir de 5 avis ; sa couleur vient du ton des avis qui le citent, car la note porte sur l'avis entier. Si MongoDB est arrêté, la fiche s'affiche sans le nuage.

Ces écrans couvrent la métropole seulement ; l'outre-mer est dans la page Prix. L'Alsace et la Moselle n'ont pas de ventes dans DVF : ces départements sont hachurés et jamais classés.

### Les pages Prix et Avis

Elles s'ouvrent depuis « Données », en bas de page.

Page Prix, deux indicateurs :

- **Prix au m²** : France colorée par prix au m² médian (DVF) d'une année (2022 à 2025). Zones grisées : moins de 30 ventes.
- **Évolution** : variation du prix médian entre deux années choisies (bleu = baisse, rouge = hausse, gris = stable à ±2 %). Zones sans couleur, contour pointillé : moins de 30 ventes l'une des deux années. L'infobulle donne le prix de chaque année.

Le tableau du mode Prix ajoute, quand ils sont calculés, les quartiles, l'écart D9/D1, le prix médian d'un bien et la surface médiane. Sous la carte : la provenance des indicateurs (Spark local ou OVHcloud Data Platform, avec le lot).

Indicateurs calculés sur OVHcloud : `db/ovh.py envoyer`, workflow `pipeline-prix`, puis `db/ovh.py recuperer` ([`docs/deploiement_ovh.md`](docs/deploiement_ovh.md)).

Choix Tous / Appartement / Maison, clic sur une région puis un département pour descendre jusqu'aux communes (arrondissements à Paris, Lyon, Marseille). Le tableau à droite reprend les chiffres de la carte et s'exporte en CSV.

Page Avis (avis chargés par `db/load_avis.py`) : sentiment moyen des avis, de 1 (négatif) à 5 (positif), par département ou par région. Zones blanches : moins de 30 avis analysés. Un clic sur la carte, ou la liste, ouvre la fiche d'une zone : score, répartition, et les 12 thèmes comparés à la moyenne France. Paris et la petite couronne sont agrandis dans un encart. L'onglet Tableau reprend les chiffres et s'exporte en CSV.

Après une modification d'un module de `app/` (tout sauf les `page_*.py` et `style.css`), redémarrer `streamlit run` : le serveur ne recharge pas les modules importés.

---

## 5. Annonces Orpi

Le collecteur `scraping/orpi/collecte.py` tire au hasard 100 logements par département dans le sitemap officiel (~8 600 pages, 1 requête/s, ~3 h 50). Il tourne sur OVHcloud, workflow `collecte-annonces` ([`docs/deploiement_ovh.md`](docs/deploiement_ovh.md), section 2). Pour charger le résultat, bases démarrées et référentiel chargé (section 3) :

```powershell
.venv\Scripts\python db\ovh.py recuperer --annonces   # bucket -> scraping/orpi/data/orpi/listings_raw.jsonl (lot précédent gardé à côté)
.venv\Scripts\python scraping\orpi\nettoyage.py      # -> listings_clean.csv
.venv\Scripts\python db\load_postgres.py             # annonces et agences (remplace le lot précédent)
.venv\Scripts\python db\load_mongo.py                # annonces brutes
```

Sans OVHcloud, remplacer la première ligne par `.venv\Scripts\python scraping\orpi\collecte.py` (`--limite 10` pour un essai). Une collecte interrompue reprend sans doublon.

« Annonces à rénover » devient une vraie valeur dans l'app quand un département atteint 30 annonces. Avec 100 annonces, elle est connue **à environ 6 points près** (12 avec 30 annonces) : seuls les gros écarts entre départements ont un sens ; la région est plus sûre. Le 2026-12-31, dix départements de métropole ont moins de 30 logements en vente chez Orpi et restent sans valeur : 08, 09, 10, 25, 2B, 36, 43, 46, 53, 89.

Règles de collecte (robots.txt, rythme, User-Agent, contacts masqués) : [`scraping/orpi/docs/methodologie.md`](scraping/orpi/docs/methodologie.md). Tests : `python -m pytest scraping/orpi`.
