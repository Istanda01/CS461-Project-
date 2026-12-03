"""Single source of truth for image preprocessing (training, evaluation and the exported predict.py).

    decode_image        encoded JPEG/PNG bytes -> HxWx3 uint8 RGB   (TensorFlow decoder, same as training)
    resize_for_model    geometric step, rounded to whole pixel values in [0, 255]
                        (CNN: plain resize to 128; MobileNetV2: letterbox to 224)
    normalize_for_model value scaling (CNN: [0,1]; MobileNetV2: mobilenet_v2.preprocess_input -> [-1,1])
    prepare_image       decode (if needed) + resize + normalize, for inference -> 1xSxSx3 float32

Training applies augmentation between resize_for_model and normalize_for_model; that is the only
difference. export/road_scope_preprocessing.py is a verbatim copy of this file (checked by
export/test_preprocessing.py).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import tensorflow as tf

CLASSES = ["D00", "D10", "D20", "D40"]
CLASS_NAMES_EN = {"D00": "Longitudinal Crack", "D10": "Transverse Crack",
                  "D20": "Alligator Crack", "D40": "Pothole"}
CLASS_NAMES_TH = {"D00": "รอยแตกตามยาว", "D10": "รอยแตกตามขวาง",
                  "D20": "รอยแตกหนังจระเข้", "D40": "หลุมบ่อ"}
IMAGE_SIZES = {"cnn": 128, "mobilenetv2": 224}


def decode_image(data) -> tf.Tensor:
    """Encoded JPEG/PNG/BMP/GIF bytes (or a scalar string tensor) -> HxWx3 uint8 RGB.
    Uses TensorFlow's decoder, like training. Alpha is dropped; grayscale is expanded to 3 channels."""
    return tf.io.decode_image(data, channels=3, expand_animations=False)


def letterbox(image: tf.Tensor, size: int) -> tf.Tensor:
    """Resize keeping aspect ratio (bilinear, antialias) so the longer side = size, then pad with
    black (0) to size x size, centred (an odd leftover pixel goes to the bottom/right).
    Output float32 in [0, 255] (not yet rounded)."""
    image = tf.cast(image, tf.float32)
    return tf.image.resize_with_pad(image, size, size, method="bilinear", antialias=True)


def resize_for_model(image: tf.Tensor, model_type: str) -> tf.Tensor:
    """Geometric step, rounded to whole pixel values (training caches these as uint8).
    Returns float32 with integer values in [0, 255]."""
    size = IMAGE_SIZES[model_type]
    if model_type == "mobilenetv2":
        x = letterbox(image, size)
    else:
        x = tf.image.resize(tf.cast(image, tf.float32), (size, size), method="bilinear", antialias=True)
    return tf.round(x)


def normalize_for_model(image: tf.Tensor, model_type: str) -> tf.Tensor:
    image = tf.cast(image, tf.float32)
    if model_type == "mobilenetv2":
        return tf.keras.applications.mobilenet_v2.preprocess_input(image)  # x / 127.5 - 1
    return image / 255.0


def to_rgb_uint8(image) -> tf.Tensor:
    """Accepts a file path, encoded bytes, a PIL image, an HxWx3 RGB array or tensor -> HxWx3 uint8 tensor.
    Paths and bytes go through decode_image (identical to training); PIL/arrays are used as given."""
    if isinstance(image, (str, Path)):
        return decode_image(tf.io.read_file(str(image)))
    if isinstance(image, (bytes, bytearray)):
        return decode_image(bytes(image))
    if isinstance(image, tf.Tensor):
        return image if image.dtype == tf.uint8 else tf.cast(image, tf.uint8)
    if hasattr(image, "convert"):  # PIL.Image
        image = image.convert("RGB")
    arr = np.asarray(image)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError(f"expected an HxWx3 RGB image, got shape {arr.shape}")
    return tf.convert_to_tensor(arr.astype(np.uint8))


def prepare_image(image, model_type: str = "mobilenetv2") -> tf.Tensor:
    """Any supported input (see to_rgb_uint8) -> 1xSxSx3 float32 batch ready for model()."""
    x = normalize_for_model(resize_for_model(to_rgb_uint8(image), model_type), model_type)
    return tf.expand_dims(x, 0)
