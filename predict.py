"""Predict one cropped damage image using the exported TensorFlow/Keras MobileNetV2 model."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from model import DEFAULT_MODEL_PATH, load_model

ROOT = Path(__file__).resolve().parent


def predict_image(image, model=None, checkpoint=None) -> dict:
    if model is None:
        model, checkpoint = load_model(DEFAULT_MODEL_PATH)
    raw = model.predict(image)
    meta = checkpoint or {}
    return {
        "model_version": meta.get("model_version", "road_scope_mobilenetv2"),
        "class_code": raw["label"],
        "class_name_en": raw["name"],
        "class_name_th": raw["name_th"],
        "confidence": float(raw["confidence"]),
        "probabilities": {k: float(v) for k, v in raw["probs"].items()},
        "low_confidence": bool(raw["low_confidence"]),
        "note": (
            "MobileNetV2 (TensorFlow/Keras, letterbox 224x224); score is not severity. "
            "Cropped damage only; normal/unknown images are not supported."
        ),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--output")
    args = ap.parse_args()
    result = predict_image(Path(args.image))
    text = json.dumps(result, indent=2, ensure_ascii=False)
    print(text)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
