# Audit de la première version (phase 0)

Périmètre : le script `es_window_model.py` (v1), relu ligne à ligne. Chaque constat dit ce qui posait problème, ce qui a changé dans ce dépôt, et ce qui reste ouvert.

**Verdict de la phase 0** : la v1 fonctionnait comme prototype, mais ne permettait pas de savoir si le modèle apportait quelque chose. Les résultats n'avaient ni intervalle de confiance, ni test hors-échantillon assez strict, ni calibration. Les points ci-dessous sont corrigés ou documentés ; le critère de passage (« v1 reproduite, aucune fuite détectée ») est couvert par les tests `tests/test_features.py`.

## Constats

| # | Problème dans la v1 | Pourquoi c'est gênant | Dans cette version |
|---|---|---|---|
| 1 | Le benchmark « mouvement implicite du VIX » est multiplié par un facteur arbitraire de 1,6 (`vix_move * 1.6`). | Un benchmark mal réglé rend la comparaison inéquitable, dans un sens ou dans l'autre. | Le benchmark utilise le facteur théorique 1,596 (espérance du haut-bas d'un mouvement brownien, `2·√(2/π)·σ`), sans réglage libre. |
| 2 | L'AUC et la précision sont rapportées sans intervalle de confiance. La précision « si abs(p − 0,5) > 8 points » est un seuil choisi après coup. | Avec environ 1 000 créneaux, un écart de 0,52 à 0,53 d'AUC est compatible avec le hasard. | Intervalle de confiance de l'AUC par bootstrap par blocs. La direction n'est publiée comme signal que si la borne basse dépasse 0,50 **et** que le score de Brier bat la prévision naïve. |
| 3 | Les probabilités du gradient boosting ne sont pas calibrées. | Un « 62 % » du modèle n'est pas un 62 % réel : les arbres sont sur-confiants sur peu de données. | Moyenne d'un gradient boosting et d'une régression logistique, puis calibration de Platt sur un bloc réservé. Table de calibration publiée sur le site. |
| 4 | Les quantiles 10 % et 90 % sont des régressions quantiles brutes, sans garantie de couverture ni protection contre le croisement. | La fourchette annoncée à 80 % peut en couvrir 65 % ou 92 %. | Régressions quantiles du rendement normalisé par le VIX, puis correction conforme (CQR). La couverture hors-échantillon est un critère de passage (0,75 à 0,85). |
| 5 | `TimeSeriesSplit(gap=2)` avec des variables calculées sur 120 barres. | Aucun délai de sécurité proportionnel à l'horizon des variables. | Découpes avec purge et embargo : l'entraînement ne contient que des créneaux terminés au moins 12 h avant le test. |
| 6 | `predict_now` ne saute pas les week-ends. | Un lancement le samedi produit une prévision pour un créneau où l'ES est fermé. | `next_window_start` exclut samedi et dimanche. |
| 7 | La v1 ne garde aucune trace des prévisions publiées. | Sans archive, impossible de faire le seul test honnête : comparer chaque prévision au résultat, après coup. | Journal `data/forecast_log.csv`, rapprochement automatique avec le réel, suivi affiché sur le site. |
| 8 | `macro.csv` est localisé avec `tz_localize(TZ)` sans gestion des heures ambiguës ni des fichiers déjà horodatés. | Plantage possible aux changements d'heure ou avec un export qui porte déjà un fuseau. | Lecture tolérante : un fuseau présent est converti, un fuseau absent est supposé être celui de Paris. |
| 9 | Aucune gestion du **roulement trimestriel** du contrat continu `ES=F`. | Yahoo ne rend pas ce contrat ajusté : chaque échéance (mars, juin, septembre, décembre) laisse un saut de 0,5 % à 1 % qui fausse volatilité et rendements des variables. | `fix_roll_gaps` détecte le saut dans les douze jours qui précèdent le 3e vendredi du mois d'échéance et ajuste l'historique. Couvert par des tests. |
| 10 | Historique limité aux 730 jours de Yahoo, redéchargé en entier à chaque lancement. | Peu de créneaux (environ 1 000) pour entraîner des modèles de plusieurs dizaines de variables. | Cache `data/cache/es_1h.csv.gz` fusionné à chaque lancement : l'historique grandit avec le temps. |
| 11 | Un échec réseau de Yahoo lève une erreur immédiate. | Une coupure ponctuelle suffirait à faire échouer une exécution planifiée. | Trois tentatives espacées avant d'abandonner, avec un message d'erreur explicite. |
| 12 | Aucun test automatisé. | Une modification peut réintroduire une fuite d'information sans que personne le voie. | plus de 55 tests : absence de fuite, découpes purgées, détection d'un signal connu, absence de faux signal sur du bruit, journal, chemin « live ». |

## Ce qui reste ouvert

- **Changements d'heure.** Les créneaux sont fixés à l'heure de Paris. Environ quatre semaines par an (fin mars, début avril, fin octobre), l'écart avec New York est d'une heure de moins ou de plus : le créneau 14h-16h ne correspond alors plus exactement à l'ouverture de Wall Street. Non corrigé.
- **Barre en cours.** Le pipeline utilise toutes les barres antérieures au créneau, y compris la barre horaire en cours si le calcul tourne dans l'heure qui précède. À l'entraînement, la dernière barre est complète. L'écart est faible, mais réel.
- **Taille d'échantillon.** Environ 1 000 créneaux au départ : c'est l'obstacle principal, pas le choix du modèle. C'est pourquoi les modèles profonds (LSTM, Temporal Fusion Transformer), le triple-barrier et le meta-labeling de la feuille de route ne sont **pas** intégrés : ils n'apporteraient que du sur-apprentissage à ce stade.
- **Régimes de marché.** Un mélange gaussien à deux états (calme / agité) remplace le modèle de Markov caché (HMM) prévu : plus simple, sans dépendance supplémentaire.
- **Options et valorisation (phases 3 et 4).** Seule la prise en charge est livrée : un fichier `data/extras.csv` ajoute des variables quotidiennes (gamma des dealers, murs d'options, CAPE, PER prévisionnel…). Aucune donnée n'est fournie, car ces séries sont payantes ou soumises à licence. Tant que le fichier est absent, le site l'indique.
- **Roulement.** La correction repose sur une heuristique (écart d'au moins 0,25 % et 8 fois l'écart médian, dans une fenêtre autour de l'échéance). À surveiller après chaque échéance trimestrielle.

## Mise à jour v1.1

- **Prix de référence** : corrigé (cotation 5 minutes, barre en cours retirée). Résolu l'écart signalé plus haut sur la « barre en cours ».
- **Panne d'une source** : Yahoo, CBOE, FRED en chaîne de repli ; cache de repli pour l'ES ; seul l'ES et le VIX restent indispensables.
- **Sans avantage directionnel, la règle 2 pour 1 perd** : mesuré sur données synthétiques sans signal (réussite 31 % pour un seuil de rentabilité de 37 %, t ≈ -4). Le site n'émet donc de plan que si la direction est validée.
- **Reste ouvert** : formats réels CBOE et Yahoo Calendars à confirmer ; dates d'emploi reconstituées par règle (jours fériés approximés) ; flux réel absent ; phases 4 (valorisation) toujours sans données.

## Mise à jour v1.2.0
- Vérifié par tests sans réseau : repli CBOE -> Yahoo, grecques Black-Scholes contre valeurs analytiques, contrôle Black-76, validation des prix, relais de niveaux, règle de risque.
- Non vérifié contre les vrais services : format exact de la chaîne CBOE et de la chaîne Yahoo (^SPX), accès réel depuis les serveurs GitHub (CBOE a refusé sans en-têtes de navigateur).
- Limite inchangée : la direction reste proche de 50 % ; « Pas de signal » s'affiche tant que les critères ne sont pas validés hors échantillon.

## Mise à jour v1.3.0
- Vérifié sans réseau : simulation stop/objectif (1/3 de réussite et espérance égale à l'opposé des coûts sans dérive, avec correction de surveillance discrète), couverture 50/80 % des excursions, calibration des probabilités de toucher un niveau, règle de bascule champion/challenger (marge et majorité de blocs), activation automatique d'une variable rare à 300 lignes, migration de l'ancien fichier d'historique d'options.
- Non vérifié contre les vrais services : existence et format de `^VIX1D` chez Yahoo et de `VIX1D_History.csv` chez CBOE ; prix bid/ask de la chaîne d'options pour le straddle (sinon repli sur 0,798 x IV x racine(T) x S).
- Limite : le planificateur suppose un mouvement brownien (pas de sauts, pas de gaps intra-créneau) ; son coefficient de volatilité corrige l'amplitude moyenne, pas la forme des queues. Sur les données de démonstration, la règle « espérance positive » rejouée perd (t = -3,9) parce que la probabilité de hausse du modèle n'a aucun contenu : c'est le comportement attendu, et c'est pourquoi le plan exige une direction validée.
- Historique : Yahoo ne donne que 60 jours de barres de 5 minutes. Les caches `data/cache/` et `data/options_history.csv` s'enrichissent à chaque passage ; aucune variable rare n'est utilisée avant 300 lignes renseignées.

## v1.4.0 — couche Direction
Fichiers existants modifiés (minimum) : `esf/pipeline.py` (appel isolé en try/except avant l'écriture), `esf/publish.py`
(paramètre `extra`, écrit `direction.json`), `esf/__main__.py` (sous-commande `direction`), `esf/config.py` (version),
`.github/workflows/forecast.yml` (ajoute le journal, les modèles et l'import au commit), `site/assets/app.js`,
`site/index.html`, `site/assets/style.css`, `site/assets/lib.js` (tradeResult, checkRules, toCsv), `.gitignore`.
Points d'interprétation : modèle 4 jamais retenu (il ne peut pas battre sa propre référence) ; POC = seau de prix le plus
volumineux, VPOC = prix de la barre 5 min la plus volumineuse ; modèle 3 : signes a priori fixes + Platt ; critères évalués sur
l'historique hors-échantillon (validation purgée avec embargo) puis sur les créneaux archivés avant leur déroulement.
Non testé : réseau, vraies données (aucun import CSV réel essayé), GitHub Pages, exécution du workflow.
