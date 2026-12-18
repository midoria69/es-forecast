"""Constantes du projet : fuseau, créneaux, version, avertissement."""
from dataclasses import dataclass

TZ = "Europe/Paris"
MODEL_VERSION = "1.4.0"
SCHEMA_VERSION = 2   # version des fichiers JSON publiés ; le site la vérifie (site/assets/lib.js)

DISCLAIMER = (
    "Information et éducation uniquement, pas un conseil en investissement. "
    "Les prévisions sont probabilistes, peuvent être fausses et n'ont pas vocation à "
    "déclencher des ordres automatiques. Tester d'abord sur compte démo."
)


@dataclass(frozen=True)
class WindowSpec:
    id: str
    label: str
    h0: int  # heure de début, heure de Paris
    h1: int  # heure de fin (exclue), heure de Paris

    @property
    def hours(self) -> int:
        return self.h1 - self.h0


WINDOWS = {
    "EU": WindowSpec("EU", "08h-10h", 8, 10),
    "US": WindowSpec("US", "14h-16h", 14, 16),
}

# Colonnes qui ne sont jamais des variables explicatives.
TARGET_COLS = ["y_ret", "y_up", "y_range", "y_maxup", "y_maxdn"]
META_COLS = ["window", "t_end", "entry"]

# Seuils des critères de passage (phases de la feuille de route).
GATE_AUC = 0.53
GATE_COVERAGE = (0.75, 0.85)
