# ES · Fenêtres de marché

Prévision probabiliste du S&P 500 future (ES) sur deux créneaux intraday, **08h-10h** et **14h-16h** (heure de Paris) : fourchette de prix en points, amplitude attendue, niveaux clés, et, seulement quand le modèle a prouvé son avantage, un biais haussier ou baissier. Un pipeline Python calcule tout et publie des fichiers JSON ; un site statique les affiche. **Rien n'est exécuté à la visite.**

Outil d'aide à la décision et d'étude. Pas un conseil en investissement. À tester d'abord sur compte démo.

## Démarrage en cinq minutes

```bash
python -m venv .venv && source .venv/bin/activate      # Windows : .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m esf demo                                     # données SYNTHÉTIQUES, aucun accès réseau
python -m http.server -d site 8000                     # ouvrir http://localhost:8000
```

La page de démonstration porte un bandeau jaune « données synthétiques » : ces chiffres ne viennent d'aucun marché réel.

Avec de vraies données (Yahoo Finance) :

```bash
python -m esf run                                      # écrit site/data/ et data/forecast_log.csv
```

Avec vos propres exports (Tradovate, NinjaTrader, Databento) :

```bash
python -m esf run --source csv --es-csv es_1h.csv --ctx-csv contexte.csv [--nq-csv nq_1h.csv]
```

- `es_1h.csv` : `datetime` (ISO, avec fuseau ou UTC), `open`, `high`, `low`, `close`, `volume`, en barres d'une heure.
- `contexte.csv` : `date`, `vix`, `dxy`, `tnx`, une ligne par jour de bourse.

## Ce que le site affiche

| Section | Contenu |
|---|---|
| **Prochains créneaux** | Pour chacun : fourchette à 80 % en points, cible médiane, amplitude haut-bas attendue, régime de volatilité, VIX, niveaux clés (VWAP, POC, VAH, VAL, pivots) sur une règle graduée. |
| **Peut-on s'y fier ?** | Cinq critères de passage mesurés hors-échantillon, erreur d'amplitude contre trois benchmarks, calibration des probabilités, backtest net de coûts, avancement de la feuille de route. |
| **Suivi des prévisions publiées** | Chaque prévision est archivée **avant** son créneau puis comparée au résultat. C'est le seul test vraiment honnête : il faut attendre une trentaine de créneaux pour en tirer quelque chose. |
| **Méthode** | Ce que le modèle prédit, ses limites, l'avertissement. |

Le site ouvre aussi directement depuis le dossier (`site/index.html`) grâce à `site/data/bundle.js`.

## Comment lire les résultats

Sur ~1 000 créneaux, **l'amplitude du mouvement est prévisible, sa direction presque jamais**. Attendez-vous à voir « Pas de signal » la plupart du temps : c'est le comportement voulu. Quand l'avantage n'est pas démontré, le site affiche le taux de base historique et non une probabilité du modèle.

| Critère de passage | Seuil |
|---|---|
| Erreur d'amplitude | inférieure à celle du VIX seul |
| AUC de la direction | supérieure à 0,53 |
| Borne basse de l'intervalle de confiance de l'AUC | supérieure à 0,50 |
| Couverture de la fourchette 10-90 % | entre 0,75 et 0,85 |
| Score de Brier | meilleur que la prévision naïve |

Le biais directionnel n'est publié que si l'AUC, sa borne basse **et** le Brier passent. Le backtest est affiché avec sa statistique t : plus on essaie de réglages, plus le résultat paraît bon, et une courbe qui monte avec t < 2 ne se distingue pas du hasard.

Vérification intégrée : `python -m esf demo --momentum 0.6` injecte un signal connu dans les données synthétiques, et le pipeline le détecte (AUC ≈ 0,68). Sans signal, il reste neutre.

## Mettre en ligne (GitHub Pages)

1. Créez un dépôt GitHub et poussez ce dossier.
2. **Settings → Pages → Source : GitHub Actions.** (Sur un dépôt privé, Pages demande un plan payant.)
3. **Settings → Actions → General → Workflow permissions : Read and write permissions.**
4. **Actions → « Prévisions ES » → Run workflow.** Le premier passage prend quelques minutes.
5. Le site est à `https://<utilisateur>.github.io/<dépôt>/`.

Ensuite, le workflow tourne seul en semaine : plusieurs passages avant chaque créneau (la dernière prévision avant le départ est celle qui compte), et un passage après chacun pour juger le résultat. Les fichiers calculés sont enregistrés dans le dépôt (`site/data/`, `data/forecast_log.csv`) ; le cache d'historique est enregistré une fois par jour.

À savoir : GitHub peut retarder une planification de plusieurs minutes, et désactive les workflows planifiés après 60 jours sans activité sur le dépôt.

## Nouveautés de la v1.1

| Sujet | Ce qui a été fait |
|---|---|
| **Prix de référence** | Dernière cotation de 5 minutes (ou prix saisi sur le site) au lieu d'une clôture horaire parfois vieille de plusieurs heures ; la barre horaire en cours est retirée avant le calcul. |
| **Microstructure** | Delta de volume estimé par barre (bulk volume classification), déséquilibre, sauts de prix en 5 minutes. **Estimation**, pas le carnet d'ordres : aucune source gratuite ne le fournit. |
| **Options** | Chaîne SPX de CBOE (différée de 15 min) : gamma, delta, vega, theta, rho agrégés, murs de calls et de puts, flip gamma, skew, converti en niveaux ES. Un instantané par jour (`data/options_history.csv`) construit l'historique. |
| **Structure du VIX** | VIX 9 jours, 3 mois, 6 mois, VVIX, SKEW (Yahoo, repli CBOE). |
| **Calendrier** | Publications à venir via Yahoo (`yf.Calendars`), cache cumulatif, règles pour l'historique (emploi, chômage, FOMC), heures New York converties en heure de Paris. |
| **Risque** | 1 contrat par créneau, 2 par jour, stop et objectif 2 pour 1, perte maximale 1 000 $ par jour (stop + coûts plafonnés à 500 $). Plan émis seulement si la direction est validée ; simulation barre par barre. |
| **Trois modèles en relais** | Niveau 1 « Socle », 2 « Ensemble » (dès 600 créneaux), 3 « Empilement » (dès 1 500). Un niveau supérieur ne prend la main que s'il fait mieux avec marge sur la validation hors-échantillon. |
| **Sources de repli** | Yahoo, puis CBOE, puis FRED ; une source optionnelle en panne ne bloque plus la publication ; état affiché sur le site. |
| **Site** | Bandeau de marché, recalage sur le prix saisi, plan de trade avec contrôle du budget du jour, profil gamma par strike interactif, structure du VIX, calendrier, santé des données, relais des modèles, export CSV. |

Les variables d'options et de 5 minutes n'entrent dans les modèles qu'à partir de 300 créneaux renseignés : elles s'activent d'elles-mêmes.

**Point à retenir sur le 2 pour 1** : sans avantage directionnel, un 2 pour 1 gagne environ une fois sur trois avant coûts et perd après coûts (seuil de rentabilité d'environ 36 à 38 %). La simulation du site le montre. C'est la raison pour laquelle aucun plan d'achat ou de vente n'est émis tant que la direction n'a pas prouvé son avantage.

## Brancher d'autres données

- **Publications macro** : copiez `data/macro.example.csv` vers `macro.csv` à la racine et remplacez le contenu par vos dates (colonne `datetime`, heure de Paris). Le créneau est alors marqué « publication macro ».
- **Options et valorisation (phases 3 et 4)** : copiez `data/extras.example.csv` vers `data/extras.csv`. Colonne `date` plus toutes les colonnes numériques de votre choix (`gex`, `put_wall`, `call_wall`, `iv_skew`, `cape`, `forward_pe`…). Elles deviennent des variables `x_…`, décalées d'un jour pour ne jamais voir le futur. Aucune donnée n'est fournie : ces séries sont payantes ou soumises à licence. Comparez ensuite les critères de passage avant et après dans `site/data/performance.json` pour décider si une variable garde sa place.

## Structure

```
esf/            noyau Python
  data.py         Yahoo / CSV, cache d'historique, correction du roulement trimestriel
  features.py     variables sans fuite d'information, cibles, niveaux clés
  models.py       régimes, direction calibrée, fourchette conforme, amplitude
  evaluate.py     validation purgée avec embargo, benchmarks, critères de passage
  backtest.py     règle simple nette de coûts
  publish.py      journal des prévisions, rapprochement avec le réel, fichiers du site
  pipeline.py     enchaînement complet ; __main__.py : ligne de commande
  synthetic.py    données de démonstration et de test
site/           page statique (index.html, assets/, data/)
tests/          tests automatisés (aucun accès réseau)
.github/        workflows : prévisions planifiées, tests
AUDIT.md        phase 0 : audit de la première version
```

## Limites connues

- **Aucune source réseau n'a pu être exécutée contre le vrai service** (Yahoo, CBOE, FRED, `yf.Calendars`) depuis l'environnement où ce code a été écrit. Les formats attendus sont testés avec de faux serveurs, et chaque source est tolérante aux pannes, mais le format réel de la chaîne CBOE et des colonnes du calendrier Yahoo reste à confirmer au premier lancement : consultez la section « Santé des données » du site. Le chemin Yahoo Finance de base depuis l'environnement où ce code a été écrit (accès réseau bloqué). Il est couvert par des tests avec un faux téléchargeur au format réel de `yfinance`. **Lancez `python -m esf run` une première fois chez vous** et vérifiez que le site affiche des dates et des prix cohérents avec votre écran Tradovate avant de vous y fier. Yahoo limite parfois le débit : relancez après quelques minutes.
- **Historique court** : 730 jours de barres horaires chez Yahoo, prolongés peu à peu par le cache. Des barres de 5 minutes (export Tradovate, Databento) donneraient plus de matière.
- **Microstructure estimée** : le delta affiché vient du prix et du volume des barres. Un flux réel (Tradovate, Databento) remplacerait `bar_micro` dans `esf/micro.py`.
- **Gamma des options** : repose sur l'hypothèse que les teneurs de marché sont longs calls et courts puts. La redistribution de données CBOE sur un site public est soumise à leurs conditions.
- **Modèles volontairement simples** : gradient boosting, régression logistique, mélange gaussien. Les réseaux profonds de la feuille de route (LSTM, Temporal Fusion Transformer), le triple-barrier et le meta-labeling ne sont pas intégrés : avec ~1 000 créneaux, ils sur-apprendraient. À reconsidérer avec des barres de 5 minutes.
- **Changements d'heure** : les créneaux sont à l'heure de Paris ; environ quatre semaines par an, le 14h-16h est décalé d'une heure par rapport à l'ouverture de Wall Street.
- **Roulement du contrat continu** corrigé par heuristique : à surveiller après chaque échéance trimestrielle.
- Le détail des constats et de ce qui reste ouvert est dans `AUDIT.md`.

## Tests

```bash
python -m pytest
```

Ils vérifient notamment qu'aucune variable n'utilise de donnée postérieure au créneau, que les découpes de validation sont purgées, que le pipeline détecte un signal connu et reste neutre sur du bruit, et que le chemin « données réelles » fonctionne de bout en bout.

## Avertissement

Information et éducation uniquement. Les prévisions sont probabilistes, peuvent être fausses, et n'ont pas vocation à déclencher des ordres automatiques. Respectez les conditions d'utilisation des fournisseurs de données avant toute diffusion publique : la redistribution de données de marché est souvent restreinte.

## v1.1.1 : options SPX plus robustes
- CBOE est interrogé avec des en-têtes de navigateur. S'il refuse encore (403), la chaîne Yahoo (^SPX) prend le relais ; ses grecques (delta, gamma, vega, theta, rho) sont recalculées en Black-Scholes.
- Contrôle indépendant à chaque calcul : Black-76 avec prix à terme déduit de la parité call-put. L'écart sur l'exposition gamma est affiché dans « Marché » et « Données ». Ce n'est pas une méthode attribuée à un acteur précis, seulement la formule standard des options sur indice.
- Si les deux sources échouent, le calcul continue sans options (le site l'indique).

## v1.2.0 : fiabilité de la mesure
- Validation des prix : colonnes numériques, volumes non négatifs, et avertissement « Qualité des prix » (Données) en cas de saut supérieur à 6 % entre deux barres ou de trop de barres sans volume.
- Tests multiples : `performance.json` contient `multiplicity` (nombre de comparaisons, seuil corrigé) et le site l'affiche sous les critères de passage.
- `data/model_state.json` garde, à chaque changement de niveau, la date et les scores (Brier, AUC, erreur d'amplitude, couverture) qui l'ont justifié.
- Suivi : message de prudence entre 30 et 100 créneaux jugés ; aucune conclusion sur la direction avant 100.
- Test de Black-Scholes sur des valeurs analytiques recalculées indépendamment.

Non retenu, car sans effet sur la qualité de la prédiction : valeurs « précédent / consensus / publié » du calendrier, nouvelle refonte du site, changement de versions des actions GitHub (les avertissements Node.js 20 sont sans effet sur le calcul).
Non possible gratuitement : un vrai carnet d'ordres du future ES. Les données de niveau 2 sont payantes (CME) ; le site garde l'estimation par barre, étiquetée comme telle, et accepte un fichier `data/extras.csv` fourni par vous.

## v1.2.1 : site
- `site/assets/lib.js` : fonctions pures (glossaire, contrôle de version des fichiers, calcul du budget, position dans la fourchette), testées sous Node (`node tests/js/test_lib.js`) et par `pytest`.
- Chaque fichier JSON porte `schema_version` (2). Le site contrôle chaque fichier séparément : un fichier absent, mal formé ou d'une autre version n'affiche qu'un message à la place de la section concernée, jamais une page blanche. Seul `latest.json` est indispensable.
- Infobulles (souris et clavier) sur amplitude, fourchette, AUC, Brier, 2 pour 1, gamma, flip, VIX, « Pas de signal », etc.
- Graphique « prévu contre réalisé » dans le suivi ; bandeau d'avertissement permanent en bas de l'écran.
- Les fichiers du site restent dans `site/assets/` (`style.css`, `app.js`, `lib.js`) pour ne pas changer la structure du projet.

## v1.3.0 : amplitude, excursions, stop/objectif, amélioration continue
- **VIX1D et options (point 1)** : série `^VIX1D` (Yahoo, repli CBOE) et variables `vix1d_move`, `vix1d_vs_vix`, `rv_vs_vix1d`. Le prix du straddle à la monnaie de l'échéance la plus proche est calculé à chaque passage, affiché, et enregistré dans `data/options_history.csv` (colonne `imp_move`). Il devient variable (`x_imp_move`) dès 300 jours.
- **Moteurs d'amplitude (point 2)** : modèle principal, VIX calibré, VIX1D calibré, HAR (volatilité réalisée jour/semaine/mois, profil horaire, jours de publication, VIX1D, options) et moyenne HAR + modèle. Le moteur en service est choisi hors-échantillon avec marge (1 %) et majorité de blocs.
- **Excursions (point 3)** : hausse et baisse maximales depuis l'entrée, médiane et niveau prudent (80 %), par gradient boosting contre une référence de quantiles historiques ; le modèle n'est publié que s'il la bat.
- **Stop et objectif (point 4)** : `esf/passage.py` simule le créneau (mouvement brownien, volatilité tirée de l'amplitude, dérive tirée de la probabilité seulement si la direction est validée) et donne la probabilité de toucher l'objectif avant le stop, l'espérance nette, et le stop d'espérance maximale. Pas de trade si l'espérance est négative. Un coefficient de volatilité est appris sur les probabilités de toucher un niveau (connues exactement avec les hauts et bas).
- **Amélioration continue** : `esf/champion.py`. Les états sont dans `data/model_state.json` (`range_engine`, `excursion`). Un contrôle compare l'erreur réelle des prévisions publiées à celle du test : au-delà de 1,5 fois, repli sur le VIX calibré.
- Rien de cela ne crée un avantage directionnel : la direction reste proche de 50 % et « Pas de signal » s'affiche tant que les critères ne sont pas validés.

## Direction (v1.4.0)

Couche `esf/direction/` : pour chaque créneau, quatre modèles estiment la probabilité que le prix de sortie
(10h00 Paris pour 08h-10h, 16h00 pour 14h-16h) soit **strictement** plus haut que le prix de référence
(égalité exclue). Rien n'est affiché comme signal tant que les critères ci-dessous ne sont pas franchis.

| Modèle | Principe |
|---|---|
| 1 | régression logistique L2 + calibration de Platt (rendements 1/3/6 barres, écart à la clôture, VIX, pente, macro) |
| 2 | gradient boosting (scikit-learn `HistGradientBoostingClassifier` ; LightGBM/XGBoost non requis), profondeur 3, arrêt précoce |
| 3 | score momentum / écart à la moyenne / clôture / POC / VPOC de la séance précédente, calibré (Platt) ; « données insuffisantes » sans 5 min |
| 4 | taux de base bayésien Beta(1,1) par créneau : la référence naïve (jamais « retenue ») |

**Critères figés** (`esf/direction/config.py`, à ne jamais ajuster après avoir vu un résultat) : AUC > 0,53 avec borne
basse du bootstrap > 0,50 ; calibration à 5 points près ; Brier meilleur que le modèle 4 ; gain net de coûts positif avec
t > 2 ; au moins 100 créneaux. Vote à la majorité des modèles retenus ; aucun retenu ou égalité → « Pas de signal ».

**Prix de référence.** Historique : dernière cotation avant le créneau (la clôture de la barre 1 h qui se termine à t0 est la
dernière cotation 5 min). Usage réel : prix saisi sur le site (`data/user_ref_prices.csv`, source « saisi »).

**Import de barres 5 min** (pour le modèle 3, car Yahoo ne donne que 60 jours) :
`python -m esf direction import export.csv --tz UTC` — colonnes `timestamp,open,high,low,close,volume` (prix en points,
barres 1 ou 5 min, heure de début de barre). Contrôles : doublons, valeurs invalides, trous, sauts > 1,5 % (roulement de
contrat, signalés mais non ajustés). Résultat : `data/imported/es_5m.csv.gz` + `report.json`.

**Apprentissage.** Journal `data/direction_log.csv` (une ligne par créneau, écrite avant le créneau, jamais réécrite
ensuite). Réentraînement seulement au-delà de 300 créneaux, puis tous les 50 nouveaux ; état dans
`data/model_state.json` (clé `direction`), version précédente conservée dans `data/direction_models/previous` ;
retour arrière : `python -m esf direction rollback`.

**Journal de trades.** Formulaire du site → export CSV (`user_trades.csv`) à déposer dans `data/` sur GitHub. Réussite d'un
trade = gain net après 0,75 pt de coûts > 0, comptée séparément de la justesse des modèles.

### Vérifier
```
python -m pytest tests/test_direction.py -q      # 16 tests attendus, sans réseau
node tests/js/test_lib.js                        # 11 tests attendus
python -m esf demo                               # puis ouvrir site/index.html, section « Direction »
python -m http.server -d site 8000               # http://localhost:8000/#direction
```
Sur les données de démonstration (sans signal), on doit voir « Pas de signal » et des modèles « non retenus ».
