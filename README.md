# T-DAT-901 — Homepedia

Analyse du marché immobilier français (Epitech). Ce dépôt contient :

| Dossier | Contenu |
|---|---|
| `bootstrap/` | Exercices du bootstrap : 3 jobs PySpark sur les ventes immobilières, modélisation en étoile de KaDo |
| `scraping/orpi/` | Collecte de 500 annonces de vente Orpi |
| `db/` | Bases PostgreSQL/PostGIS + MongoDB (Docker), chargements et contrôles |
| `jobs/` | Jobs Spark de l'app : prix au m² médian par commune, département, région |
| `pipelines/` | Pipelines Spark déployés sur OVHcloud Data Platform (bronze → argent → or), cf. [`docs/deploiement_ovh.md`](docs/deploiement_ovh.md) |
| `ovh/` | `dp.sh` : jeton, export/import de configuration et lancement de jobs Data Platform par API |
| `app/` | Application Streamlit : carte des prix (région → département → commune) |
| `docs/` | Fiches explicatives (PySpark, scraping, technos BDD) et schéma de la base |

Résultats et méthodologie du Follow-up 1 : [`bootstrap/docs/followup1.md`](bootstrap/docs/followup1.md).

---

## 1. Prérequis

| Outil | Version | Pour |
|---|---|---|
| Python | 3.14 | tout |
| Java (JDK) | 17 | Spark tourne dans la JVM |
| Docker + Docker Compose | récent | bases de données uniquement |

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

## 3. Bases de données (optionnel pour les jobs)

Avec le venv racine. Copier d'abord `db/.env.example` vers `db/.env` et changer les mots de passe.

```powershell
docker compose -f db/docker-compose.yml --env-file db/.env up -d --wait

.venv\Scripts\python db\load_referentiel.py   # régions, départements, communes (API geo.api.gouv.fr)
.venv\Scripts\python db\telecharger_dvf.py   # DVF géolocalisées 2022-2025 (Etalab, ~415 Mo) -> db/data/dvf/
.venv\Scripts\python db\load_dvf.py          # ventes DVF 2022-2025 (~8 min par année)
.venv\Scripts\python db\load_postgres.py      # annonces Orpi
.venv\Scripts\python db\load_mongo.py         # annonces Orpi brutes dans MongoDB
.venv\Scripts\python db\load_kado.py          # KaDo en schéma en étoile (~4 min)
.venv\Scripts\python db\load_contours.py      # contours départements / régions pour la carte (~1 min)

.venv\Scripts\python db\ovh.py recuperer      # prix, marché, carte de chaleur : dernier lot calculé et contrôlé sur OVHcloud
# sans accès OVHcloud, prix seulement (check.py signale alors les tables du marché manquantes) :
bootstrap\.venv\Scripts\python jobs\indicateurs_prix.py   # job Spark local, 4 années (~2 min)

.venv\Scripts\python db\ovh.py envoyer --local   # lac local data/lac : communes et DVF, lus par les étapes suivantes
.venv\Scripts\python scraping\ademe\collecte.py ; .venv\Scripts\python scraping\sdes\collecte.py   # DPE (~3 min), argiles
.venv\Scripts\python db\load_logement.py     # passoires thermiques, maisons exposées aux argiles
.venv\Scripts\python scraping\insee\collecte.py   # INSEE (une heure au moins), puis --jeux DS_FILOSOFI_CC --niveau departement, puis region
# pipelines/socio_eco/ : 3 étapes Spark en conteneur, mêmes commandes que docs/deploiement_ovh.md, section 5
.venv\Scripts\python db\load_socio_eco.py    # population, chômage, niveau de vie, pauvreté

.venv\Scripts\python db\check.py              # contrôles PASS/FAIL (plusieurs minutes : relit les fichiers DVF)
.venv\Scripts\python pipelines\prix\parite_marche.py   # locaux et terrains : recalcul depuis les fichiers DVF bruts
```

PostgreSQL écoute sur le port **15433** de la machine et MongoDB sur **27117** (`POSTGRES_PORT`, `MONGO_PORT` dans `db/.env`) : des ports non standards, pour tourner à côté d'un autre Postgres ou Mongo local. Si l'un d'eux est déjà pris (`docker ps`), changer la valeur dans `db/.env`. Tous les chargements sont rejouables : les relancer ne crée pas de doublons.

Le job Spark télécharge une fois le driver JDBC PostgreSQL dans `jobs/lib/` (SHA-1 vérifié). Il ne passe pas par `spark.jars.packages`, qui exige `winutils.exe` sous Windows.

---

## 4. Lancer l'application

Bases démarrées et job Spark lancé (section 3), puis :

```powershell
.venv\Scripts\streamlit run app\main.py      # s'ouvre sur http://localhost:8501
.venv\Scripts\python -m pytest app\test_app.py   # tests de l'app, attendu : 62 passed
```

Un menu en haut, deux pages : **Prix** et **Avis**.

Page Prix, deux indicateurs :

- **Prix au m²** : France colorée par prix au m² médian (DVF) d'une année (2022 à 2025). Zones grisées : moins de 30 ventes.
- **Évolution** : variation du prix médian entre deux années choisies (bleu = baisse, rouge = hausse, gris = stable à ±2 %). Zones sans couleur, contour pointillé : moins de 30 ventes l'une des deux années. L'infobulle donne le prix de chaque année.

Le tableau du mode Prix ajoute, quand ils sont calculés, les quartiles, l'écart D9/D1, le prix médian d'un bien et la surface médiane. Sous la carte : la provenance des indicateurs (Spark local ou OVHcloud Data Platform, avec le lot).

Indicateurs calculés sur OVHcloud : `db/ovh.py envoyer`, workflow `pipeline-prix`, puis `db/ovh.py recuperer` ([`docs/deploiement_ovh.md`](docs/deploiement_ovh.md)).

Choix Tous / Appartement / Maison, clic sur une région puis un département pour descendre jusqu'aux communes (arrondissements à Paris, Lyon, Marseille). Le tableau à droite reprend les chiffres de la carte et s'exporte en CSV.

Page Avis (avis chargés par `db/load_avis.py`) : sentiment moyen des avis, de 1 (négatif) à 5 (positif), par département ou par région. Zones blanches : moins de 30 avis analysés. Un clic sur la carte, ou la liste, ouvre la fiche d'une zone : score, répartition, et les 12 thèmes comparés à la moyenne France. Paris et la petite couronne sont agrandis dans un encart. L'onglet Tableau reprend les chiffres et s'exporte en CSV.

Après une modification de `app/carte.py`, `app/fiche_avis.py` ou `app/donnees.py`, redémarrer `streamlit run` : le serveur ne recharge pas les modules importés.

---

## 5. Scraping Orpi (optionnel)

Les 500 annonces sont déjà collectées dans `scraping/orpi/data/` (non versionné). Pour recollecter :

```powershell
cd scraping\orpi
..\..\.venv\Scripts\python collecte.py --n 500 --seed 42 --out data/listings_raw.jsonl   # ~10 min (1 requête/s)
..\..\.venv\Scripts\python nettoyage.py                                                 # -> data/listings_clean.csv
```

Règles de collecte (robots.txt, rythme, User-Agent) : [`scraping/orpi/docs/methodologie.md`](scraping/orpi/docs/methodologie.md).
