# Single source of truth for all tunable hyperparameters.
# Import Config from here; do not hardcode these values in other modules.

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field


@dataclass
class Config:
    # ------------------------------------------------------------------
    # Clustering
    # ------------------------------------------------------------------
    distance_threshold: float = 0.45    # cosine distance to merge posts (sim ≥ 0.55)
    min_posts_to_cluster: int = 3       # buckets smaller than this use singletons

    # ------------------------------------------------------------------
    # Event extraction (TF-IDF keywords & category selection)
    # ------------------------------------------------------------------
    min_df: int = 1                     # minimum document frequency for TF-IDF terms
    top_keywords: int = 8               # keywords kept per cluster
    top_categories: int = 5             # categories kept per cluster

    # ------------------------------------------------------------------
    # Causality graph construction
    # ------------------------------------------------------------------
    alpha: float = 0.85                 # weight on semantic (cosine) similarity
    beta: float = 0.15                  # weight on category Jaccard similarity
    max_lag: int = 6                    # maximum time-step look-back for causal edges
    lag_decay: float = 0.85             # weight multiplier per extra lag step (1.0 = no decay)
    min_edge_weight: float = 0.10       # minimum edge weight to retain after decay
    momentum_decay: float = 0.5         # driver-score decay across older buckets

    # ------------------------------------------------------------------
    # Prediction
    # ------------------------------------------------------------------
    min_pred_score: float = 0.10        # minimum accumulated score to include in predictions
    top_k: int = 10                     # maximum predictions per horizon
    default_horizon: int = 3            # number of future buckets to predict
    hit_threshold: float = 0.55         # cosine similarity threshold for hit-rate evaluation

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @classmethod
    def default(cls) -> Config:
        return cls()

    @classmethod
    def from_dict(cls, d: dict) -> Config:
        valid = cls.__dataclass_fields__
        return cls(**{k: v for k, v in d.items() if k in valid})

    def to_dict(self) -> dict:
        return asdict(self)

    def run_id(self) -> str:
        """
        8-char hex hash of all parameter values.
        Stable: same params → same id across processes and machines.
        """
        serialized = json.dumps(self.to_dict(), sort_keys=True)
        return hashlib.sha256(serialized.encode()).hexdigest()[:8]

    def diff(self) -> dict:
        """Return only the parameters that differ from Config.default()."""
        defaults = Config.default().to_dict()
        return {k: v for k, v in self.to_dict().items() if v != defaults[k]}
