"""Shared TensorFlow/Keras MobileNetV2 crop classifier wrapper for RoadScope."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parent
MODELS_DIR = ROOT / "models"
DEFAULT_MODEL_PATH = MODELS_DIR / "road_scope_mobilenetv2.keras"

if str(MODELS_DIR) not in sys.path:
    sys.path.insert(0, str(MODELS_DIR))

CLASSES = ["D00", "D10", "D20", "D40"]
THAI_NAMES = ["รอยแตกตามยาว", "รอยแตกตามขวาง", "รอยแตกหนังจระเข้", "หลุมบ่อ"]
ENGLISH_NAMES = {
    "D00": "Longitudinal Crack",
    "D10": "Transverse Crack",
    "D20": "Alligator Crack",
    "D40": "Pothole",
}


def load_model(path: str | Path = DEFAULT_MODEL_PATH):
    """Load the TensorFlow/Keras (or TFLite) RoadScope model and metadata dict."""
    from tf_predict import load_model as _load_tf_model

    model_path = Path(path)
    tf_model = _load_tf_model(model_path)

    card_path = MODELS_DIR / "model_card.json"
    card = json.loads(card_path.read_text(encoding="utf-8")) if card_path.exists() else {}
    active_path = MODELS_DIR / "active_model.json"
    active = json.loads(active_path.read_text(encoding="utf-8")) if active_path.exists() else {}

    checkpoint = {
        "model_version": active.get("version") or card.get("model", "road_scope_mobilenetv2"),
        "framework": "tensorflow/keras",
        "model_path": str(model_path),
        "classes": CLASSES,
        "thai_names": THAI_NAMES,
        "english_names": ENGLISH_NAMES,
        "low_confidence_threshold": float(card.get("low_confidence_threshold", 0.5)),
    }
    return tf_model, checkpoint


def scores(y, p) -> dict:
    """Compute accuracy, macro-F1, confusion matrix, and per-class metrics."""
    cm = np.zeros((4, 4), dtype=np.int64)
    for a, b in zip(y, p):
        cm[int(a), int(b)] += 1
    support = cm.sum(axis=1)
    pred_sum = np.maximum(cm.sum(axis=0), 1)
    true_sum = np.maximum(support, 1)
    diag = np.diag(cm)
    precision = diag / pred_sum
    recall = diag / true_sum
    f1 = 2 * precision * recall / np.maximum(precision + recall, 1e-9)
    total = max(int(cm.sum()), 1)
    return {
        "accuracy": float(diag.sum() / total),
        "macro_f1": float(f1.mean()),
        "confusion_matrix": cm.tolist(),
        "per_class": {
            c: {
                "precision": float(precision[i]),
                "recall": float(recall[i]),
                "f1": float(f1[i]),
                "support": int(support[i]),
            }
            for i, c in enumerate(CLASSES)
        },
    }
