"""Check RoadScope assets and installed dependencies without downloading anything."""
import hashlib
import importlib.metadata as md
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REQUIRED = [
    "web_server.py",
    "web/index.html",
    "web/styles.css",
    "web/app.js",
    "model.py",
    "predict.py",
    "excel_io.py",
    "web_utils.py",
    "models/road_scope_mobilenetv2.keras",
    "models/road_scope_preprocessing.py",
    "models/tf_predict.py",
    "models/model_card.json",
    "models/active_model.json",
    "templates/RoadScope_survey_template.xlsx",
    "templates/RoadScope_survey_example.xlsx",
    "templates/report_base.xlsx",
    "clear_test_images/answers.json",
    "test_images/answers.json",
]


def check():
    failures = []
    versions = {}
    for name in ["tensorflow", "fastapi", "uvicorn", "numpy", "pillow"]:
        try:
            versions[name] = md.version(name)
        except md.PackageNotFoundError:
            failures.append("Missing dependency: " + name)
    for name in REQUIRED:
        if not (ROOT / name).is_file():
            failures.append("Missing file: " + name)
    infofile = ROOT / "models/active_model.json"
    modelfile = ROOT / "models/road_scope_mobilenetv2.keras"
    if infofile.exists() and modelfile.exists():
        try:
            info = json.loads(infofile.read_text(encoding="utf-8"))
            actual = hashlib.sha256(modelfile.read_bytes()).hexdigest()
            if actual != info["checkpoint_sha256"]:
                failures.append("Active checkpoint checksum mismatch")
        except (ValueError, KeyError, OSError) as exc:
            failures.append("Invalid model metadata: " + str(exc))
    return {
        "ready": not failures,
        "python": sys.version.split()[0],
        "dependencies": versions,
        "failures": failures,
    }


if __name__ == "__main__":
    result = check()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    sys.exit(0 if result["ready"] else 1)
