"""ROAD SCOPE - standalone inference for the web backend (needs only this folder + TensorFlow).

Library use (load once at startup, then call per request):

    from predict import load_model          # or: from road_scope.predict import load_model
    model = load_model()                    # road_scope_mobilenetv2.keras next to this file
    result = model.predict(image_bytes)     # path / bytes / PIL image / HxWx3 RGB uint8 array
    # {"label": "D40", "name": "Pothole", "name_th": "หลุมบ่อ", "confidence": 0.92,
    #  "probs": {"D00": ..., "D10": ..., "D20": ..., "D40": ...}, "low_confidence": false}

    from predict import predict             # module-level shortcut, lazily loads the default model
    predict("crop.jpg")

CLI:

    python export/predict.py path/to/image.jpg [more.jpg ...] [--model road_scope_mobilenetv2.tflite]

Pass the uploaded file's raw bytes (or a path) to get exactly the evaluation preprocessing
(TensorFlow JPEG/PNG decoder). PIL images and arrays are accepted too but are decoded by
whatever produced them, which can shift probabilities slightly.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import numpy as np  # noqa: E402
import tensorflow as tf  # noqa: E402

from road_scope_preprocessing import CLASSES, CLASS_NAMES_EN, CLASS_NAMES_TH, IMAGE_SIZES, prepare_image  # noqa: E402

DEFAULT_MODEL = _HERE / "road_scope_mobilenetv2.keras"
_CARD_PATH = _HERE / "model_card.json"
_CARD = json.loads(_CARD_PATH.read_text(encoding="utf-8")) if _CARD_PATH.exists() else {}
LOW_CONFIDENCE = float(_CARD.get("low_confidence_threshold", 0.5))
_SIZE = IMAGE_SIZES["mobilenetv2"]


class RoadScopeModel:
    """Wraps the .keras model (or the .tflite file, chosen by extension). Thread-safe for inference."""

    def __init__(self, path: str | Path = DEFAULT_MODEL):
        self.path = Path(path)
        if self.path.suffix == ".tflite":
            try:  # LiteRT is TensorFlow's replacement for the deprecated tf.lite.Interpreter
                from ai_edge_litert.interpreter import Interpreter
            except ImportError:
                Interpreter = tf.lite.Interpreter
            self._interp = Interpreter(model_path=str(self.path))
            self._interp.allocate_tensors()
            self._in = self._interp.get_input_details()[0]["index"]
            self._out = self._interp.get_output_details()[0]["index"]
            self._forward = self._forward_tflite
        else:
            self._model = tf.keras.models.load_model(self.path, compile=False)
            self._fn = tf.function(lambda x: self._model(x, training=False),
                                   input_signature=[tf.TensorSpec([None, _SIZE, _SIZE, 3], tf.float32)])
            self._forward = lambda x: self._fn(x).numpy()

    def _forward_tflite(self, x: tf.Tensor) -> np.ndarray:
        self._interp.set_tensor(self._in, x.numpy())
        self._interp.invoke()
        return self._interp.get_tensor(self._out)

    def predict_proba(self, image) -> np.ndarray:
        """Softmax probabilities in CLASSES order, shape (4,)."""
        return self._forward(prepare_image(image, "mobilenetv2"))[0].astype(np.float64)

    def predict(self, image) -> dict:
        p = self.predict_proba(image)
        k = int(p.argmax())
        code = CLASSES[k]
        return {"label": code, "name": CLASS_NAMES_EN[code], "name_th": CLASS_NAMES_TH[code],
                "confidence": float(p[k]), "probs": {c: float(v) for c, v in zip(CLASSES, p)},
                "low_confidence": bool(p[k] < LOW_CONFIDENCE)}


_default: RoadScopeModel | None = None


def load_model(path: str | Path = DEFAULT_MODEL) -> RoadScopeModel:
    """Load a model once (keep the returned object for the life of the server process)."""
    global _default
    m = RoadScopeModel(path)
    if Path(path).resolve() == DEFAULT_MODEL:
        _default = m  # reuse for the module-level predict()
    return m


def predict(image, model: RoadScopeModel | None = None) -> dict:
    """Predict one image with `model`, or with the default model (loaded on first use)."""
    global _default
    if model is None:
        if _default is None:
            _default = RoadScopeModel(DEFAULT_MODEL)
        model = _default
    return model.predict(image)


def main() -> None:
    ap = argparse.ArgumentParser(description="ROAD SCOPE road-damage classifier (prints JSON).")
    ap.add_argument("images", nargs="+", help="image file(s): a cropped damage area, JPG/PNG")
    ap.add_argument("--model", default=str(DEFAULT_MODEL), help=".keras (default) or .tflite file")
    a = ap.parse_args()
    model = load_model(a.model)
    model.predict(a.images[0])  # warm-up: the first call builds the graph, so it is not timed
    out = []
    for img in a.images:
        t0 = time.perf_counter()
        r = model.predict(img)
        r = {"image": img, **r, "inference_ms": round((time.perf_counter() - t0) * 1000, 2)}
        r["confidence"] = round(r["confidence"], 6)
        r["probs"] = {k: round(v, 6) for k, v in r["probs"].items()}
        out.append(r)
    print(json.dumps(out[0] if len(out) == 1 else out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
