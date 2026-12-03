"""End-to-end API tests for the FastAPI RoadScope web backend."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from fastapi.testclient import TestClient

from excel_io import NS
import web_server
from web_server import app

ROOT = Path(__file__).resolve().parent


class FastAPIWebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_pages_and_metadata(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("RoadScope", res.text)

        health = self.client.get("/api/health").json()
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["classes"], ["D00", "D10", "D20", "D40"])

        info = self.client.get("/api/model-info").json()
        self.assertEqual(len(info["classes"]), 4)
        self.assertEqual(info["model_card"]["test_metrics"]["n_images"], 3753)

        samples = self.client.get("/api/samples").json()
        self.assertEqual(len(samples["sets"]), 2)

    def test_predict_upload_and_error_handling(self):
        img1 = (ROOT / "test_images" / "D00_01.jpg").read_bytes()
        img2 = (ROOT / "test_images" / "D40_01.jpg").read_bytes()
        files = [
            ("images", ("D00_01.jpg", img1, "image/jpeg")),
            ("images", ("D40_01.jpg", img2, "image/jpeg")),
            ("images", ("broken.jpg", b"not an image", "image/jpeg")),
        ]
        res = self.client.post("/api/predict", files=files)
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(len(body["results"]), 2)
        self.assertEqual(len(body["errors"]), 1)
        self.assertEqual(body["errors"][0]["name"], "broken.jpg")
        for r in body["results"]:
            self.assertIn(r["class_code"], ["D00", "D10", "D20", "D40"])
            self.assertIn("low_confidence", r)

    def test_expected_outputs_parity_via_api(self):
        exp = json.loads((ROOT / "models" / "expected_outputs.json").read_text(encoding="utf-8"))
        tol = float(exp["tolerance"]["probs_abs"])
        sample_dir = Path(r"c:\road_scope_model")
        for item in exp["images"]:
            raw = (sample_dir / item["file"]).read_bytes()
            res = self.client.post("/api/predict", files=[("images", (Path(item["file"]).name, raw, "image/jpeg"))])
            self.assertEqual(res.status_code, 200)
            got = res.json()["results"][0]
            self.assertEqual(got["class_code"], item["label"])
            for c, val in item["probs"].items():
                self.assertLessEqual(abs(got["probabilities"][c] - val), tol)

    def test_full_excel_survey_workflow_via_api(self):
        imp = self.client.post("/api/survey/import", data={"use_example": "true"})
        self.assertEqual(imp.status_code, 200)
        data = imp.json()
        sid = data["session_id"]
        self.assertEqual(data["summary"]["total"], 4)
        self.assertEqual(data["summary"]["ready"], 4)

        img_res = self.client.get(data["records"][0]["image_url"])
        self.assertEqual(img_res.status_code, 200)

        ana = self.client.post(f"/api/survey/{sid}/analyze")
        self.assertEqual(ana.status_code, 200)
        ana_data = ana.json()
        self.assertEqual(ana_data["analyzed_count"], 4)
        self.assertEqual(ana_data["summary"]["predicted"], 4)

        first = ana_data["records"][0]
        upd = self.client.post(
            f"/api/survey/{sid}/record/{first['key']}",
            data={
                "record_id": first["record_id"],
                "road": first["road"],
                "landmark": first["landmark"],
                "lat": first["lat"],
                "lon": first["lon"],
                "note": first["note"],
                "review_note": "ตรวจทานผ่าน API",
                "confirmed_code": "D00",
                "confirm": "true",
            },
        )
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json()["summary"]["confirmed"], 1)

        exp_res = self.client.post(f"/api/survey/{sid}/export", data={"kind": "confirmed"})
        self.assertEqual(exp_res.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(exp_res.content)) as z:
            self.assertIn("xl/worksheets/sheet1.xml", z.namelist())
            media = [n for n in z.namelist() if n.startswith("xl/media/road_export_")]
            self.assertEqual(len(media), 1)

    def test_batch_xlsx_export_sorting_and_auto_ids(self):
        img_a = (ROOT / "test_images" / "D00_01.jpg").read_bytes()
        img_b = (ROOT / "test_images" / "D40_01.jpg").read_bytes()
        items = [
            {"name": "crack_long.jpg", "class_code": "D00", "class_name_th": "รอยแตกตามยาว", "confidence": 0.91, "low_confidence": False},
            {"name": "pothole_low.jpg", "class_code": "D40", "class_name_th": "หลุมบ่อ", "confidence": 0.42, "low_confidence": True},
            {"name": "transverse.jpg", "class_code": "D10", "class_name_th": "รอยแตกตามขวาง", "confidence": 0.88, "low_confidence": False},
            {"name": "pothole_high.jpg", "class_code": "D40", "class_name_th": "หลุมบ่อ", "confidence": 0.96, "low_confidence": False},
            {"name": "alligator.jpg", "class_code": "D20", "class_name_th": "รอยแตกหนังจระเข้", "confidence": 0.85, "low_confidence": False},
        ]
        files = [("images", (it["name"], img_b if it["class_code"] == "D40" else img_a, "image/jpeg")) for it in items]
        res = self.client.post("/api/export-batch-xlsx", data={"items_json": json.dumps(items)}, files=files)
        self.assertEqual(res.status_code, 200)

        with zipfile.ZipFile(io.BytesIO(res.content)) as z:
            doc = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
            rows = doc.findall("s:sheetData/s:row", NS)
            self.assertEqual(len(rows), 6)  # 1 header + 5 items
            got_order = []
            for row in rows[1:]:
                cells = {c.get("r")[0]: c for c in row.findall("s:c", NS)}
                rid = cells["A"].find("s:is/s:t", NS).text
                code = cells["C"].find("s:is/s:t", NS).text
                conf = float(cells["E"].find("s:v", NS).text)
                status_text = cells["F"].find("s:is/s:t", NS).text
                repair_status = cells["G"].find("s:is/s:t", NS).text
                got_order.append((rid, code, conf, status_text, repair_status))

            self.assertEqual(
                [(x[0], x[1], round(x[2], 2), x[4]) for x in got_order],
                [
                    ("RD-001", "D40", 0.96, "รอซ่อม"),
                    ("RD-002", "D40", 0.42, "รอซ่อม"),
                    ("RD-003", "D20", 0.85, "รอซ่อม"),
                    ("RD-004", "D10", 0.88, "รอซ่อม"),
                    ("RD-005", "D00", 0.91, "รอซ่อม"),
                ],
            )
            self.assertIn("< 50%", got_order[1][3])
            media = [n for n in z.namelist() if n.startswith("xl/media/road_export_")]
            self.assertEqual(len(media), 5)

    def test_master_append_preserves_order_ids_and_autofilter(self):
        img_a = (ROOT / "test_images" / "D00_01.jpg").read_bytes()
        img_b = (ROOT / "test_images" / "D40_01.jpg").read_bytes()
        view_res = self.client.get("/view")
        self.assertEqual(view_res.status_code, 200)
        self.assertIn("RoadScope", view_res.text)

        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td)
            mfile = mdir / "RoadScope_master.xlsx"
            with patch.object(web_server, "MASTER_DIR", mdir), patch.object(web_server, "MASTER_XLSX", mfile):
                batch1 = [
                    {"name": "old_long.jpg", "class_code": "D00", "class_name_th": "รอยแตกตามยาว", "confidence": 0.80, "low_confidence": False},
                    {"name": "old_pothole.jpg", "class_code": "D40", "class_name_th": "หลุมบ่อ", "confidence": 0.90, "low_confidence": False},
                ]
                r1 = self.client.post(
                    "/api/master/append",
                    data={"items_json": json.dumps(batch1)},
                    files=[("images", ("old_long.jpg", img_a, "image/jpeg")), ("images", ("old_pothole.jpg", img_b, "image/jpeg"))],
                )
                self.assertEqual(r1.status_code, 200)
                self.assertEqual([x["record_id"] for x in r1.json()["master"]["records"]], ["RD-001", "RD-002"])
                self.assertEqual([x["class_code"] for x in r1.json()["master"]["records"]], ["D40", "D00"])

                # Second batch must append AFTER existing rows with continuing IDs RD-003, RD-004
                batch2 = [
                    {"name": "new_trans.jpg", "class_code": "D10", "class_name_th": "รอยแตกตามขวาง", "confidence": 0.77, "low_confidence": False},
                    {"name": "new_pothole.jpg", "class_code": "D40", "class_name_th": "หลุมบ่อ", "confidence": 0.95, "low_confidence": False},
                ]
                r2 = self.client.post(
                    "/api/master/append",
                    data={"items_json": json.dumps(batch2)},
                    files=[("images", ("new_trans.jpg", img_a, "image/jpeg")), ("images", ("new_pothole.jpg", img_b, "image/jpeg"))],
                )
                self.assertEqual(r2.status_code, 200)
                recs = r2.json()["master"]["records"]
                self.assertEqual([x["record_id"] for x in recs], ["RD-001", "RD-002", "RD-003", "RD-004"])
                self.assertEqual([x["class_code"] for x in recs], ["D40", "D00", "D40", "D10"])

                # Mark RD-001 as 'ซ่อมแล้ว' -> must move to the bottom while preserving RD-001 ID
                st_res = self.client.post("/api/master/status/0", data={"repair_status": "ซ่อมแล้ว"})
                self.assertEqual(st_res.status_code, 200)
                moved = st_res.json()["records"]
                self.assertEqual([x["record_id"] for x in moved], ["RD-002", "RD-003", "RD-004", "RD-001"])
                self.assertEqual(moved[-1]["repair_status"], "ซ่อมแล้ว")
                self.assertEqual(st_res.json()["summary"]["repaired"], 1)
                self.assertEqual(st_res.json()["summary"]["pending_repair"], 3)

                # Embedded images and AutoFilter inside RoadScope_master.xlsx
                img_get = self.client.get(moved[2]["image_url"])
                self.assertEqual(img_get.status_code, 200)
                dl = self.client.get("/api/master/download")
                self.assertEqual(dl.status_code, 200)
                with zipfile.ZipFile(io.BytesIO(dl.content)) as z:
                    doc = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
                    af = doc.find("s:autoFilter", NS)
                    self.assertIsNotNone(af)
                    self.assertEqual(af.get("ref"), "A1:H5")
                    self.assertEqual(len([n for n in z.namelist() if n.startswith("xl/media/road_export_")]), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
