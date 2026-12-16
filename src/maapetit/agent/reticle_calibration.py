"""Small local example memory for conservative reticle crop adaptation."""
from __future__ import annotations

from collections import Counter
import os
from pathlib import Path
import threading
import time
from typing import Any

import cv2
import numpy as np

from maapetit.agent.file_io import read_json, write_json
from maapetit.agent.img_types import Frame
from maapetit.agent.runtime_paths import data_directory
from maapetit.paths import app_root

_VERSION = 1
_MAX_EXAMPLES = 200
_MIN_SIMILARITY = 0.998
_MIN_NEIGHBORS = 2
_MIN_LABEL_SHARE = 1.0
_CLASSES = ("none", "miss", "solid", "red")
_DEFAULT_PATH = data_directory(app_root()) / "config" / "reticle_feedback.json"
_MIN_WRITE_INTERVAL = 10.0


def lighting_bucket(mean_luma: float) -> str:
    if mean_luma < 75:
        return "dark"
    if mean_luma > 180:
        return "bright"
    return "normal"


def crop_feature(bgr: Frame, cx: int, cy: int, vertical_scale: float = 1.0) -> tuple[float, ...] | None:
    """Compact luminance, color-histogram and coarse spatial descriptor for a reticle crop."""
    h, w = bgr.shape[:2]
    if h < 32 or w < 32:
        return None
    crop_h = max(32, int(round(144 * max(0.5, min(1.5, float(vertical_scale))))))
    x0, y0 = int(cx) - 96, int(cy) - crop_h // 2
    x1, y1 = x0 + 192, y0 + crop_h
    sub = bgr[max(0, y0):min(h, y1), max(0, x0):min(w, x1)]
    if sub.size == 0:
        return None
    pad = (max(0, -x0), max(0, -y0), max(0, x1 - w), max(0, y1 - h))
    if any(pad):
        sub = cv2.copyMakeBorder(sub, pad[1], pad[3], pad[0], pad[2], cv2.BORDER_REPLICATE)
    small = cv2.resize(sub, (16, 16), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32).reshape(-1) / 255.0
    hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [8, 4], [0, 180, 0, 256]).reshape(-1).astype(np.float32)
    hist /= max(float(hist.sum()), 1.0)
    feature = np.concatenate((gray, hist))
    norm = float(np.linalg.norm(feature))
    if norm <= 0 or not np.all(np.isfinite(feature)):
        return None
    return tuple(float(v) for v in feature / norm)


class ReticleFeedbackStore:
    """Thread-safe bounded store of labeled crop descriptors."""

    def __init__(self, path: Path = _DEFAULT_PATH, *, enabled: bool | None = None) -> None:
        self.path = Path(path)
        self.enabled = (
            os.environ.get("PI_MAAPETIT_LOCAL_RETICLE_ADAPT", "0").strip() == "1"
            if enabled is None else enabled
        )
        self._lock = threading.RLock()
        self._last_write = 0.0
        self._examples: list[dict[str, Any]] | None = None

    def ready_for_sample(self) -> bool:
        if not self.enabled:
            return False
        with self._lock:
            return time.monotonic() - self._last_write >= _MIN_WRITE_INTERVAL

    def add(self, feature: tuple[float, ...], label: str, bucket: str) -> bool:
        if not self.enabled or label not in _CLASSES or len(feature) != 288:
            return False
        values = np.asarray(feature, dtype=np.float32)
        norm = float(np.linalg.norm(values))
        if not np.all(np.isfinite(values)) or abs(norm - 1.0) >= 0.02:
            return False
        values /= norm
        with self._lock:
            now = time.monotonic()
            if now - self._last_write < _MIN_WRITE_INTERVAL:
                return False
            payload = self._read()
            for item in payload["examples"]:
                if item["bucket"] != bucket:
                    continue
                if float(np.dot(values, np.asarray(item["feature"], dtype=np.float32))) >= 0.99999:
                    return False
            payload["examples"].append({"feature": values.tolist(), "label": label, "bucket": bucket})
            del payload["examples"][:-_MAX_EXAMPLES]
            try:
                write_json(self.path, payload)
            except OSError:
                return False
            self._examples = payload["examples"]
            self._last_write = now
        return True

    def correct(self, feature: tuple[float, ...], bucket: str, probs: tuple[float, ...]) -> tuple[float, ...]:
        if not self.enabled or max(probs) >= 0.85:
            return probs
        query = np.asarray(feature, dtype=np.float32)
        if query.shape != (288,) or not np.all(np.isfinite(query)):
            return probs
        with self._lock:
            examples = self._get_examples()
        neighbors: list[tuple[float, str]] = []
        for item in examples:
            if item["bucket"] != bucket:
                continue
            candidate = np.asarray(item["feature"], dtype=np.float32)
            similarity = float(np.dot(query, candidate))
            if similarity >= _MIN_SIMILARITY:
                neighbors.append((similarity, item["label"]))
        neighbors.sort(reverse=True)
        selected = neighbors[:_MIN_NEIGHBORS]
        if len(selected) < _MIN_NEIGHBORS:
            return probs
        counts = Counter(label for _, label in selected)
        label, count = counts.most_common(1)[0]
        if count / len(selected) < _MIN_LABEL_SHARE:
            return probs
        # Blend the neighbor label with the model distribution instead of replacing it.
        weight = 0.8
        corrected = [(1.0 - weight) * float(p) for p in probs]
        corrected[_CLASSES.index(label)] += weight
        total = sum(corrected)
        return tuple(value / total for value in corrected)

    def clear(self) -> None:
        with self._lock:
            write_json(self.path, {"version": _VERSION, "examples": []})
            self._examples = []
            self._last_write = 0.0

    def count(self) -> int:
        with self._lock:
            return len(self._get_examples())

    def _get_examples(self) -> list[dict[str, Any]]:
        if self._examples is None:
            self._examples = self._read()["examples"]
        return self._examples

    def _read(self) -> dict[str, Any]:
        payload = read_json(self.path, {})
        if not isinstance(payload, dict) or payload.get("version") != _VERSION:
            return {"version": _VERSION, "examples": []}
        examples = payload.get("examples")
        if not isinstance(examples, list):
            return {"version": _VERSION, "examples": []}
        valid = [item for item in examples if self._valid(item)]
        return {"version": _VERSION, "examples": valid[-_MAX_EXAMPLES:]}

    @staticmethod
    def _valid(item: object) -> bool:
        if not isinstance(item, dict) or item.get("label") not in _CLASSES or not isinstance(item.get("bucket"), str):
            return False
        feature = item.get("feature")
        if not isinstance(feature, list) or len(feature) != 288:
            return False
        try:
            values = np.asarray(feature, dtype=np.float32)
        except (TypeError, ValueError):
            return False
        return bool(np.all(np.isfinite(values)) and abs(float(np.linalg.norm(values)) - 1.0) < 0.02)


DEFAULT_STORE = ReticleFeedbackStore()
