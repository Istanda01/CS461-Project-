"""FastAPI backend for RoadScope web application."""
from __future__ import annotations

import collections
from contextlib import asynccontextmanager
import io
import json
from pathlib import Path
import re
import threading
import time
import uuid

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image

from excel_io import (
    WorkbookError,
    export_inspection_report,
    export_report,
    parse_inspection_report,
    parse_workbook,
    record_errors,
    reviewed_timestamp,
    status,
)
from model import CLASSES, ENGLISH_NAMES, THAI_NAMES, load_model
from predict import predict_image
from web_utils import decode_image, prepare_inference_input

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
MODELS_DIR = ROOT / "models"
MASTER_DIR = ROOT / "exports"
MASTER_XLSX = MASTER_DIR / "RoadScope_master.xlsx"
_MASTER_LOCK = threading.Lock()

MAX_UPLOAD_IMAGES = 50
MAX_SURVEY_SESSIONS = 20
SEVERITY_PRIORITY = {"D40": 0, "D20": 1, "D10": 2, "D00": 3}
REPAIR_STATUSES = ("รอซ่อม", "กำลังซ่อม", "ซ่อมแล้ว")

CLASS_META = [
    {
        "code": "D00",
        "name_th": "รอยแตกตามยาว",
        "name_en": "Longitudinal Crack",
        "color": "#2563EB",
        "desc": "รอยแตกที่ทอดตัวขนานไปตามแนวทิศทางเดินรถ มักเกิดจากการเสื่อมสภาพของผิวทางหรือรอยต่อการปูยาง",
    },
    {
        "code": "D10",
        "name_th": "รอยแตกตามขวาง",
        "name_en": "Transverse Crack",
        "color": "#D97706",
        "desc": "รอยแตกที่พาดขวางตั้งฉากกับแนวถนน มักเกิดจากการหดตัวของวัสดุเมื่ออุณหภูมิเปลี่ยนแปลง",
    },
    {
        "code": "D20",
        "name_th": "รอยแตกหนังจระเข้",
        "name_en": "Alligator Crack",
        "color": "#7C3AED",
        "desc": "รอยแตกที่สานต่อกันเป็นตาข่ายคล้ายเกล็ดหนังจระเข้ บ่งชี้การรับน้ำหนักเกินหรือชั้นฐานเสื่อม",
    },
    {
        "code": "D40",
        "name_th": "หลุมบ่อ",
        "name_en": "Pothole",
        "color": "#DC2626",
        "desc": "ผิวทางหลุดร่อนเป็นแอ่งหรือหลุมลึก เสี่ยงต่อการเกิดอุบัติเหตุและความเสียหายของช่วงล่างรถ",
    },
]

_MODEL_CACHE: dict[str, object] = {"model": None, "checkpoint": None}
_SURVEY_SESSIONS: collections.OrderedDict[str, dict] = collections.OrderedDict()


def get_loaded_model():
    if _MODEL_CACHE["model"] is None:
        net, ck = load_model()
        _MODEL_CACHE["model"] = net
        _MODEL_CACHE["checkpoint"] = ck
    return _MODEL_CACHE["model"], _MODEL_CACHE["checkpoint"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Preload TensorFlow/Keras model once at server startup so first request is fast.
    get_loaded_model()
    yield


app = FastAPI(title="RoadScope Web API", lifespan=lifespan)


@app.middleware("http")
async def _no_cache_static(request, call_next):
    response = await call_next(request)
    if request.url.path in {"/", "/view"} or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


def _image_mime(raw: bytes) -> str:
    try:
        with Image.open(io.BytesIO(raw)) as im:
            return "image/jpeg" if im.format == "JPEG" else "image/png"
    except Exception:
        return "application/octet-stream"


def _serialize_record(sid: str, record: dict, all_records: list[dict]) -> dict:
    errs = record_errors(record, all_records)
    return {
        "key": record["key"],
        "excel_row": record["excel_row"],
        "record_id": record["record_id"],
        "road": record["road"],
        "landmark": record["landmark"],
        "lat": record["lat"],
        "lon": record["lon"],
        "note": record["note"],
        "has_image": bool(record.get("image_bytes")),
        "image_url": f"/api/survey/{sid}/image/{record['key']}" if record.get("image_bytes") else None,
        "errors": errs,
        "analysis_error": record.get("analysis_error"),
        "status": status(record, all_records),
        "prediction": record.get("prediction"),
        "confirmed_code": record.get("confirmed_code"),
        "review_note": record.get("review_note", ""),
        "reviewed_at": record.get("reviewed_at", ""),
    }


def _survey_payload(sid: str, session: dict) -> dict:
    records = session["records"]
    serialized = [_serialize_record(sid, r, records) for r in records]
    ready = [r for r in serialized if not r["errors"]]
    confirmed = [r for r in ready if r["confirmed_code"]]
    predicted = [r for r in ready if r["prediction"]]
    pending = [r for r in ready if not r["prediction"]]
    low_conf = [r for r in predicted if r["prediction"].get("low_confidence")]

    class_counts = {c: 0 for c in CLASSES}
    for r in predicted:
        code = (r.get("confirmed_code") or r["prediction"].get("class_code"))
        if code in class_counts:
            class_counts[code] += 1

    return {
        "session_id": sid,
        "filename": session["filename"],
        "summary": {
            "total": len(records),
            "ready": len(ready),
            "needs_fix": len(records) - len(ready),
            "predicted": len(predicted),
            "pending": len(pending),
            "confirmed": len(confirmed),
            "low_confidence": len(low_conf),
            "class_counts": class_counts,
        },
        "records": serialized,
    }


def _get_session(sid: str) -> dict:
    session = _SURVEY_SESSIONS.get(sid)
    if session is None:
        raise HTTPException(status_code=404, detail="ไม่พบเซสชันงานสำรวจ กรุณานำเข้าไฟล์ Excel ใหม่อีกครั้ง")
    _SURVEY_SESSIONS.move_to_end(sid)
    return session


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/view")
def view_report_page():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/health")
def health():
    _, ck = get_loaded_model()
    return {
        "status": "ok",
        "model_version": ck["model_version"],
        "classes": CLASSES,
    }


@app.get("/api/model-info")
def model_info():
    card_path = MODELS_DIR / "model_card.json"
    active_path = MODELS_DIR / "active_model.json"
    card = json.loads(card_path.read_text(encoding="utf-8")) if card_path.exists() else {}
    active = json.loads(active_path.read_text(encoding="utf-8")) if active_path.exists() else {}
    return {
        "active": active,
        "model_card": card,
        "classes": CLASS_META,
        "names_th": dict(zip(CLASSES, THAI_NAMES)),
        "names_en": ENGLISH_NAMES,
    }


@app.get("/api/samples")
def list_samples():
    sets = []
    for key, label, desc in [
        (
            "clear_test_images",
            "ชุดภาพความละเอียดสูง (18 ภาพ)",
            "ภาพตัดจุดเสียหายความละเอียดชัดเจนจากชุดทดสอบ แบ่งครบ 4 ประเภท",
        ),
        (
            "test_images",
            "ชุดภาพทดสอบมาตรฐาน (12 ภาพ)",
            "ภาพตัดบริเวณความเสียหายขนาดทั่วไปจากชุดทดสอบ",
        ),
    ]:
        ans_path = ROOT / key / "answers.json"
        if not ans_path.is_file():
            continue
        answers = json.loads(ans_path.read_text(encoding="utf-8"))
        items = [
            {
                "collection": key,
                "file": a["file"],
                "true_class": a["true_class"],
                "thai_name": a.get("thai_name", ""),
                "source_image": a.get("source_image", ""),
                "url": f"/api/samples/{key}/{a['file']}",
            }
            for a in answers
        ]
        sets.append({"key": key, "label": label, "description": desc, "items": items})
    return {"sets": sets}


@app.get("/api/samples/{collection}/{filename}")
def get_sample_image(collection: str, filename: str):
    if collection not in {"clear_test_images", "test_images"}:
        raise HTTPException(status_code=404, detail="Unknown sample collection")
    base = (ROOT / collection).resolve()
    target = (base / filename).resolve()
    if target.parent != base or not target.is_file():
        raise HTTPException(status_code=404, detail="Sample image not found")
    return FileResponse(target)


@app.post("/api/predict")
def predict_upload(images: list[UploadFile] = File(...)):
    if not images:
        raise HTTPException(status_code=400, detail="กรุณาเลือกภาพอย่างน้อย 1 ภาพ")
    if len(images) > MAX_UPLOAD_IMAGES:
        raise HTTPException(status_code=400, detail=f"รองรับสูงสุด {MAX_UPLOAD_IMAGES} ภาพต่อครั้ง")

    net, ck = get_loaded_model()
    results = []
    errors = []

    for up in images:
        name = up.filename or "image.jpg"
        raw = up.file.read()
        try:
            inp = prepare_inference_input(raw)
            t0 = time.perf_counter()
            pred = predict_image(inp, net, ck)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
            results.append({"name": name, "inference_ms": elapsed_ms, **pred})
        except ValueError as exc:
            errors.append({"name": name, "message": str(exc)})

    return {"results": results, "errors": errors}


@app.post("/api/predict-sample")
def predict_sample(collection: str = Form(...), filename: str = Form(...)):
    if collection not in {"clear_test_images", "test_images"}:
        raise HTTPException(status_code=404, detail="Unknown sample collection")
    base = (ROOT / collection).resolve()
    target = (base / filename).resolve()
    if target.parent != base or not target.is_file():
        raise HTTPException(status_code=404, detail="Sample image not found")

    raw = target.read_bytes()
    net, ck = get_loaded_model()
    inp = prepare_inference_input(raw)
    t0 = time.perf_counter()
    pred = predict_image(inp, net, ck)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

    ans_path = base / "answers.json"
    actual = None
    if ans_path.is_file():
        answers = json.loads(ans_path.read_text(encoding="utf-8"))
        actual = next((a["true_class"] for a in answers if a["file"] == filename), None)

    return {"result": {"name": filename, "actual": actual, "inference_ms": elapsed_ms, **pred}}


def _parse_batch_upload(items_json: str, images: list[UploadFile]) -> list[dict]:
    try:
        meta_list = json.loads(items_json)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="ข้อมูลรายการไม่ถูกต้อง") from exc

    if not isinstance(meta_list, list) or not meta_list:
        raise HTTPException(status_code=400, detail="ยังไม่มีรายการสำหรับบันทึก")
    if len(meta_list) != len(images):
        raise HTTPException(status_code=400, detail="จำนวนข้อมูลและไฟล์ภาพไม่ตรงกัน")

    names_map = dict(zip(CLASSES, THAI_NAMES))
    combined = []
    for item, up in zip(meta_list, images):
        raw = up.file.read()
        code = str(item.get("class_code", ""))
        conf = float(item.get("confidence", 0.0))
        combined.append(
            {
                "name": str(item.get("name") or up.filename or "image.jpg"),
                "class_code": code,
                "class_name_th": str(item.get("class_name_th") or names_map.get(code, "")),
                "confidence": conf,
                "low_confidence": bool(item.get("low_confidence", conf < 0.5)),
                "repair_status": str(item.get("repair_status") or "รอซ่อม"),
                "saved_at": str(item.get("saved_at") or ""),
                "image_bytes": raw,
            }
        )
    combined.sort(key=lambda r: (SEVERITY_PRIORITY.get(r["class_code"], 99), -r["confidence"]))
    return combined


def _sort_master_items(items: list[dict]) -> list[dict]:
    """Keep active items in order on top and move 'ซ่อมแล้ว' items to the bottom."""
    return sorted(items, key=lambda r: 1 if r.get("repair_status") == "ซ่อมแล้ว" else 0)


def _read_master_items() -> list[dict]:
    if not MASTER_XLSX.is_file():
        return []
    return _sort_master_items(parse_inspection_report(MASTER_XLSX.read_bytes()))


def _write_master_items(items: list[dict]) -> None:
    MASTER_DIR.mkdir(parents=True, exist_ok=True)
    if not items:
        if MASTER_XLSX.exists():
            MASTER_XLSX.unlink()
        return
    ordered = _sort_master_items(items)
    payload = export_inspection_report(ordered)
    tmp = MASTER_DIR / (MASTER_XLSX.name + ".tmp")
    tmp.write_bytes(payload)
    tmp.replace(MASTER_XLSX)


def _next_record_number(existing: list[dict]) -> int:
    max_num = 0
    for item in existing:
        m = re.search(r"(\d+)$", str(item.get("record_id", "")))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return max(max_num, len(existing)) + 1


def _master_payload(items: list[dict]) -> dict:
    class_counts = {c: 0 for c in CLASSES}
    low_conf = 0
    repaired = 0
    serialized = []
    for idx, item in enumerate(items):
        code = item.get("class_code", "")
        if code in class_counts:
            class_counts[code] += 1
        if item.get("low_confidence"):
            low_conf += 1
        r_status = item.get("repair_status") or "รอซ่อม"
        if r_status == "ซ่อมแล้ว":
            repaired += 1
        serialized.append(
            {
                "index": idx,
                "record_id": item.get("record_id", ""),
                "class_code": code,
                "class_name_th": item.get("class_name_th", ""),
                "confidence": float(item.get("confidence", 0.0)),
                "low_confidence": bool(item.get("low_confidence")),
                "repair_status": r_status,
                "saved_at": item.get("saved_at", ""),
                "image_url": f"/api/master/image/{idx}" if item.get("image_bytes") else None,
            }
        )
    updated_at = ""
    if MASTER_XLSX.is_file():
        updated_at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(MASTER_XLSX.stat().st_mtime))
    return {
        "exists": MASTER_XLSX.is_file(),
        "filename": MASTER_XLSX.name,
        "updated_at": updated_at,
        "summary": {
            "total": len(items),
            "pending_repair": len(items) - repaired,
            "repaired": repaired,
            "low_confidence": low_conf,
            "class_counts": class_counts,
        },
        "records": serialized,
    }


@app.post("/api/export-batch-xlsx")
def export_batch_xlsx(
    items_json: str = Form(...),
    images: list[UploadFile] = File(...),
):
    combined = _parse_batch_upload(items_json, images)
    now = reviewed_timestamp()
    for idx, entry in enumerate(combined, 1):
        entry["record_id"] = f"RD-{idx:03d}"
        if not entry["saved_at"]:
            entry["saved_at"] = now

    try:
        payload = export_inspection_report(combined)
    except (WorkbookError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="RoadScope_inspection_report.xlsx"'},
    )


@app.get("/api/master")
def get_master_report():
    with _MASTER_LOCK:
        items = _read_master_items()
        return _master_payload(items)


@app.get("/api/master/image/{index}")
def get_master_image(index: int):
    with _MASTER_LOCK:
        items = _read_master_items()
        if index < 0 or index >= len(items) or not items[index].get("image_bytes"):
            raise HTTPException(status_code=404, detail="Image not found")
        raw = items[index]["image_bytes"]
        return Response(content=raw, media_type=_image_mime(raw))


@app.post("/api/master/append")
def append_master_report(
    items_json: str = Form(...),
    images: list[UploadFile] = File(...),
):
    new_items = _parse_batch_upload(items_json, images)
    now = reviewed_timestamp()
    with _MASTER_LOCK:
        existing = _read_master_items()
        start_num = _next_record_number(existing)
        for offset, entry in enumerate(new_items):
            entry["record_id"] = f"RD-{start_num + offset:03d}"
            entry["saved_at"] = now
        combined = _sort_master_items(existing + new_items)
        try:
            _write_master_items(combined)
        except (WorkbookError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"added_count": len(new_items), "master": _master_payload(combined)}


@app.post("/api/master/status/{index}")
def update_master_status(index: int, repair_status: str = Form(...)):
    if repair_status not in REPAIR_STATUSES:
        raise HTTPException(status_code=400, detail="สถานะไม่ถูกต้อง")
    with _MASTER_LOCK:
        items = _read_master_items()
        if index < 0 or index >= len(items):
            raise HTTPException(status_code=404, detail="ไม่พบรายการที่ระบุ")
        items[index]["repair_status"] = repair_status
        ordered = _sort_master_items(items)
        _write_master_items(ordered)
        return _master_payload(ordered)


@app.post("/api/master/merge-file")
def merge_master_file(file: UploadFile = File(...)):
    raw = file.file.read()
    try:
        imported = parse_inspection_report(raw)
    except WorkbookError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not imported:
        raise HTTPException(status_code=400, detail="ไม่พบข้อมูลในไฟล์ .xlsx ที่อัปโหลด")

    now = reviewed_timestamp()
    with _MASTER_LOCK:
        existing = _read_master_items()
        if not existing:
            for idx, entry in enumerate(imported, 1):
                if not entry.get("record_id"):
                    entry["record_id"] = f"RD-{idx:03d}"
                if not entry.get("saved_at"):
                    entry["saved_at"] = now
            combined = imported
        else:
            start_num = _next_record_number(existing)
            for offset, entry in enumerate(imported):
                entry["record_id"] = f"RD-{start_num + offset:03d}"
                if not entry.get("saved_at"):
                    entry["saved_at"] = now
            combined = _sort_master_items(existing + imported)
        _write_master_items(combined)
        return {"added_count": len(imported), "master": _master_payload(combined)}


@app.post("/api/master/delete/{index}")
def delete_master_record(index: int):
    with _MASTER_LOCK:
        items = _read_master_items()
        if index < 0 or index >= len(items):
            raise HTTPException(status_code=404, detail="ไม่พบรายการที่ต้องการลบ")
        items.pop(index)
        _write_master_items(items)
        return _master_payload(items)


@app.get("/api/master/download")
def download_master_report():
    with _MASTER_LOCK:
        if not MASTER_XLSX.is_file():
            raise HTTPException(status_code=404, detail="ยังไม่มีไฟล์หลัก กรุณาบันทึกรายการก่อน")
        payload = MASTER_XLSX.read_bytes()
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": 'attachment; filename="RoadScope_master.xlsx"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/survey/template")
def download_survey_template():
    path = ROOT / "templates" / "RoadScope_survey_template.xlsx"
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="RoadScope_survey_template.xlsx",
    )


@app.get("/api/survey/example")
def download_survey_example():
    path = ROOT / "templates" / "RoadScope_survey_example.xlsx"
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="RoadScope_survey_example.xlsx",
    )


@app.post("/api/survey/import")
def import_survey(
    file: UploadFile | None = File(default=None),
    use_example: bool = Form(default=False),
):
    if use_example:
        raw = (ROOT / "templates" / "RoadScope_survey_example.xlsx").read_bytes()
        filename = "RoadScope_survey_example.xlsx"
    elif file is not None:
        raw = file.file.read()
        filename = file.filename or "survey.xlsx"
    else:
        raise HTTPException(status_code=400, detail="กรุณาอัปโหลดไฟล์ .xlsx หรือเลือกใช้ไฟล์ตัวอย่าง")

    try:
        records = parse_workbook(raw)
    except WorkbookError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    sid = uuid.uuid4().hex
    _SURVEY_SESSIONS[sid] = {"filename": filename, "records": records}
    while len(_SURVEY_SESSIONS) > MAX_SURVEY_SESSIONS:
        _SURVEY_SESSIONS.popitem(last=False)

    return _survey_payload(sid, _SURVEY_SESSIONS[sid])


@app.get("/api/survey/{sid}")
def get_survey(sid: str):
    session = _get_session(sid)
    return _survey_payload(sid, session)


@app.get("/api/survey/{sid}/image/{key}")
def get_survey_image(sid: str, key: str):
    session = _get_session(sid)
    rec = next((r for r in session["records"] if r["key"] == key), None)
    if rec is None or not rec.get("image_bytes"):
        raise HTTPException(status_code=404, detail="Image not found")
    raw = rec["image_bytes"]
    return Response(content=raw, media_type=_image_mime(raw))


@app.post("/api/survey/{sid}/analyze")
def analyze_survey(sid: str, reanalyze_all: bool = False):
    session = _get_session(sid)
    records = session["records"]
    net, ck = get_loaded_model()
    analyzed = 0
    failed = 0

    for r in records:
        if record_errors(r, records):
            continue
        if r.get("prediction") and not reanalyze_all:
            continue
        try:
            inp = prepare_inference_input(r["image_bytes"])
            r["prediction"] = predict_image(inp, net, ck)
            r["analysis_error"] = None
            r["confirmed_code"] = None
            r["reviewed_at"] = ""
            analyzed += 1
        except (ValueError, RuntimeError) as exc:
            r["analysis_error"] = str(exc)
            failed += 1

    payload = _survey_payload(sid, session)
    payload["analyzed_count"] = analyzed
    payload["failed_count"] = failed
    return payload


@app.post("/api/survey/{sid}/record/{key}")
def update_survey_record(
    sid: str,
    key: str,
    record_id: str = Form(...),
    road: str = Form(default=""),
    landmark: str = Form(default=""),
    lat: str = Form(default=""),
    lon: str = Form(default=""),
    note: str = Form(default=""),
    review_note: str = Form(default=""),
    confirmed_code: str = Form(default=""),
    confirm: bool = Form(default=False),
    unconfirm: bool = Form(default=False),
    replacement: UploadFile | None = File(default=None),
):
    session = _get_session(sid)
    records = session["records"]
    idx = next((i for i, r in enumerate(records) if r["key"] == key), None)
    if idx is None:
        raise HTTPException(status_code=404, detail="ไม่พบรายการที่ระบุ")

    current = records[idx]
    updated = dict(current)
    for field, val in {
        "record_id": record_id,
        "road": road,
        "landmark": landmark,
        "lat": lat,
        "lon": lon,
        "note": note,
        "review_note": review_note,
    }.items():
        updated[field] = val.strip()

    changed = any(
        updated[k] != current.get(k, "")
        for k in ("record_id", "road", "landmark", "lat", "lon", "note", "review_note")
    )

    if replacement is not None and (replacement.filename or ""):
        raw = replacement.file.read()
        try:
            decode_image(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if raw != current.get("image_bytes"):
            updated["image_bytes"] = raw
            updated["prediction"] = None
            updated["image_errors"] = []
            updated["analysis_error"] = None
            changed = True

    updated["formula_errors"] = []
    if changed:
        updated["confirmed_code"] = None
        updated["reviewed_at"] = ""

    proposed = [updated if i == idx else r for i, r in enumerate(records)]
    errs = record_errors(updated, proposed)

    if unconfirm:
        updated["confirmed_code"] = None
        updated["reviewed_at"] = ""
    elif confirm:
        if errs:
            records[idx] = updated
            raise HTTPException(status_code=400, detail="บันทึกแล้ว แต่ยังยืนยันไม่ได้: " + "; ".join(errs))
        if not updated.get("prediction"):
            records[idx] = updated
            raise HTTPException(status_code=400, detail="ยังไม่มีผลวิเคราะห์จากโมเดล กรุณากดวิเคราะห์ก่อนยืนยัน")
        if confirmed_code not in CLASSES:
            raise HTTPException(status_code=400, detail="กรุณาเลือกประเภทความเสียหายที่รองรับ")
        updated["confirmed_code"] = confirmed_code
        updated["reviewed_at"] = reviewed_timestamp()

    records[idx] = updated
    return _survey_payload(sid, session)


@app.post("/api/survey/{sid}/export")
def export_survey(sid: str, kind: str = Form(default="confirmed")):
    session = _get_session(sid)
    records = session["records"]
    if kind == "confirmed":
        ready_confirmed = [
            r for r in records if not record_errors(r, records) and r.get("confirmed_code")
        ]
        selected = ready_confirmed
    else:
        selected = records

    try:
        payload = export_report(selected, records)
    except WorkbookError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="RoadScope_reviewed_report.xlsx"'},
    )


@app.get("/api/download/handoff")
def download_handoff():
    return FileResponse(MODELS_DIR / "HANDOFF.md", filename="RoadScope_HANDOFF.md")


@app.get("/api/download/model-card")
def download_model_card():
    return FileResponse(MODELS_DIR / "model_card.json", filename="RoadScope_model_card.json")
