# ROAD SCOPE: model handoff for the web team

Classifies **one cropped road-damage image** into 4 classes and returns the class, a confidence score and all 4
probabilities. Backend: **Python (Flask/FastAPI)**. Input: cropped damage areas.

Your app sends **cropped damage areas**, which is what the model was trained and evaluated on, so the test numbers below are the right expectation.

## Files

| File | Purpose |
|---|---|
| `road_scope_mobilenetv2.keras` | The model (MobileNetV2, 2,263,108 parameters). Load once at startup. |
| `road_scope_mobilenetv2.tflite` | Same model as TFLite (optional, smaller and faster to load). |
| `predict.py` | `load_model()` and `predict()`; also a CLI. **Use this instead of reimplementing preprocessing.** |
| `road_scope_preprocessing.py` | The exact preprocessing used in training (verbatim copy). |
| `model_card.json` | Classes, input/output format, preprocessing steps, threshold, metrics, versions. |
| `sample_images/` + `expected_outputs.json` | 12 test crops and the predictions your integration must reproduce. |
| `verify_export.py` | Re-predicts the samples and compares with `expected_outputs.json`. |
| `test_preprocessing.py` | Proves the copied preprocessing is identical to the training code (needs the training repo). |
| `requirements.txt` | Runtime dependencies. |

## Quick start

```bash
pip install -r requirements.txt            # tensorflow==2.21.0
python predict.py sample_images/D40_1_India_000017_4.jpg
python verify_export.py                    # must print PASS
```

The `predict.py` command prints (plus `image` and `inference_ms`):

```json
{"label": "D40", "name": "Pothole", "name_th": "หลุมบ่อ", "confidence": 0.9421, "probs": {"D00": 0.0055, "D10": 0.0002, "D20": 0.0521, "D40": 0.9421}, "low_confidence": false}
```

## Using it in the backend

Copy this folder into the backend (e.g. as `road_scope/`), load the model **once** at startup, and pass the
uploaded file's **raw bytes** to `predict()`. Bytes and file paths go through the same TensorFlow decoder as
training, so you get the evaluated behaviour exactly.

**Flask**

```python
from flask import Flask, jsonify, request
from road_scope.predict import load_model

model = load_model()                       # once, at import time

app = Flask(__name__)

@app.post("/predict")
def predict_route():
    file = request.files["image"]          # multipart/form-data field "image"
    return jsonify(model.predict(file.read()))
```

**FastAPI**

```python
from fastapi import FastAPI, UploadFile
from road_scope.predict import load_model

model = load_model()
app = FastAPI()

@app.post("/predict")
def predict_route(image: UploadFile):      # plain def: FastAPI runs CPU-bound work in a thread pool
    return model.predict(image.file.read())
```

`model.predict()` also accepts a path, a PIL image or an HxWx3 RGB uint8 NumPy array. PIL/NumPy inputs skip the
TensorFlow decoder, so probabilities can move (up to ~0.09 on borderline test crops in our check). Prefer
bytes. The call is thread-safe for inference.

## Input and output

- **Input:** one JPG/PNG of a **cropped damage area**, any size and aspect ratio, RGB (alpha is dropped,
  grayscale is expanded). Crops of about 50 px or more per side work best; tiny crops are a known error source.
- **EXIF orientation is not applied** (training crops had none). If phone photos arrive rotated, upright them
  first (e.g. `PIL.ImageOps.exif_transpose`) and pass the array.
- **Output:** softmax over `["D00", "D10", "D20", "D40"]` in exactly this order:

| Code | English | ไทย | Test precision | Test recall | Test F1 |
|---|---|---|---|---|---|
| D00 | Longitudinal Crack | รอยแตกตามยาว | 0.877 | 0.837 | 0.857 |
| D10 | Transverse Crack | รอยแตกตามขวาง | 0.898 | 0.953 | 0.925 |
| D20 | Alligator Crack | รอยแตกหนังจระเข้ | 0.879 | 0.880 | 0.879 |
| D40 | Pothole | หลุมบ่อ | 0.894 | 0.897 | 0.895 |

- **Low confidence:** `low_confidence` is true when the top probability is below **0.5**.
  Show "low confidence, please check manually". This is the project default, not tuned on the test set.

## Preprocessing (already inside `predict.py`; for reference only)

1. Decode to RGB uint8 with TensorFlow (`tf.io.decode_image(..., channels=3, expand_animations=False)`).
2. **Letterbox to 224×224**: scale the longer side to 224 keeping the aspect ratio (bilinear, antialias), pad
   with black, centred. No stretching. (`tf.image.resize_with_pad`)
3. Round to whole pixel values 0–255 (training used uint8 images).
4. `mobilenet_v2.preprocess_input`: `x / 127.5 - 1`, so values are in [-1, 1]. float32, shape `[1, 224, 224, 3]`.

Skipping step 3 or decoding with a different library changed probabilities by up to ~0.2 on some test crops, so
reimplementing this in another language needs care.

## Accuracy you can expect (test set, 3,753 crops never used for training or selection)

**Accuracy 88.54% · Macro F1 0.8891** (validation Macro F1 0.8925).

## Known weak spots (from the test confusion matrix)

- **D00 predicted as D20**: 10.0% of true D00 (99 of 989 test crops).
- **D20 predicted as D00**: 5.8% of true D20 (73 of 1257 test crops).
- **D40 predicted as D20**: 4.9% of true D40 (41 of 844 test crops).
- Lowest recall: **D00 Longitudinal Crack** (0.837).
- Longitudinal (D00) vs transverse (D10) cracks are rarely confused: 25 + 11 crops.
- Typical failures are very small or blurry crops, and boxes whose label itself looks wrong in the dataset.


## Speed

- `predict.py` on this machine's CPU (AMD64 Family 25 Model 116 Stepping 1, AuthenticAMD): **13.72 ms/image** with the .keras model, **9.85 ms/image** with TFLite
  (preprocessing + model, batch 1, mean over 110 test crops after warm-up).
- From the evaluation run: 25.64 ms (GPU: NVIDIA GeForce RTX 4050 Laptop GPU); 14.24 ms (CPU: AMD64 Family 25 Model 116 Stepping 1, AuthenticAMD). At batch size 1 a CPU is enough; a GPU does not help.
- Model loading takes a few seconds, so load once per process, not per request.

`road_scope_mobilenetv2.tflite` (8.49 MB, float32, no quantization) is an optional lighter runtime. On 50 test crops it gave the same class 50/50 times as the .keras model, with probabilities within 1.6e-05. Use it with `load_model('road_scope_mobilenetv2.tflite')`.

## Verifying your integration

1. `python verify_export.py` must print **PASS**: all 12 labels equal and probabilities within
   0.0001 on CPU.
2. Through your own endpoint, send each file in `sample_images/` and compare with `expected_outputs.json`:

| File | True | Expected prediction | Confidence |
|---|---|---|---|
| `D00_1_India_000052_25.jpg` | D00 | D00 | 0.6691 |
| `D00_2_Czech_000183_6894.jpg` | D00 | D10 | 0.5687 |
| `D00_3_Japan_000034_8625.jpg` | D00 | D00 | 0.9922 |
| `D10_1_India_003401_2372.jpg` | D10 | D10 | 0.7146 |
| `D10_2_Czech_000990_7297.jpg` | D10 | D10 | 0.9985 |
| `D10_3_Japan_000053_8649.jpg` | D10 | D10 | 0.9911 |
| `D20_1_India_000052_24.jpg` | D20 | D20 | 0.9954 |
| `D20_2_Czech_000270_6943.jpg` | D20 | D20 | 0.9991 |
| `D20_3_Japan_000004_8584.jpg` | D20 | D20 | 1.0000 |
| `D40_1_India_000017_4.jpg` | D40 | D40 | 0.9421 |
| `D40_2_Czech_000270_6945.jpg` | D40 | D40 | 0.9195 |
| `D40_3_Japan_000081_8697.jpg` | D40 | D00 | 0.5222 |

2 of the samples are misclassified by the model (`D00_2_Czech_000183_6894.jpg`: true D00, predicted D10, `D40_3_Japan_000081_8697.jpg`: true D40, predicted D00). The samples were picked without looking at the predictions, so this is normal; your integration must reproduce these predictions too.

On an NVIDIA GPU (measured on an RTX 4050) labels matched 12/12 but probabilities differed by up to 9e-3,
because TensorFlow uses TF32 matrix math by default. Either call
`tf.config.experimental.enable_tensor_float_32_execution(False)` before loading (difference drops to ~7e-6)
or check with `python verify_export.py --tol 1e-2`. The TFLite file matched within ~3e-6 on CPU.

## Versions and provenance

TensorFlow 2.21.0, Keras 3.15.1. Trained 2026-11-23.
Fine-tuning LR 5e-05, selected by validation Macro F1. Data: RDD2022 (Sekimoto Laboratory,
github.com/sekilab/RoadDamageDetector), India + Czech + Japan; the sample images are crops from it (check the dataset licence before redistributing).
