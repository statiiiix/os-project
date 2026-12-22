"""AI module: learns to predict deadlock risk and recommends a strategy.

How it works
1. Data: run the *naive* Dining Philosophers simulation many times with random
   settings and record whether the watchdog found a deadlock (label 1) or not (0).
2. Model: logistic regression, written from scratch (standard library only), trained
   with gradient descent on standardized features.
3. Use: before running a workload, the advisor predicts its deadlock probability,
   explains which factor drives the risk most, and recommends a strategy:
   prevention (resource ordering / waiter) when risk is high.

The trained model is stored as JSON (models/deadlock_model.json), so the
demo does not need to retrain every time.
"""
from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from .dining import run_dining_philosophers

DEFAULT_MODEL_PATH = Path(__file__).parent / "models" / "deadlock_model.json"

FEATURE_NAMES = ["philosophers", "meals", "think_ms", "eat_ms", "grab_ms", "hold_wait_ratio"]


def extract_features(philosophers: int, meals: int, think_time: float,
                     eat_time: float, grab_delay: float) -> list[float]:
    """Turn a workload configuration into the model's feature vector.

    hold_wait_ratio is the share of each cycle that a philosopher spends
    holding one fork while waiting for another. This is the Coffman
    "hold and wait" condition, expressed as a number.
    """
    cycle = think_time + eat_time + grab_delay
    hold_wait = grab_delay / cycle if cycle > 0 else 0.0
    return [float(philosophers), float(meals), think_time * 1000, eat_time * 1000,
            grab_delay * 1000, hold_wait]


# ---------------------------------------------------------------- model ---

class LogisticRegression:
    """Binary logistic regression trained with batch gradient descent."""

    def __init__(self) -> None:
        self.weights: list[float] = []
        self.bias = 0.0
        self.mean: list[float] = []
        self.std: list[float] = []

    @staticmethod
    def _sigmoid(z: float) -> float:
        if z < -60:
            return 0.0
        if z > 60:
            return 1.0
        return 1.0 / (1.0 + math.exp(-z))

    def _scale(self, x: Sequence[float]) -> list[float]:
        return [(v - m) / s for v, m, s in zip(x, self.mean, self.std)]

    def fit(self, X: list[list[float]], y: list[int], lr: float = 0.3,
            epochs: int = 2000, l2: float = 0.01) -> "LogisticRegression":
        if not X or len(X) != len(y):
            raise ValueError("X and y must be non-empty and the same length")
        n, d = len(X), len(X[0])
        self.mean = [sum(row[j] for row in X) / n for j in range(d)]
        self.std = [max(1e-9, math.sqrt(sum((row[j] - self.mean[j]) ** 2 for row in X) / n))
                    for j in range(d)]
        Xs = [self._scale(row) for row in X]
        self.weights = [0.0] * d
        self.bias = 0.0
        for _ in range(epochs):
            grad_w = [0.0] * d
            grad_b = 0.0
            for xi, yi in zip(Xs, y):
                err = self._sigmoid(sum(w * v for w, v in zip(self.weights, xi)) + self.bias) - yi
                for j in range(d):
                    grad_w[j] += err * xi[j]
                grad_b += err
            self.weights = [w - lr * (g / n + l2 * w) for w, g in zip(self.weights, grad_w)]
            self.bias -= lr * grad_b / n
        return self

    def predict_proba(self, x: Sequence[float]) -> float:
        xs = self._scale(x)
        return self._sigmoid(sum(w * v for w, v in zip(self.weights, xs)) + self.bias)

    def contributions(self, x: Sequence[float]) -> list[float]:
        """Per-feature contribution to the log-odds (for explaining a prediction)."""
        return [w * v for w, v in zip(self.weights, self._scale(x))]

    def accuracy(self, X: list[list[float]], y: list[int]) -> float:
        if not X:
            return 0.0
        hits = sum((self.predict_proba(x) >= 0.5) == bool(t) for x, t in zip(X, y))
        return hits / len(X)

    def to_dict(self) -> dict:
        return {"weights": self.weights, "bias": self.bias, "mean": self.mean, "std": self.std}

    @classmethod
    def from_dict(cls, data: dict) -> "LogisticRegression":
        model = cls()
        model.weights, model.bias = data["weights"], data["bias"]
        model.mean, model.std = data["mean"], data["std"]
        return model


# ----------------------------------------------------------------- data ---

def random_config(rng: random.Random) -> dict:
    return dict(philosophers=rng.randint(2, 8), meals=rng.randint(1, 4),
                think_time=rng.uniform(0, 0.02), eat_time=rng.uniform(0, 0.015),
                grab_delay=rng.choice([0.0, rng.uniform(0, 0.005), rng.uniform(0, 0.03)]))


def generate_training_data(samples: int = 80, seed: int = 0,
                           progress: Optional[Callable[[int, int], None]] = None
                           ) -> tuple[list[list[float]], list[int]]:
    """Run the naive simulation ``samples`` times and label each run deadlocked or not."""
    rng = random.Random(seed)
    X, y = [], []
    for i in range(samples):
        cfg = random_config(rng)
        result = run_dining_philosophers(strategy="naive", time_limit=3.0,
                                         seed=rng.randrange(1 << 30), **cfg)
        X.append(extract_features(**cfg))
        y.append(1 if result.deadlocked else 0)
        if progress:
            progress(i + 1, samples)
    return X, y


# -------------------------------------------------------------- advisor ---

@dataclass
class Recommendation:
    risk: float
    strategy: str
    reason: str
    top_factor: str

    def summary(self) -> str:
        level = "HIGH" if self.risk >= 0.6 else "MEDIUM" if self.risk >= 0.25 else "LOW"
        return (f"Predicted deadlock risk with naive locking: {self.risk:.0%} ({level})\n"
                f"  main factor: {self.top_factor}\n"
                f"  recommended strategy: {self.strategy} - {self.reason}")


class DeadlockAdvisor:
    def __init__(self, model: LogisticRegression, meta: Optional[dict] = None):
        self.model = model
        self.meta = meta or {}

    # -- training / persistence --
    @classmethod
    def train(cls, samples: int = 80, seed: int = 0,
              progress: Optional[Callable[[int, int], None]] = None) -> "DeadlockAdvisor":
        X, y = generate_training_data(samples, seed, progress)
        idx = list(range(len(X)))
        random.Random(seed).shuffle(idx)
        cut = max(1, int(len(idx) * 0.75))
        train_idx, test_idx = idx[:cut], idx[cut:]
        Xtr, ytr = [X[i] for i in train_idx], [y[i] for i in train_idx]
        Xte, yte = [X[i] for i in test_idx], [y[i] for i in test_idx]
        model = LogisticRegression().fit(Xtr, ytr)
        meta = {"samples": len(X), "deadlock_rate": sum(y) / len(y),
                "train_accuracy": model.accuracy(Xtr, ytr),
                "test_accuracy": model.accuracy(Xte, yte) if Xte else None,
                "features": FEATURE_NAMES}
        return cls(model, meta)

    def save(self, path: Path = DEFAULT_MODEL_PATH) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"model": self.model.to_dict(), "meta": self.meta}, indent=2))
        return path

    @classmethod
    def load(cls, path: Path = DEFAULT_MODEL_PATH) -> "DeadlockAdvisor":
        data = json.loads(Path(path).read_text())
        return cls(LogisticRegression.from_dict(data["model"]), data.get("meta"))

    @classmethod
    def load_or_train(cls, path: Path = DEFAULT_MODEL_PATH, **train_kwargs) -> "DeadlockAdvisor":
        try:
            return cls.load(path)
        except (OSError, ValueError, KeyError):
            advisor = cls.train(**train_kwargs)
            advisor.save(path)
            return advisor

    # -- inference --
    def predict_risk(self, philosophers: int = 5, meals: int = 3, think_time: float = 0.01,
                     eat_time: float = 0.01, grab_delay: float = 0.0) -> float:
        return self.model.predict_proba(
            extract_features(philosophers, meals, think_time, eat_time, grab_delay))

    def recommend(self, philosophers: int = 5, meals: int = 3, think_time: float = 0.01,
                  eat_time: float = 0.01, grab_delay: float = 0.0) -> Recommendation:
        x = extract_features(philosophers, meals, think_time, eat_time, grab_delay)
        risk = self.model.predict_proba(x)
        contrib = self.model.contributions(x)
        j = max(range(len(contrib)), key=lambda k: contrib[k])
        top = f"{FEATURE_NAMES[j]} = {x[j]:.3g} (pushes risk {'up' if contrib[j] > 0 else 'down'})"

        if risk >= 0.6:
            strategy = "ordered"
            reason = ("high risk of circular wait: use resource ordering, which makes "
                      "deadlock impossible without limiting how many threads run")
        elif risk >= 0.25:
            strategy = "waiter"
            reason = ("moderate risk: limit concurrent fork requests to N-1 with a "
                      "semaphore, which prevents deadlock with little overhead")
        else:
            strategy = "naive"
            reason = ("low risk: naive locking will likely work, but the watchdog "
                      "should stay on to detect and recover from any deadlock")
        return Recommendation(risk, strategy, reason, top)
