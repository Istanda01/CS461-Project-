"""Read anchored images from the supported XLSX form; export using an authored base.
No external links are fetched and Excel formulas are never evaluated.
"""
import collections
from datetime import datetime
import io
import math
from pathlib import Path
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from zoneinfo import ZoneInfo

from web_utils import decode_image

ROOT = Path(__file__).resolve().parent
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
X = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS = {"s": S, "r": R, "p": P, "x": X, "a": A}
HEADERS = ["รหัสรายการ", "ภาพความเสียหาย", "ชื่อถนน / สถานที่", "จุดสังเกต", "ละติจูด", "ลองจิจูด", "หมายเหตุ"]
MAX_ROWS = 100


class WorkbookError(ValueError):
    pass


def _xml(data):
    if len(data) > 20 * 1024 * 1024:
        raise WorkbookError("ส่วนข้อมูล Excel มีขนาดใหญ่เกินกำหนด")
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise WorkbookError("ไม่รองรับ XML ที่มี DTD หรือ entity")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise WorkbookError("โครงสร้าง XML ในไฟล์ Excel ไม่สมบูรณ์") from exc


def _target(part, target):
    if "\\" in target:
        raise WorkbookError("ตำแหน่งไฟล์ใน Excel ไม่ถูกต้อง")
    resolved = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(posixpath.dirname(part), target))
    if not resolved.startswith("xl/"):
        raise WorkbookError("พบความสัมพันธ์ไฟล์นอกโครงสร้าง Excel ที่รองรับ")
    return resolved


def _rels(z, part):
    path = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
    if path not in z.namelist():
        return {}
    return {n.get("Id"): _target(part, n.get("Target", "")) for n in _xml(z.read(path)) if n.get("TargetMode") != "External"}


def _text(c, strings):
    if c is None:
        return ""
    typ = c.get("t")
    v = c.find("s:v", NS)
    if typ == "inlineStr":
        return "".join(t.text or "" for t in c.findall(".//s:t", NS))
    raw = v.text if v is not None and v.text is not None else ""
    if typ == "s":
        try:
            return strings[int(raw)]
        except (ValueError, IndexError) as exc:
            raise WorkbookError("ดัชนีข้อความใน Excel ไม่ถูกต้อง") from exc
    return raw


def coordinate(value, kind):
    if value is None or str(value).strip() == "":
        return None, None
    try:
        val = float(str(value).strip())
        limit = 90 if kind == "lat" else 180
        if not math.isfinite(val) or not -limit <= val <= limit:
            raise ValueError()
        return val, None
    except (ValueError, TypeError):
        return None, ("ละติจูดต้องอยู่ระหว่าง -90 ถึง 90" if kind == "lat" else "ลองจิจูดต้องอยู่ระหว่าง -180 ถึง 180")


def record_errors(record, records):
    errors = list(record.get("image_errors", [])) + list(record.get("formula_errors", []))
    identity = str(record.get("record_id", "")).strip()
    if not identity:
        errors.append("ยังไม่ระบุรหัสรายการ")
    elif sum(str(r.get("record_id", "")).strip().casefold() == identity.casefold() for r in records) > 1:
        errors.append("รหัสรายการซ้ำ")
    if not record.get("image_bytes") and not record.get("image_errors"):
        errors.append("ไม่พบภาพในแถวนี้")
    lat, e1 = coordinate(record.get("lat"), "lat")
    lon, e2 = coordinate(record.get("lon"), "lon")
    if e1:
        errors.append(e1)
    if e2:
        errors.append(e2)
    rawlat = str(record.get("lat") if record.get("lat") is not None else "").strip()
    rawlon = str(record.get("lon") if record.get("lon") is not None else "").strip()
    # Preserve zero coordinates: no truthiness check on parsed numeric values.
    if bool(rawlat) != bool(rawlon):
        errors.append("กรอกพิกัดละติจูดและลองจิจูดให้ครบคู่")
    has_location = bool(str(record.get("road", "")).strip() or str(record.get("landmark", "")).strip())
    if not has_location and not (lat is not None and lon is not None):
        errors.append("ยังไม่ระบุชื่อถนน จุดสังเกต หรือพิกัดที่ครบคู่")
    return list(dict.fromkeys(errors))


def status(record, records):
    if record_errors(record, records):
        return "ข้อมูลไม่ครบ"
    if record.get("confirmed_code"):
        return "ยืนยันแล้ว"
    if record.get("prediction"):
        return "รอตรวจทาน"
    if record.get("analysis_error"):
        return "วิเคราะห์ไม่สำเร็จ"
    return "พร้อมวิเคราะห์"


def parse_workbook(data):
    if not data or len(data) > 50 * 1024 * 1024:
        raise WorkbookError("รองรับ Excel ขนาดไม่เกิน 50 MB")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = z.infolist()
            names = z.namelist()
            if len(names) > 2000 or len(names) != len(set(names)):
                raise WorkbookError("โครงสร้างไฟล์มีจำนวนส่วนมากเกินไปหรือชื่อส่วนซ้ำกัน")
            if sum(i.file_size for i in infos) > 200 * 1024 * 1024:
                raise WorkbookError("ข้อมูลหลังแตกไฟล์ใหญ่เกิน 200 MB")
            if any(i.flag_bits & 1 for i in infos):
                raise WorkbookError("ไม่รองรับไฟล์ที่เข้ารหัสหรือมีรหัสผ่าน")
            if "xl/workbook.xml" not in names:
                raise WorkbookError("กรุณาใช้ไฟล์ .xlsx ตามแบบฟอร์ม")
            if any(n.startswith("xl/richData/") or n.startswith("xl/cellimages") for n in names):
                raise WorkbookError("พบภาพแบบในเซลล์ที่ยังไม่รองรับ กรุณาใช้ Insert > Pictures > Place over Cells ตามแบบฟอร์ม")
            book = _xml(z.read("xl/workbook.xml"))
            rels = _rels(z, "xl/workbook.xml")
            sheet = next((n for n in book.findall("s:sheets/s:sheet", NS) if n.get("name") == "สำรวจถนน"), None)
            if sheet is None:
                raise WorkbookError("ไม่พบชีต “สำรวจถนน” กรุณาใช้แบบฟอร์มที่ดาวน์โหลดจากเว็บ")
            part = rels.get(sheet.get("{" + R + "}id"))
            if not part or part not in names:
                raise WorkbookError("ไม่พบข้อมูลชีตสำรวจถนน")
            strings = []
            if "xl/sharedStrings.xml" in names:
                strings = ["".join(t.text or "" for t in si.findall(".//s:t", NS)) for si in _xml(z.read("xl/sharedStrings.xml"))]
            doc = _xml(z.read(part))
            rows = {}
            formula_rows = collections.defaultdict(list)
            for row in doc.findall("s:sheetData/s:row", NS):
                number = int(row.get("r", "0"))
                if number > 5000:
                    raise WorkbookError("เลขแถวเกิน 5000 กรุณาย้ายข้อมูลมาต้นชีต")
                cells = {}
                for c in row.findall("s:c", NS):
                    address = c.get("r", "")
                    m = re.match(r"([A-Z]+)", address)
                    if not m:
                        continue
                    col = m.group(1)
                    if col in list("ABCDEFG"):
                        if c.find("s:f", NS) is not None:
                            formula_rows[number].append("มีสูตรในข้อมูลนำเข้า กรุณาแปลงเป็นค่าข้อความหรือตัวเลขก่อน")
                            cells[col] = ""
                        else:
                            cells[col] = _text(c, strings).strip()
                if any(cells.values()) or number == 1 or formula_rows.get(number):
                    rows[number] = cells
            if [rows.get(1, {}).get(c, "") for c in "ABCDEFG"] != HEADERS:
                raise WorkbookError("หัวตาราง A1:G1 ไม่ตรงแบบฟอร์ม กรุณาใช้ไฟล์แบบฟอร์มและไม่เปลี่ยนชื่อคอลัมน์")
            images = collections.defaultdict(list)
            image_errors = collections.defaultdict(list)
            sheetrels = _rels(z, part)
            for drawingref in doc.findall("s:drawing", NS):
                dpart = sheetrels.get(drawingref.get("{" + R + "}id"))
                if not dpart:
                    continue
                drawing = _xml(z.read(dpart))
                drels = _rels(z, dpart)
                for anchor in drawing:
                    picture = anchor.find("x:pic", NS)
                    if picture is None:
                        continue
                    origin = anchor.find("x:from", NS)
                    if origin is None:
                        raise WorkbookError("พบภาพที่ไม่ยึดกับแถว กรุณาวางภาพในคอลัมน์ B ตามแบบฟอร์ม")
                    rn = int(origin.findtext("x:row", "-1", NS)) + 1
                    col = int(origin.findtext("x:col", "-1", NS))
                    if rn < 2 or rn > 5000:
                        raise WorkbookError("ภาพต้องเริ่มที่แถวข้อมูลตั้งแต่แถว 2 ถึง 5000")
                    if col != 1:
                        image_errors[rn].append("ภาพเริ่มนอกคอลัมน์ B กรุณาย้ายภาพให้ตรงแถวในคอลัมน์ B")
                        continue
                    blip = picture.find(".//a:blip", NS)
                    target = drels.get(blip.get("{" + R + "}embed")) if blip is not None else None
                    if not target:
                        image_errors[rn].append("ภาพเป็นลิงก์ภายนอกหรืออ่านความสัมพันธ์ภาพไม่ได้")
                        continue
                    if target not in names:
                        image_errors[rn].append("ไม่พบไฟล์ภาพที่ฝังไว้")
                        continue
                    raw = z.read(target)
                    try:
                        decode_image(raw)
                    except ValueError as exc:
                        image_errors[rn].append(str(exc))
                        continue
                    images[rn].append(raw)
            rownums = sorted((set(rows) | set(images) | set(image_errors) | set(formula_rows)) - {1})
            if len(rownums) > MAX_ROWS:
                raise WorkbookError(f"รองรับสูงสุด {MAX_ROWS} รายการต่อไฟล์")
            records = []
            for number in rownums:
                cells = rows.get(number, {})
                image = images[number]
                errs = list(image_errors[number])
                if len(image) > 1:
                    errs.append("พบหลายภาพในแถวเดียว กรุณาใช้หนึ่งภาพต่อแถว")
                records.append(
                    {
                        "key": f"row_{number}",
                        "excel_row": number,
                        "record_id": cells.get("A", ""),
                        "road": cells.get("C", ""),
                        "landmark": cells.get("D", ""),
                        "lat": cells.get("E", ""),
                        "lon": cells.get("F", ""),
                        "note": cells.get("G", ""),
                        "image_bytes": image[0] if len(image) == 1 and not errs else None,
                        "image_errors": errs,
                        "formula_errors": list(formula_rows[number]),
                        "prediction": None,
                        "confirmed_code": None,
                        "review_note": "",
                        "reviewed_at": "",
                        "analysis_error": None,
                        "original": dict(cells),
                    }
                )
            if not records:
                raise WorkbookError("ไฟล์ยังไม่มีรายการ กรุณากรอกข้อมูลและแทรกภาพก่อนอัปโหลด")
            return records
    except WorkbookError:
        raise
    except (zipfile.BadZipFile, KeyError, ValueError, ET.ParseError, RuntimeError, OverflowError) as exc:
        raise WorkbookError("อ่าน Excel ไม่สำเร็จ กรุณาใช้ .xlsx ที่สมบูรณ์และไม่ใส่รหัสผ่าน") from exc


def reviewed_timestamp():
    return datetime.now(ZoneInfo("Asia/Bangkok")).isoformat(timespec="seconds")


def _cell(parent, col, row, value, style=None):
    if (value is None or value == "") and not style:
        return
    c = ET.SubElement(parent, "{" + S + "}c", {"r": f"{col}{row}"})
    if style:
        c.set("s", str(style))
    if value is None or value == "":
        return
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        ET.SubElement(c, "{" + S + "}v").text = str(value)
    else:
        c.set("t", "inlineStr")
        txt = ET.SubElement(ET.SubElement(c, "{" + S + "}is"), "{" + S + "}t")
        txt.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        txt.text = str(value)


def _xmlbytes(root):
    # OPC content-types/relationship roots require the conventional default namespace.
    if root.tag.startswith("{" + CT + "}"):
        ET.register_namespace("", CT)
    elif root.tag.startswith("{" + P + "}"):
        ET.register_namespace("", P)
    else:
        ET.register_namespace("x", S)
        ET.register_namespace("r", R)
        ET.register_namespace("xdr", X)
        ET.register_namespace("a", A)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _open_report_base():
    template = ROOT / "templates" / "report_base.xlsx"
    with zipfile.ZipFile(template) as src:
        parts = {i.filename: src.read(i.filename) for i in src.infolist()}
    book = _xml(parts["xl/workbook.xml"])
    sheet = next(iter(book.find("s:sheets", NS)))
    relationships = _xml(parts["xl/_rels/workbook.xml.rels"])
    mapping = {n.get("Id"): _target("xl/workbook.xml", n.get("Target")) for n in relationships}
    part = mapping[sheet.get("{" + R + "}id")]
    doc = _xml(parts[part])
    sheetdata = doc.find("s:sheetData", NS)
    drawing = ET.Element("{" + X + "}wsDr")
    drels = ET.Element("{" + P + "}Relationships")
    content = _xml(parts["[Content_Types].xml"])
    for n in list(content):
        if n.get("PartName", "").startswith("/xl/drawings/"):
            content.remove(n)
    return parts, part, doc, sheetdata, drawing, drels, content


def _embed_sheet_image(parts, drawing, drels, content, imagecount, raw, row_index, name, max_thumb=None):
    from PIL import Image, ImageOps

    image = decode_image(raw)
    if max_thumb is not None:
        thumb = ImageOps.contain(image, max_thumb)
        buf = io.BytesIO()
        thumb.save(buf, format="JPEG", quality=85)
        media_bytes = buf.getvalue()
        extension = "jpg"
        w, h = thumb.size
    else:
        with Image.open(io.BytesIO(raw)) as original:
            orientation = original.getexif().get(274, 1)
            extension = "jpg" if original.format == "JPEG" else "png"
        if orientation != 1:
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            media_bytes = buf.getvalue()
            extension = "png"
        else:
            media_bytes = raw
        w, h = image.width, image.height

    if not any(n.get("Extension") == extension for n in content):
        ET.SubElement(
            content,
            "{" + CT + "}Default",
            Extension=extension,
            ContentType="image/jpeg" if extension == "jpg" else "image/png",
        )
    imagecount += 1
    rid = f"rId{imagecount}"
    media = f"xl/media/road_export_{imagecount}.{extension}"
    parts[media] = media_bytes
    anchor = ET.SubElement(drawing, "{" + X + "}oneCellAnchor")
    start = ET.SubElement(anchor, "{" + X + "}from")
    for tag, val in [("col", 1), ("colOff", 38100), ("row", row_index - 1), ("rowOff", 38100)]:
        ET.SubElement(start, "{" + X + "}" + tag).text = str(val)
    ratio = min(174 / max(w, 1), 118 / max(h, 1))
    ET.SubElement(anchor, "{" + X + "}ext", cx=str(int(w * ratio * 9525)), cy=str(int(h * ratio * 9525)))
    pic = ET.SubElement(anchor, "{" + X + "}pic")
    nv = ET.SubElement(pic, "{" + X + "}nvPicPr")
    ET.SubElement(nv, "{" + X + "}cNvPr", id=str(imagecount), name=name or f"Image{imagecount}")
    ET.SubElement(nv, "{" + X + "}cNvPicPr")
    fill = ET.SubElement(pic, "{" + X + "}blipFill")
    ET.SubElement(fill, "{" + A + "}blip", {"{" + R + "}embed": rid})
    ET.SubElement(ET.SubElement(fill, "{" + A + "}stretch"), "{" + A + "}fillRect")
    sp = ET.SubElement(pic, "{" + X + "}spPr")
    geo = ET.SubElement(sp, "{" + A + "}prstGeom", prst="rect")
    ET.SubElement(geo, "{" + A + "}avLst")
    ET.SubElement(anchor, "{" + X + "}clientData")
    ET.SubElement(drels, "{" + P + "}Relationship", Id=rid, Type=R + "/image", Target="../media/" + posixpath.basename(media))
    return imagecount


def _finalize_export_workbook(parts, part, doc, drawing, drels, content, imagecount):
    for old in list(doc.findall("s:drawing", NS)):
        doc.remove(old)
    if imagecount:
        dpath = "xl/drawings/road_report.xml"
        parts[dpath] = _xmlbytes(drawing)
        parts["xl/drawings/_rels/road_report.xml.rels"] = _xmlbytes(drels)
        relpath = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
        srels = _xml(parts[relpath]) if relpath in parts else ET.Element("{" + P + "}Relationships")
        for rel in list(srels):
            if rel.get("Type", "").endswith("/drawing"):
                srels.remove(rel)
        rid = "rIdRoadScopeDrawing"
        ET.SubElement(srels, "{" + P + "}Relationship", Id=rid, Type=R + "/drawing", Target="../drawings/road_report.xml")
        parts[relpath] = _xmlbytes(srels)
        ET.SubElement(doc, "{" + S + "}drawing", {"{" + R + "}id": rid})
        ET.SubElement(content, "{" + CT + "}Override", PartName="/" + dpath, ContentType="application/vnd.openxmlformats-officedocument.drawing+xml")
    parts[part] = _xmlbytes(doc)
    parts["[Content_Types].xml"] = _xmlbytes(content)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return output.getvalue()


def export_report(records, all_records):
    """Populate and package the authored survey report base, retaining its styles."""
    if not records:
        raise WorkbookError("ยังไม่มีรายการสำหรับส่งออก")
    from model import CLASSES, THAI_NAMES

    names = dict(zip(CLASSES, THAI_NAMES))
    parts, part, doc, sheetdata, drawing, drels, content = _open_report_base()
    styles = {}
    row2 = next((r for r in sheetdata if r.get("r") == "2"), None)
    if row2 is not None:
        for c in row2:
            styles[re.sub("[0-9]", "", c.get("r", ""))] = c.get("s")
    for row in list(sheetdata):
        if row.get("r") != "1":
            sheetdata.remove(row)
    imagecount = 0
    for i, record in enumerate(records, 2):
        pred = record.get("prediction") or {}
        code = record.get("confirmed_code")
        lat, _ = coordinate(record.get("lat"), "lat")
        lon, _ = coordinate(record.get("lon"), "lon")
        values = [
            record["record_id"],
            None,
            record["road"],
            record["landmark"],
            lat,
            lon,
            record["note"],
            pred.get("class_code"),
            pred.get("class_name_th"),
            pred.get("confidence"),
            code,
            names.get(code),
            status(record, all_records),
            record.get("review_note", ""),
            record.get("reviewed_at", ""),
            "; ".join(record_errors(record, all_records)),
        ]
        row = ET.SubElement(sheetdata, "{" + S + "}row", {"r": str(i), "ht": "100", "customHeight": "1"})
        for col, value in zip("ABCDEFGHIJKLMNOP", values):
            _cell(row, col, i, value, styles.get(col))
        raw = record.get("image_bytes")
        if raw:
            imagecount = _embed_sheet_image(parts, drawing, drels, content, imagecount, raw, i, record["record_id"])
    dimension = doc.find("s:dimension", NS)
    if dimension is not None:
        dimension.set("ref", f"A1:P{len(records) + 1}")
    return _finalize_export_workbook(parts, part, doc, drawing, drels, content, imagecount)


def export_inspection_report(items):
    """Export sorted image-inspection results with embedded thumbnails into an XLSX report."""
    if not items:
        raise WorkbookError("ยังไม่มีรายการสำหรับส่งออก")
    parts, part, doc, sheetdata, drawing, drels, content = _open_report_base()
    for row in list(sheetdata):
        sheetdata.remove(row)

    headers = ["รหัสรายการ", "ภาพความเสียหาย", "รหัสความเสียหาย", "ความเสียหาย", "เปอร์เซ็นความมั่นใจ", "สถานะความมั่นใจ", "สถานะ", "วันที่บันทึก"]
    cols_node = doc.find("s:cols", NS)
    if cols_node is not None:
        widths = ["15", "24", "18", "24", "20", "24", "18", "22"]
        for col_el in list(cols_node):
            cols_node.remove(col_el)
        for idx, width in enumerate(widths, 1):
            ET.SubElement(cols_node, "{" + S + "}col", {"min": str(idx), "max": str(idx), "width": width, "hidden": "0", "customWidth": "1"})

    hrow = ET.SubElement(sheetdata, "{" + S + "}row", {"r": "1", "ht": "26", "customHeight": "1"})
    for col, title in zip("ABCDEFGH", headers):
        _cell(hrow, col, 1, title, "5")

    col_styles = {"A": "10", "B": "7", "C": "7", "D": "7", "E": "9", "F": "7", "G": "7", "H": "10"}
    imagecount = 0
    for i, item in enumerate(items, 2):
        conf_status = "ควรตรวจสอบเอง (< 50%)" if item.get("low_confidence") else "มั่นใจปกติ"
        values = [
            item.get("record_id", ""),
            None,
            item.get("class_code", ""),
            item.get("class_name_th", ""),
            float(item.get("confidence", 0.0)),
            conf_status,
            item.get("repair_status") or "รอซ่อม",
            item.get("saved_at", ""),
        ]
        row = ET.SubElement(sheetdata, "{" + S + "}row", {"r": str(i), "ht": "100", "customHeight": "1"})
        for col, val in zip("ABCDEFGH", values):
            _cell(row, col, i, val, col_styles.get(col))
        raw = item.get("image_bytes")
        if raw:
            imagecount = _embed_sheet_image(
                parts, drawing, drels, content, imagecount, raw, i, item.get("record_id"), max_thumb=(320, 220)
            )

    # Place Excel AutoFilter right after sheetData (OOXML order: sheetData -> autoFilter -> pageMargins -> drawing).
    for old_af in list(doc.findall("s:autoFilter", NS)):
        doc.remove(old_af)
    sd_idx = list(doc).index(sheetdata)
    af = ET.Element("{" + S + "}autoFilter", {"ref": f"A1:H{len(items) + 1}"})
    doc.insert(sd_idx + 1, af)

    dimension = doc.find("s:dimension", NS)
    if dimension is not None:
        dimension.set("ref", f"A1:H{len(items) + 1}")
    return _finalize_export_workbook(parts, part, doc, drawing, drels, content, imagecount)


def parse_inspection_report(data):
    """Read rows and embedded images back from an exported inspection/master XLSX file."""
    if not data:
        return []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            if "xl/workbook.xml" not in names:
                raise WorkbookError("ไม่พบโครงสร้างไฟล์ Excel (.xlsx)")
            book = _xml(z.read("xl/workbook.xml"))
            rels = _rels(z, "xl/workbook.xml")
            sheet = next(iter(book.findall("s:sheets/s:sheet", NS)), None)
            if sheet is None:
                raise WorkbookError("ไม่พบชีตข้อมูลในไฟล์ Excel")
            part = rels.get(sheet.get("{" + R + "}id"))
            if not part or part not in names:
                raise WorkbookError("ไม่พบชีตข้อมูลในไฟล์ Excel")

            strings = []
            if "xl/sharedStrings.xml" in names:
                strings = ["".join(t.text or "" for t in si.findall(".//s:t", NS)) for si in _xml(z.read("xl/sharedStrings.xml"))]

            doc = _xml(z.read(part))
            images_by_row = {}
            sheetrels = _rels(z, part)
            for drawingref in doc.findall("s:drawing", NS):
                dpart = sheetrels.get(drawingref.get("{" + R + "}id"))
                if not dpart or dpart not in names:
                    continue
                drawing = _xml(z.read(dpart))
                drels = _rels(z, dpart)
                for anchor in drawing:
                    pic = anchor.find("x:pic", NS)
                    origin = anchor.find("x:from", NS)
                    if pic is None or origin is None:
                        continue
                    rn = int(origin.findtext("x:row", "-1", NS)) + 1
                    blip = pic.find(".//a:blip", NS)
                    target = drels.get(blip.get("{" + R + "}embed")) if blip is not None else None
                    if rn >= 2 and target and target in names:
                        images_by_row[rn] = z.read(target)

            header_g = ""
            items = []
            for row in doc.findall("s:sheetData/s:row", NS):
                rn = int(row.get("r", "0"))
                cells = {}
                for c in row.findall("s:c", NS):
                    addr = c.get("r", "")
                    m = re.match(r"([A-Z]+)", addr)
                    if m:
                        cells[m.group(1)] = _text(c, strings).strip()
                if rn == 1:
                    header_g = cells.get("G", "")
                    continue
                if rn < 2:
                    continue
                rid = cells.get("A", "")
                code = cells.get("C", "")
                if not rid and not code:
                    continue
                try:
                    conf = float(cells.get("E", "0") or 0.0)
                except ValueError:
                    conf = 0.0
                status_text = cells.get("F", "")
                col_g = cells.get("G", "")
                repair_status = col_g if (header_g == "สถานะ" and col_g) else "รอซ่อม"
                items.append(
                    {
                        "record_id": rid,
                        "class_code": code,
                        "class_name_th": cells.get("D", ""),
                        "confidence": conf,
                        "low_confidence": ("< 50%" in status_text) or (conf < 0.5),
                        "repair_status": repair_status,
                        "saved_at": cells.get("H", ""),
                        "image_bytes": images_by_row.get(rn),
                    }
                )
            return items
    except WorkbookError:
        raise
    except (zipfile.BadZipFile, KeyError, ValueError, ET.ParseError) as exc:
        raise WorkbookError("อ่านไฟล์รายงาน .xlsx เดิมไม่สำเร็จ") from exc
