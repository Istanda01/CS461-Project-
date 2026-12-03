# RoadScope · ระบบจำแนกความเสียหายผิวถนน

เว็บแอปพลิเคชันสำหรับวิเคราะห์และจัดทำรายงานความเสียหายผิวถนน 4 ประเภท (`D00` รอยแตกตามยาว, `D10` รอยแตกตามขวาง, `D20` รอยแตกหนังจระเข้, `D40` หลุมบ่อ) ด้วยโมเดล **MobileNetV2 (TensorFlow / Keras)**

## โครงสร้างโปรเจกต์
- `web_server.py` — เซิร์ฟเวอร์ FastAPI และ API Endpoints
- `web/` — หน้าเว็บ (`index.html`, `styles.css`, `app.js`)
- `models/` — โมเดล TensorFlow/Keras (`road_scope_mobilenetv2.keras`), preprocessing และ `model_card.json`
- `model.py`, `predict.py`, `web_utils.py` — ตัวโหลดโมเดลและประมวลผลภาพ
- `excel_io.py` + `templates/` — ระบบนำเข้า-ส่งออกไฟล์สำรวจ `.xlsx` พร้อมฝังภาพ
- `clear_test_images/`, `test_images/` — ภาพตัวอย่างสำหรับทดสอบในหน้าเว็บ
- `start_demo.py`, `check_project.py`, `run_demo.cmd`, `setup_demo.cmd` — สคริปต์ตรวจสอบและเปิดใช้งาน

## การเปิดใช้งาน
1. (ครั้งแรกบนเครื่องใหม่) รัน `setup_demo.cmd` เพื่อติดตั้ง `.venv` ด้วย Python 3.11
2. ดับเบิลคลิก `run_demo.cmd` หรือรันใน PowerShell:
   ```powershell
   & ".\.venv\Scripts\python.exe" start_demo.py
   ```
3. เปิดเบราว์เซอร์ไปที่ `http://127.0.0.1:8501`

## การทดสอบ
```powershell
& ".\.venv\Scripts\python.exe" check_project.py
& ".\.venv\Scripts\python.exe" test_excel_workflow.py
& ".\.venv\Scripts\python.exe" test_web_fastapi.py
```
