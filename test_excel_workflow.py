"""Unit tests for Excel workbook parsing, validation, and XLSX report export."""
import copy
import io
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from excel_io import (
    NS,
    WorkbookError,
    export_inspection_report,
    export_report,
    parse_workbook,
    record_errors,
    reviewed_timestamp,
)

ROOT = Path(__file__).resolve().parent
EXAMPLE = (ROOT / "templates/RoadScope_survey_example.xlsx").read_bytes()


def change_xml(data, path, change):
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dest:
        for f in src.infolist():
            payload = src.read(f.filename)
            if f.filename == path:
                root = ET.fromstring(payload)
                change(root)
                payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            dest.writestr(f.filename, payload)
    return out.getvalue()


class ExcelTests(unittest.TestCase):
    def test_row_image_mapping(self):
        rows = parse_workbook(EXAMPLE)
        self.assertEqual([r["record_id"] for r in rows], ["RD001", "RD002", "RD003", "RD004"])
        self.assertTrue(all(r["image_bytes"] for r in rows))
        self.assertTrue(all(not record_errors(r, rows) for r in rows))
        self.assertEqual(len(set(r["image_bytes"] for r in rows)), 4)

    def test_blank_and_invalid_workbook(self):
        for data in [b"not a zip", (ROOT / "templates/RoadScope_survey_template.xlsx").read_bytes()]:
            with self.assertRaises(WorkbookError):
                parse_workbook(data)

    def test_wrong_column_never_shifts_other_images(self):
        rows = parse_workbook(EXAMPLE)
        with zipfile.ZipFile(io.BytesIO(EXAMPLE)) as z:
            part = next(n for n in z.namelist() if n.startswith("xl/drawings/") and n.endswith(".xml"))

        def mutation(doc):
            doc[0].find("x:from/x:col", NS).text = "2"

        bad = parse_workbook(change_xml(EXAMPLE, part, mutation))
        self.assertIsNone(bad[0]["image_bytes"])
        self.assertTrue(any("คอลัมน์ B" in e for e in record_errors(bad[0], bad)))
        self.assertEqual(rows[1]["image_bytes"], bad[1]["image_bytes"])

    def test_multiple_images_same_row_rejected(self):
        with zipfile.ZipFile(io.BytesIO(EXAMPLE)) as z:
            part = next(n for n in z.namelist() if n.startswith("xl/drawings/") and n.endswith(".xml"))

        def mutation(doc):
            doc.append(copy.deepcopy(doc[0]))

        rows = parse_workbook(change_xml(EXAMPLE, part, mutation))
        self.assertTrue(any("หลายภาพ" in e for e in record_errors(rows[0], rows)))

    def test_duplicate_ids_and_zero_coordinates(self):
        rows = parse_workbook(EXAMPLE)
        rows[1]["record_id"] = rows[0]["record_id"]
        self.assertTrue(any("ซ้ำ" in e for e in record_errors(rows[0], rows)))
        rows = parse_workbook(EXAMPLE)
        rows[0].update(road="", landmark="", lat=0, lon=0)
        self.assertEqual(record_errors(rows[0], rows), [])
        rows[0]["lon"] = ""
        self.assertTrue(any("ครบคู่" in e for e in record_errors(rows[0], rows)))

    def test_export_keeps_prediction_confirmation_and_images(self):
        rows = parse_workbook(EXAMPLE)
        rows[0].update(
            lat=13.7563,
            lon=100.5018,
            confirmed_code="D00",
            reviewed_at=reviewed_timestamp(),
            prediction={"class_code": "D20", "class_name_th": "รอยแตกหนังจระเข้", "confidence": 0.949},
            note="=literal text, not a formula",
        )
        payload = export_report([rows[0]], rows)
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            doc = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
            values = {c.get("r"): c for c in doc.findall("s:sheetData/s:row/s:c", NS)}
            self.assertEqual(values["H2"].find("s:is/s:t", NS).text, "D20")
            self.assertEqual(values["K2"].find("s:is/s:t", NS).text, "D00")
            self.assertIsNone(values["G2"].find("s:f", NS))
            self.assertEqual(float(values["J2"].find("s:v", NS).text), 0.949)
            self.assertTrue(values["J2"].get("s"))
            self.assertEqual(len([n for n in z.namelist() if n.startswith("xl/media/road_export_")]), 1)

    def test_export_inspection_report(self):
        raw = (ROOT / "test_images/D40_01.jpg").read_bytes()
        payload = export_inspection_report([
            {
                "record_id": "RD-001",
                "class_code": "D40",
                "class_name_th": "หลุมบ่อ",
                "confidence": 0.95,
                "low_confidence": False,
                "name": "D40_01.jpg",
                "image_bytes": raw,
            }
        ])
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            doc = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
            values = {c.get("r"): c for c in doc.findall("s:sheetData/s:row/s:c", NS)}
            self.assertEqual(values["A2"].find("s:is/s:t", NS).text, "RD-001")
            self.assertEqual(values["C2"].find("s:is/s:t", NS).text, "D40")
            self.assertEqual(len([n for n in z.namelist() if n.startswith("xl/media/road_export_")]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
