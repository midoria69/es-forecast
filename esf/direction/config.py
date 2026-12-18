"""Configuration FIGÉE de la couche Direction.

Tous les seuils ci-dessous sont fixés AVANT de regarder un résultat. Les modifier après coup pour
faire passer un modèle serait tricher : ne pas le faire (voir README, section Direction).
"""
from ..config import WINDOWS

# Heure de sortie (heure de Paris) : fin de chaque créneau.
EXIT_HOUR = {k: w.h1 for k, w in WINDOWS.items()}          # EU -> 10h, US -> 16h
MODEL_IDS = ["m1", "m2", "m3", "m4"]
MODEL_NAMES = {
    "m1": "Régression logistique (L2, calibrée Platt)",
    "m2": "Gradient boosting (arbres peu profonds)",
    "m3": "Momentum / retour à la moyenne / niveaux",
    "m4": "Taux de base bayésien du créneau (référence)",
}

# Profil de volume : taille d'un seau de prix, en points ES (1 tick = 0,25).
BUCKET_PTS = 0.25
SESSION_TZ = "America/New_York"          # séance régulière américaine 09h30-16h00 heure de New York
SESSION_OPEN, SESSION_CLOSE = (9, 30), (16, 0)
SESSION_BARS_5M = 78                      # nombre de barres de 5 min dans la séance régulière
MIN_SESSION_COVERAGE = 0.90               # part minimale de barres présentes pour fabriquer un profil

# Critères de rétention d'un modèle (calculés hors-échantillon, jamais modifiés après coup).
GATE_AUC = 0.53
GATE_AUC_CI_LOW = 0.50
GATE_ECE = 0.05                           # écart de calibration moyen pondéré toléré (5 points)
GATE_T = 2.0
MIN_WINDOWS = 100                         # créneaux minimum pour juger un modèle
CALIB_BINS = 5

# Coût et valeur du point (règles de risque de l'utilisateur).
COST_PTS = 0.75
POINT_VALUE = 50.0
MAX_CONTRACTS_WINDOW = 1
MAX_CONTRACTS_DAY = 2
MAX_LOSS_DAY_USD = 1000.0

# Apprentissage.
RETRAIN_MIN_HISTORY = 300                 # pas de modèle appris en dessous de ce nombre de créneaux
RETRAIN_EVERY = 50                        # nouveaux créneaux avant un nouvel entraînement
N_SPLITS = 5
EMBARGO_HOURS = 12
M3_MIN_ROWS = 60                          # lignes d'apprentissage minimales pour le modèle 3
CLIP = (0.02, 0.98)

REPO_URL = "https://github.com/midoria69/es-forecast"
