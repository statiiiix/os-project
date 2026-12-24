"""AI Intrusion & Anomaly Detection Monitor for the OS Security Service.

Designed for the +3 bonus AI integration (Afifi + Ahmed).
- Uses scikit-learn's IsolationForest automatically when scikit-learn is installed.
- Falls back cleanly to a genuine pure-NumPy Isolation Forest (Liu et al., 2008)
  so it runs out-of-the-box with zero extra installation blockers.
- Runs on a dedicated background thread consuming SecurityService.get_event_queue(),
  extracting behavioral window features and calling sys_flag_suspicious_session()
  when brute-force or privilege-escalation anomalies are detected.
"""

from __future__ import annotations

import logging
import math
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

try:
    from sklearn.ensemble import IsolationForest as _SklearnIsolationForest
    HAS_SKLEARN = True
except ImportError:
    _SklearnIsolationForest = None
    HAS_SKLEARN = False

if TYPE_CHECKING:
    from .service import SecurityService

logger = logging.getLogger("os_sim.security.ai")

IGNORED_EVENTS = {
    "AI_ANOMALY_ALERT",
    "SYSTEM_INIT",
    "SESSION_EXPIRED",
    "ACCOUNT_AUTO_UNLOCKED",
    "ACCOUNT_UNLOCKED",
    "LOGOUT",
}

FAILURE_LOGIN_EVENTS = {"LOGIN_FAILED", "LOGIN_BLOCKED_LOCKED", "ACCOUNT_LOCKED"}


# ----------------------------------------------------------------------
# Genuine Pure-NumPy Isolation Forest (fallback when sklearn is absent)
# ----------------------------------------------------------------------
def _avg_path_length_c(n: int) -> float:
    """Average path length of unsuccessful search in a BST of n points."""
    if n <= 1:
        return 0.0
    if n == 2:
        return 1.0
    harmonic = math.log(n - 1) + 0.5772156649
    return 2.0 * harmonic - (2.0 * (n - 1) / n)


@dataclass
class _IsoNode:
    size: int
    feature: int = -1
    threshold: float = 0.0
    feat_min: float = 0.0
    feat_max: float = 0.0
    left: _IsoNode | None = None
    right: _IsoNode | None = None


class NumpyIsolationForest:
    """Pure-NumPy Isolation Forest implementing Liu et al. (2008) with range-aware isolation."""

    def __init__(
        self,
        n_estimators: int = 100,
        max_samples: int = 256,
        contamination: float = 0.02,
        random_state: int = 42,
    ) -> None:
        self.n_estimators = n_estimators
        self.max_samples = max_samples
        self.contamination = contamination
        self.random_state = random_state
        self._trees: list[_IsoNode] = []
        self._sample_size: int = 0
        self._threshold: float = 0.6

    def _build_tree(
        self, X: np.ndarray, depth: int, max_depth: int, rng: np.random.Generator
    ) -> _IsoNode:
        n_samples, _ = X.shape
        if depth >= max_depth or n_samples <= 1:
            return _IsoNode(size=n_samples)

        mins = X.min(axis=0)
        maxs = X.max(axis=0)
        valid_features = np.where(maxs > mins)[0]
        if len(valid_features) == 0:
            return _IsoNode(size=n_samples)

        feat = int(rng.choice(valid_features))
        fmin, fmax = float(mins[feat]), float(maxs[feat])
        split = float(rng.uniform(fmin, fmax))
        left_mask = X[:, feat] < split
        return _IsoNode(
            size=n_samples,
            feature=feat,
            threshold=split,
            feat_min=fmin,
            feat_max=fmax,
            left=self._build_tree(X[left_mask], depth + 1, max_depth, rng),
            right=self._build_tree(X[~left_mask], depth + 1, max_depth, rng),
        )

    def _path_length(self, x: np.ndarray, node: _IsoNode, depth: int = 0) -> float:
        if node.left is None or node.right is None or node.feature == -1:
            return depth + _avg_path_length_c(node.size)
        val = float(x[node.feature])
        # Range-aware isolation: values strictly outside the training support isolate immediately
        if val < node.feat_min or val > node.feat_max:
            return float(depth + 1)
        if val < node.threshold:
            return self._path_length(x, node.left, depth + 1)
        return self._path_length(x, node.right, depth + 1)

    def fit(self, X: np.ndarray) -> NumpyIsolationForest:
        X = np.asarray(X, dtype=float)
        n_samples = X.shape[0]
        self._sample_size = min(self.max_samples, n_samples)
        max_depth = max(1, math.ceil(math.log2(max(2, self._sample_size))))
        rng = np.random.default_rng(self.random_state)

        self._trees = []
        for _ in range(self.n_estimators):
            idx = rng.choice(n_samples, size=self._sample_size, replace=False)
            self._trees.append(self._build_tree(X[idx], 0, max_depth, rng))

        train_scores = self.anomaly_scores(X)
        quantile_level = max(0.90, min(0.995, 1.0 - self.contamination))
        self._threshold = float(np.quantile(train_scores, quantile_level))
        return self

    def anomaly_scores(self, X: np.ndarray) -> np.ndarray:
        """Return normalized anomaly scores in (0, 1]; closer to 1.0 = more anomalous."""
        X = np.asarray(X, dtype=float)
        if X.ndim == 1:
            X = X.reshape(1, -1)
        c_n = _avg_path_length_c(self._sample_size)
        if c_n == 0.0:
            return np.zeros(X.shape[0], dtype=float)

        scores = np.empty(X.shape[0], dtype=float)
        for i, row in enumerate(X):
            avg_h = sum(self._path_length(row, tree) for tree in self._trees) / len(self._trees)
            scores[i] = 2.0 ** (-avg_h / c_n)
        return scores

    def predict(self, X: np.ndarray) -> np.ndarray:
        """Return -1 for anomaly and +1 for normal (matching scikit-learn convention)."""
        scores = self.anomaly_scores(X)
        return np.where(scores > self._threshold, -1, 1)


# ----------------------------------------------------------------------
# Unified Anomaly Detector Wrapper & Feature Extraction
# ----------------------------------------------------------------------
def generate_synthetic_normal_data(n_samples: int = 600, seed: int = 42) -> np.ndarray:
    """Generate realistic normal OS security behavior windows for model training.

    Feature vector (5 features, counting ONLY failed/denied events for bursts):
      0: failed_logins_60s              (typically 0..2)
      1: denied_actions_60s             (typically 0..2)
      2: failed_rate_10s                (typically 0..2 failed/denied events)
      3: distinct_denied_resources_60s  (typically 0..2 distinct denied resources)
      4: failure_ratio_60s              (typically 0.0..0.50)
    """
    rng = np.random.default_rng(seed)
    failed_logins = rng.choice([0, 0, 0, 0, 0, 1, 1, 2], size=n_samples)
    denied_actions = rng.choice([0, 0, 0, 0, 1, 1, 2], size=n_samples)
    failed_rate_10s = np.minimum(
        failed_logins + denied_actions, rng.integers(0, 3, size=n_samples)
    )
    distinct_denied_res = np.minimum(denied_actions, rng.integers(0, 3, size=n_samples))
    total_est = np.maximum(
        1, failed_logins + denied_actions + rng.integers(2, 12, size=n_samples)
    )
    failure_ratio = np.clip((failed_logins + denied_actions) / total_est, 0.0, 0.50)

    return np.column_stack(
        [failed_logins, denied_actions, failed_rate_10s, distinct_denied_res, failure_ratio]
    ).astype(float)


class SecurityAnomalyDetector:
    """Wraps scikit-learn IsolationForest or NumpyIsolationForest for OS log scoring."""

    FEATURE_NAMES = [
        "failed_logins_60s",
        "denied_actions_60s",
        "failed_rate_10s",
        "distinct_denied_resources_60s",
        "failure_ratio_60s",
    ]

    def __init__(self, contamination: float = 0.02, random_state: int = 42) -> None:
        self.contamination = contamination
        self.random_state = random_state
        self.backend = "scikit-learn" if HAS_SKLEARN else "numpy-isolation-forest"
        if HAS_SKLEARN:
            self._model: Any = _SklearnIsolationForest(
                n_estimators=100,
                contamination=contamination,
                random_state=random_state,
            )
        else:
            self._model = NumpyIsolationForest(
                n_estimators=100,
                contamination=contamination,
                random_state=random_state,
            )
        self.is_trained = False
        self._mean: np.ndarray | None = None
        self._std: np.ndarray | None = None
        self._z_threshold: float = 4.5

    def fit_default(self, n_samples: int = 600) -> SecurityAnomalyDetector:
        """Train on synthetic baseline normal OS security behavior."""
        X_train = generate_synthetic_normal_data(n_samples=n_samples, seed=self.random_state)
        self._mean = X_train.mean(axis=0)
        self._std = np.maximum(X_train.std(axis=0), 1e-3)
        self._model.fit(X_train)
        # Learn unsupervised upper L2 standardized-distance threshold from training data
        z_norms = np.linalg.norm((X_train - self._mean) / self._std, axis=1)
        self._z_threshold = float(np.quantile(z_norms, 0.995) * 1.15)
        self.is_trained = True
        return self

    def score_features(self, features: list[float] | np.ndarray) -> tuple[bool, float]:
        """Score a single 5-feature behavioral vector.

        Combines Isolation Forest scoring with unsupervised standardized-distance
        scoring so extreme out-of-distribution spikes are caught reliably across
        both scikit-learn and pure-NumPy backends.

        Returns:
            (is_anomaly, risk_score) where risk_score is normalized in [0.0, 1.0].
        """
        if not self.is_trained:
            self.fit_default()

        vec = np.asarray(features, dtype=float).reshape(1, -1)
        pred = int(self._model.predict(vec)[0])
        is_iso_anomaly = pred == -1

        if HAS_SKLEARN:
            raw = float(self._model.decision_function(vec)[0])
            iso_risk = float(np.clip(0.5 - raw * 2.0, 0.0, 1.0))
        else:
            iso_risk = float(np.clip(self._model.anomaly_scores(vec)[0], 0.0, 1.0))

        # Standardized distance outside learned normal baseline
        z_norm = float(np.linalg.norm((vec[0] - self._mean) / self._std))
        is_dist_anomaly = z_norm > self._z_threshold
        dist_risk = float(np.clip(z_norm / (self._z_threshold * 1.5), 0.0, 1.0))

        is_anomaly = is_iso_anomaly or is_dist_anomaly
        risk_score = max(iso_risk, dist_risk) if is_anomaly else min(iso_risk, 0.49)
        return is_anomaly, round(risk_score, 4)

    def evaluate_simulation(self, seed: int = 99) -> dict[str, Any]:
        """Evaluate detector performance on simulated normal vs. attack traffic.

        Produces Precision, Recall, Accuracy, and F1-score for the lab report.
        """
        if not self.is_trained:
            self.fit_default()

        rng = np.random.default_rng(seed)

        # 100 unseen normal behavioral windows
        normal_X = generate_synthetic_normal_data(n_samples=100, seed=seed)

        # 50 brute-force attack windows (rapid failed logins)
        bf_failed = rng.integers(4, 13, size=50)
        bf_denied = rng.integers(0, 3, size=50)
        bf_rate = np.minimum(
            bf_failed + bf_denied,
            np.maximum(bf_failed, rng.integers(4, 14, size=50)),
        )
        bf_res = rng.integers(0, 3, size=50)
        bf_ratio = np.clip((bf_failed + bf_denied) / np.maximum(1, bf_rate), 0.70, 1.0)
        brute_force_X = np.column_stack([bf_failed, bf_denied, bf_rate, bf_res, bf_ratio])

        # 50 privilege-escalation / unauthorized scan windows (rapid Access Denied)
        pe_failed = rng.integers(0, 3, size=50)
        pe_denied = rng.integers(4, 16, size=50)
        pe_rate = np.minimum(
            pe_failed + pe_denied,
            np.maximum(pe_denied, rng.integers(4, 16, size=50)),
        )
        pe_res = rng.integers(4, 13, size=50)
        pe_ratio = np.clip((pe_failed + pe_denied) / np.maximum(1, pe_rate), 0.60, 1.0)
        priv_esc_X = np.column_stack([pe_failed, pe_denied, pe_rate, pe_res, pe_ratio])

        attack_X = np.vstack([brute_force_X, priv_esc_X])

        tp = fp = tn = fn = 0
        for row in normal_X:
            flagged, _ = self.score_features(row)
            if flagged:
                fp += 1
            else:
                tn += 1

        for row in attack_X:
            flagged, _ = self.score_features(row)
            if flagged:
                tp += 1
            else:
                fn += 1

        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        accuracy = (tp + tn) / (tp + tn + fp + fn)
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

        return {
            "backend": self.backend,
            "samples_tested": int(len(normal_X) + len(attack_X)),
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn,
            "accuracy": round(accuracy, 4),
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1_score": round(f1, 4),
        }


# ----------------------------------------------------------------------
# Background Multithreaded AI Security Monitor
# ----------------------------------------------------------------------
class AISecurityMonitor:
    """Real-time background thread monitoring SecurityService events for intrusions."""

    def __init__(
        self,
        security_service: SecurityService,
        *,
        detector: SecurityAnomalyDetector | None = None,
        auto_lock: bool = True,
        auto_revoke: bool | None = None,
        window_sec: float = 60.0,
        alert_cooldown_sec: float = 15.0,
        min_failed_events: int = 4,
    ) -> None:
        self._security = security_service
        self.detector = detector if detector is not None else SecurityAnomalyDetector().fit_default()
        self.auto_lock = auto_lock
        self.auto_revoke = auto_lock if auto_revoke is None else bool(auto_revoke)
        self.window_sec = window_sec
        self.alert_cooldown_sec = alert_cooldown_sec
        self.min_failed_events = min_failed_events

        self._user_failures: dict[str, deque[dict[str, Any]]] = {}
        self._user_total_ts: dict[str, deque[float]] = {}
        self._last_alert_time: dict[str, float] = {}
        self._last_mitigation_time: dict[str, float] = {}
        self._alerts: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def get_alerts(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._alerts)

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="AISecurityMonitorThread",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run_loop(self) -> None:
        ev_queue = self._security.get_event_queue()
        while not self._stop_event.is_set():
            try:
                event = ev_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self.process_event(event)
            except Exception as exc:  # pragma: no cover - defensive guard
                logger.exception("AISecurityMonitor error: %s", exc)

    def process_event(self, event: dict[str, Any]) -> dict[str, Any] | None:
        """Analyze one security event and trigger mitigation if anomalous.

        Only failed or denied events are counted toward anomaly bursts;
        successful events (e.g., copying a folder) never trigger alerts or locks
        and only contribute to the denominator of `failure_ratio_60s`.
        """
        etype = event.get("event_type", "")
        username = event.get("username")
        if not username or etype in IGNORED_EVENTS:
            return None

        now = float(event.get("timestamp", time.time()))
        cutoff = now - self.window_sec
        with self._lock:
            total_ts_win = self._user_total_ts.setdefault(username, deque())
            total_ts_win.append(now)
            while total_ts_win and total_ts_win[0] < cutoff:
                total_ts_win.popleft()

            # Successful actions never accumulate failure counts or trigger alerts
            if event.get("success", True):
                return None

            fail_win = self._user_failures.setdefault(username, deque())
            fail_win.append(event)
            while fail_win and float(fail_win[0].get("timestamp", 0.0)) < cutoff:
                fail_win.popleft()

            # Tolerate occasional benign typos / permission denials during normal use
            if len(fail_win) < self.min_failed_events:
                return None

            features = self._extract_features(fail_win, total_ts_win, now)
            is_anomaly, risk_score = self.detector.score_features(features)
            if not is_anomaly:
                return None

            # Strong evidence is required before auto-locking or revoking a session;
            # milder permission-denial anomalies stay alert-only.
            failed_logins, denied_actions, failed_rate_10s, _, _ = features
            strong_evidence = (
                failed_logins >= 4 or (denied_actions >= 5 and failed_rate_10s >= 4)
            ) and risk_score >= 0.70

            should_lock = self.auto_lock and strong_evidence
            should_revoke = self.auto_revoke and strong_evidence

            # Separate cooldowns so an earlier alert-only warning never blocks
            # escalation when strong evidence arrives right afterward.
            if should_lock or should_revoke:
                last_mit = self._last_mitigation_time.get(username, 0.0)
                if (now - last_mit) < self.alert_cooldown_sec:
                    return None
                self._last_mitigation_time[username] = now
                self._last_alert_time[username] = now
            else:
                last_alert = self._last_alert_time.get(username, 0.0)
                if (now - last_alert) < self.alert_cooldown_sec:
                    return None
                self._last_alert_time[username] = now

            reason = self._build_reason(features, risk_score)
            alert_record = {
                "timestamp": now,
                "username": username,
                "session_id": event.get("session_id"),
                "risk_score": risk_score,
                "features": dict(zip(SecurityAnomalyDetector.FEATURE_NAMES, features)),
                "reason": reason,
                "strong_evidence": strong_evidence,
            }

        # Execute mitigation BEFORE recording alert so readers see post-mitigation state
        self._security.sys_flag_suspicious_session(
            event.get("session_id"),
            reason,
            username=username,
            lock_user=should_lock,
            revoke_session=should_revoke,
            risk_score=risk_score,
        )
        with self._lock:
            self._alerts.append(alert_record)
        return alert_record

    @staticmethod
    def _extract_features(
        fail_win: deque[dict[str, Any]],
        total_ts_win: deque[float],
        now: float,
    ) -> list[float]:
        failed_logins = sum(1 for e in fail_win if e.get("event_type") in FAILURE_LOGIN_EVENTS)
        denied_actions = sum(1 for e in fail_win if e.get("event_type") == "PERMISSION_DENIED")
        failed_rate_10s = sum(
            1 for e in fail_win if (now - float(e.get("timestamp", 0.0))) <= 10.0
        )
        distinct_denied_resources = len(
            {e.get("resource") for e in fail_win if e.get("resource")}
        )
        failure_ratio = round(len(fail_win) / max(1, len(total_ts_win)), 4)
        return [
            float(failed_logins),
            float(denied_actions),
            float(failed_rate_10s),
            float(distinct_denied_resources),
            float(failure_ratio),
        ]

    @staticmethod
    def _build_reason(features: list[float], risk_score: float) -> str:
        failed_logins, denied_actions, failed_rate_10s, distinct_res, failure_ratio = features
        reasons = []
        if failed_logins >= 4:
            reasons.append(f"brute-force pattern ({int(failed_logins)} failed logins/60s)")
        if denied_actions >= 4:
            reasons.append(f"privilege-escalation probe ({int(denied_actions)} denied ops/60s)")
        if failed_rate_10s >= 4:
            reasons.append(f"rapid failure burst ({int(failed_rate_10s)} failures/10s)")
        if not reasons:
            reasons.append(
                f"anomalous behavior (failure_ratio={failure_ratio:.2f}, resources={int(distinct_res)})"
            )
        return f"{'; '.join(reasons)} [risk={risk_score:.2f}]"
