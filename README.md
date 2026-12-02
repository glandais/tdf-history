# Les parcours du Tour de France

Carte interactive de toutes les étapes de toutes les éditions du Tour de France (1903 → aujourd'hui), avec pour chaque étape le tracé **le plus exact possible**, y compris sur des routes qui n'existent plus.

Seule la cartographie est couverte : pas de classements, de sprints ni d'heures de passage.

## Fonctionnement

```
data/                       données sources (éditées à la main ou importées)
  editions/AAAA.yaml        une édition : étapes, villes, points de passage, sources
  tracks/AAAA/<id>.geojson  tracés détaillés (routés ou importés)
  corrections.yaml          corrections des erreurs de Wikidata, appliquées à l'import
tools/                      chaîne de traitement (Python 3.11+, PyYAML)
  import_wikidata.py        squelette des éditions depuis Wikidata
  geocode.py                géocodage des points de passage (Nominatim)
  route.py                  tracé routé entre points de passage (BRouter)
  validate.py               contrôle qualité (lancé en CI)
  build.py                  transformateur data/ → dist/ (site statique)
site/                       gabarit du site (HTML, JS Leaflet, CSS)
```

```sh
pip install -r requirements.txt
python tools/validate.py --warnings
python tools/build.py            # → dist/
python -m http.server -d dist    # http://localhost:8000
```

Chaque push sur `main` reconstruit et publie le site sur GitHub Pages (`.github/workflows/pages.yml`).

## Précision des tracés

Chaque étape porte un niveau de précision, affiché sur la carte :

| Niveau | Signification | Rendu |
|---|---|---|
| 0 | Départ et arrivée seulement (Wikidata) | ligne droite pointillée |
| 1 | Quelques points de passage attestés (cols…), moins d'un tous les 40 km ; tracé indicatif entre eux | trait plein |
| 2 | Itinéraire détaillé : localités traversées (au moins un point tous les 40 km), routé entre elles | trait plein |
| 3 | Tracé officiel (GPX) ou numérisé depuis une carte d'époque | trait plein |

La précision est calculée par `build.py` d'après les données (densité des points localisés), pas déclarée à la main.

Le niveau 2 suit le réseau OpenStreetMap **actuel** (profil vélo sans autoroutes) : entre deux points attestés, c'est une reconstitution plausible. Plus l'itinéraire source est dense, plus elle est fidèle. Le kilométrage routé est comparé à la distance officielle par `validate.py`. Les fonds IGN historiques (carte d'état-major 1820-1866, carte 1950, photographies aériennes 1950-1965) permettent de vérifier les routes d'époque.

## Sources par période

| Période | Source | Apport | Outil |
|---|---|---|---|
| 1903–2027 | Wikidata | villes de départ et d'arrivée, dates, distances | `import_wikidata.py` |
| 1903 | *L'Auto-Vélo*, carte de l'itinéraire (1er juillet 1903) | villes traversées avec kilométrage | saisie manuelle |
| 1904–1939 | Tour Atlas (cols franchis par année) | cols, attribués à l'étape seulement quand c'est sans ambiguïté | `import_cols.py --early` |
| 1947–2020 | Le dico du Tour + Tour Atlas | cols franchis par étape, dans l'ordre | `import_cols.py` |
| 2001–2013 | itinéraires horaires officiels letour.fr (Wayback Machine) | toutes les localités traversées avec kilométrage | `import_letour_itin.py` |
| 2021–2026 | tracés officiels de l'organisateur (carte interactive, ArcGIS) | tracé GPS complet, ascensions | `import_arcgis.py` |

Pistes non exploitées automatiquement : la presse ancienne de Gallica (*L'Auto* publiait l'itinéraire détaillé de chaque étape) bloque les accès scriptés ; une saisie manuelle à partir des coupures reste possible (voir ci-dessous).

## Format d'une édition

```yaml
year: 1903
start_date: '1903-07-01'
sources:                       # sources citées par les étapes
- {id: av, title: "L'Auto-Vélo, 1er juillet 1903 — carte de l'itinéraire", url: https://…}
stages:
- id: '1'                      # '0' = prologue, '1a'/'1b' = demi-étapes
  wikidata: Q15648869
  date: '1903-07-01'
  type: road                   # road | itt | ttt | prologue
  distance_km: 467             # distance officielle
  start: {name: Montgeron (café du Réveil-Matin), lat: 48.71914, lon: 2.44399}
  finish: {name: Lyon, lat: 45.7675, lon: 4.835, wikidata: Q456}
  via:                         # points de passage, dans l'ordre
  - {name: Corbeil, km: 18, src: av, lat: 48.61, lon: 2.48}
  - {name: Col de la République, kind: col, src: wp, q: "Col de la République, Loire"}
  sources: [av]
  precision: 2
  locked: true                 # facultatif : l'import Wikidata ne touche plus départ/arrivée
  note: Texte libre affiché sur la carte.
```

- `name` garde le nom tel qu'imprimé dans la source ; `q` donne une requête de géocodage moderne si nécessaire (supprimée une fois le point géocodé).
- `km` : kilométrage indiqué par la source (sert à contrôler le tracé).
- `kind` : `town` (défaut), `col`, `place`.
- Un tracé importé (GPX converti, numérisation) va dans `data/tracks/AAAA/<id>.geojson` avec `properties.source` ; mettre `precision: 3`.

## Enrichir une étape

1. Trouver une source d'itinéraire (presse d'époque, carte, livre de route, site officiel) et la déclarer dans `sources`.
2. Ajouter les points de passage dans `via`, avec `src` et `km` si connus.
3. `python tools/geocode.py AAAA` puis `python tools/route.py AAAA/<id>`.
4. `python tools/validate.py --warnings AAAA` et vérifier sur la carte, fonds historiques à l'appui.

## Sources et licences

- Squelette des éditions : [Wikidata](https://www.wikidata.org) (CC0).
- Itinéraires : sources citées étape par étape (documents du domaine public quand il s'agit de presse ancienne).
- Géocodage et fond de carte : © contributeurs [OpenStreetMap](https://www.openstreetmap.org/copyright) (ODbL). Routage : [BRouter](https://brouter.de).
- Fonds historiques : © IGN, Géoplateforme.
