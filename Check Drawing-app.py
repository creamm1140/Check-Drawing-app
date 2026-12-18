import io
import os
import re
import gc
import json
import time
import random
from datetime import datetime
from collections import defaultdict

import fitz  # PyMuPDF
from PIL import Image
import pandas as pd
import streamlit as st
import google.generativeai as genai

# รองรับการอ่านไฟล์ DXF แบบทางเลือก (เพิ่ม ezdxf ใน requirements.txt หากต้องการตรวจไฟล์ CAD)
try:
    import ezdxf
    EZDXF_AVAILABLE = True
except ImportError:
    EZDXF_AVAILABLE = False

# ==============================================================================
# 1. ค่าคงที่และเกณฑ์มาตรฐานกรมชลประทาน
#    - มาตรฐานรายละเอียดการเสริมเหล็กในอาคารคอนกรีต มี.ค. 2535 (standard_steel_2535.pdf)
#    - มาตรฐานการเขียนแบบ สชป.14 จาก RID-NEW-Model.pdf (4 หน้า)
# ==============================================================================
MAX_IMAGE_SIDE_PX = 3200  # คุมขนาดภาพสูงสุด กัน RAM ล้นบน Streamlit Cloud (A1/A0)

# ขนาดเหล็กมาตรฐานตาม มอก. 20 (RB/SR24) และ มอก. 24 (DB/SD30-50)
VALID_RB_SIZES = {6, 9, 12, 15, 19, 22, 25, 28, 34}
VALID_DB_SIZES = {10, 12, 16, 20, 22, 25, 28, 32}

# คำผิดที่พบบ่อยในไฟล์แม่แบบ/แบบแปลนงานชลประทาน
COMMON_CAD_TYPOS = [
    (r"\bDAIMENSIONS?\b", "DIMENSIONS"),
    (r"\bDEFROMED\b", "DEFORMED"),
    (r"\bWASTWAY\b", "WASTEWAY"),
    (r"\bWATERSTOR\b", "WATERSTOP"),
    (r"\bCONSTRIT\.?", "CONSTR. JT."),
    (r"\bCONT\.?IT\.?", "CONT. JT."),
    (r"\bEXPIT\.?", "EXP. JT."),
]

# เกร็ดมาตรฐานสำหรับแสดงสลับระหว่างรอประมวลผล
ENGINEERING_TIPS = [
    "📐 **ระยะหุ้มเหล็ก (มฐย-4-049):** ผิวในร่มไม่สัมผัสดิน/แดด/ฝน/น้ำ (พื้น/ผนัง/ตง ≥ 2 ซม., คาน ≥ 3 ซม., เสา ≥ 3.5 ซม.) | ใช้แบบหล่อแล้วสัมผัสดิน/แดด/ฝน/จมน้ำ (เหล็ก <16 มม. ≥ 4 ซม., ≥16 มม. ≥ 5 ซม.) | เทหล่อลงดินโดยตรง ≥ **7.5 ซม.** | กัดกร่อนรุนแรง +2 ซม. | อุโมงค์ในเขื่อน ≥ 13 ซม.",
    "🖊️ **ความหนาปากกา (RID-NEW-Model.pdf หน้า 3):** ป.0.50–1.00 = เหล็กเสริม/แนวลด/ขอบดิน-คอนกรีต | ป.0.50 = เส้นตัดรูป | ป.0.25–0.35 = ขอบวัตถุมองเห็น/เส้นประปิดบัง/หลักชั้นขอบเนิน | ป.0.13–0.18 = เส้นศูนย์กลาง/มิติ/เส้นชี้บอก/แนวอ้างอิง/ชั้นขอบเนิน",
    "🔤 **ขนาดตัวอักษรมาตรฐาน (RID-NEW-Model.pdf หน้า 1 & 4):** คำอธิบายทั่วไป/หมายเหตุ/มาตราส่วน/ชื่อผู้ดำเนินการ = 2.0–2.5 มม. | กรมชลประทาน/มาตราส่วนรูป/จังหวัดใต้โครงการ = อ.140 ป.0.35 (สูง 3.2 มม.) | ชื่อแบบบรรทัดล่าง = อ.140 ป.0.50 (สูง 3.2 มม.) | ชื่อรูป = อ.200 ป.0.70 (สูง 4.5 มม.) | ชื่ออาคาร = อ.240 ป.0.70 (สูง 5.0 มม.) | เลขแบบ A0–A3 = อ.240 ป.1.00 (สูง 5.8 มม.)",
    "↗️ **เส้นชี้บอก Leader Line (RID-NEW-Model.pdf หน้า 2–3):** หัวลูกศรยาว **3.00 มม.** | เส้นตรงมีลูกศรใช้ชี้วัตถุที่เป็น **เหล็กเท่านั้น** (หรือโยงข้อความระยะไกล) | เส้นตรงไม่มีลูกศรใช้ชี้เหล็กจุดกรณีต้องชี้ข้ามเหล็ก/เหล็กนอน",
    "🔩 **มาตรฐานเหล็ก/คอนกรีตใน RID-NEW-Model.pdf หน้า 3:** คอนกรีตกำลังอัดทรงกระบอก 15×30 ซม. อายุ 28 วัน ≥ **175 กก./ตร.ซม.** | เหล็กกลม **SR-24** มอก. 20-2543 | เหล็กข้ออ้อย **SD-40** มอก. 24-2548 (ตรวจเทียบให้ตรงกับรายการคำนวณโครงการ)",
    "📏 **สัญลักษณ์เหล็กเสริม (มฐย. 2535 ข้อ 5 & 19):** ชื่อรูปงอมาตรฐานเว้นอักษร **I, O, Q, Z** (คล้ายตัวเลข) | ห้ามใช้คำว่า 'ทั้งสอง / Both' ให้ใช้ **'ต่อหนึ่งผิว (E.F.)'** | บัญชีถอดเหล็กใช้เลขแบบเดิมเติม **(บ/ช)** หรือ **(RL)** นำหน้า",
    "📐 **ระยะเรียงเหล็กและขนาดหิน (มฐย-4-048):** เหล็กเสริมเอกในผนัง/พื้นเรียง ≤ 3 เท่าความหนา และ ≤ 30 ซม. | คาน ≥ 2 ชั้น ช่องว่างระหว่างชั้น ≥ 2.5 ซม. | ห่างจากท่อฝัง ≥ 1.5 เท่าขนาดหินใหญ่สุด (เบอร์ 1 = 2 ซม., เบอร์ 2 = 4 ซม., เบอร์ 3 = 8 ซม.)",
]

# โครงสร้าง Modular แยกตามเอกสารมาตรฐานที่ยืนยันได้จริง
DOMAIN_RULES = {
    "base_rid_review": """
[หมวด A: การตรวจสอบทั่วไปของแบบแปลนชลประทานและงานโยธา]
1. Title Block (มุมขวาล่าง): ดึงหมายเลขแบบ, หมายเลขแผ่น (X/Y), ชื่อโครงการ, ตำแหน่งที่ตั้ง (ตำบล/อำเภอ/จังหวัด/กม.) และชื่อหัวเรื่องของแผ่นนี้
2. ตรวจสอบคำผิดภาษาไทย (สระ/วรรณยุกต์ตกหล่น), ฟอนต์ SHX CAD เพี้ยน (เช่น GEOTEXTILE เป็น DEOTEXTILE, ตัวเลขติดกัน), ชื่อสถานที่/ถนน/เลขระวาง และศัพท์เทคนิคภาษาอังกฤษ (เช่น DIMENSIONS, DEFORMED BARS, WASTEWAY, RUBBER WATERSTOP)
3. ตรวจสอบมิติ/ระดับภายในแผ่นเดียวกัน: ระดับ Elevation, ความกว้าง/ยาว/สูง, มาตราส่วน, แรงดันน้ำ (Uplift), Factor of Safety, ความหนาคอนกรีต, Boring Log
""",
    "drafting_rid_new": """
[หมวด B: มาตรฐานการเขียนแบบ สชป.14 จาก RID-NEW-Model.pdf]
1. กรอบชื่อแบบ (Title Block) และรูปแบบสำนักงาน:
   - หัวข้อหน่วยงาน: กรมชลประทาน / สำนักงานชลประทานที่ 14 / ฝ่ายออกแบบ ส่วนวิศวกรรม / ต.วังก์พง อ.ปราณบุรี จ.ประจวบคีรีขันธ์
   - ช่องลงนามและแก้ไข: ครั้งที่ | ตำแหน่ง | รายการแก้ไข | วันที่ | ออกแบบ/เขียน/ลอก/ตรวจ/เสนอผ่าน/เห็นชอบ/อนุมัติ
   - รูปแบบหมายเลขแบบ: เช่น สชป.14-000000 หรือ สชป.14-1-xxxxxx (หากแก้ไขให้มี ก1, ก2 ต่อท้าย)
2. ขนาดตัวอักษรและปากกามาตรฐาน (อ. = ขนาดตัวอักษร, ป. = หัวปากกา มม.):
   - ทั่วไป (สูง 2.0–2.5 มม., ป.0.25): คำอธิบายทั่วไป ข้อกำหนดหมายเหตุ รายการแบบประกอบ มาตราส่วน/เส้นเทียบระยะ ชื่อผู้ดำเนินการ/หน่วยงานในกรอบแบบ
   - อ.120, ป.0.35 (สูง 2.8 มม.): บรรทัดมาตราส่วนใต้ชื่อรูป (เช่น มาตราส่วน 1:100, ทางราบ/ทางตั้ง)
   - อ.140, ป.0.35 (สูง 3.2 มม.): คำว่า "กรมชลประทาน" ในกรอบชื่อแบบ มาตราส่วนในรูปต่างๆ ชื่อจังหวัดใต้บรรทัดโครงการ
   - อ.140, ป.0.50 (สูง 3.2 มม.): ชื่อแบบบรรทัดล่างสุดในกรอบชื่อแบบ และหัวเรื่องรายการ (เช่น การเสริมเหล็ก, แปลนและรูปตัดทั่วไป, หมายเหตุ, รายการวัสดุ, แบบประกอบ)
   - อ.200, ป.0.50 (สูง 4.5 มม.): ชื่อโครงการ/จังหวัดในกรอบชื่อแบบ (หากยาวให้ลดขนาดลงได้)
   - อ.200, ป.0.70 (สูง 4.5 มม.): ชื่อรูปต่างๆ (เช่น รูปตัดตามยาว, รูปตัด ก-ก, รูปตัด ข1-ข1, แปลน, รูปขยาย 1) และหมายเลขแบบ A4
   - อ.240, ป.0.70 (สูง 5.0 มม.): ประเภทของงานหรือชื่ออาคารในกรอบชื่อแบบ (หากยาวลดได้)
   - อ.240, ป.1.00 (สูง 5.8 มม.): หมายเลขแบบกระดาษ A0–A3 (เช่น 77802 ก2)
   - ความแตกต่างความสูงไทย/อังกฤษ: เช่น อ.290 ป.1.00 อังกฤษ 6.5 มม. / ไทย 6.3 มม.; อ.240 ป.1.00 อังกฤษ 5.0 มม. / ไทย 5.8 มม.; อ.200 ป.0.70 สูง 4.5 มม.; อ.175 ป.0.50 สูง 4.0 มม.; อ.140 ป.0.35 สูง 3.2 มม.; อ.120 ป.0.35 สูง 2.8 มม.; อ.100 ป.0.25 สูง 2.5 มม.
3. น้ำหนักเส้นและความหมายของเส้น:
   - ป.0.50 ถึง 1.00: เหล็กเสริมคอนกรีต / แนวลด / ขอบเขตระหว่างดินกับคอนกรีต
   - ป.0.50: การตัดรูป (Cutting plane พร้อมลูกศรและตัวอักษร)
   - ป.0.25 ถึง 0.35: รูปร่างอาคาร/ขอบเขตวัตถุที่มองเห็น, วัตถุที่ถูกปิดบัง (เส้นประ), เส้นย่อรูประยะสั้น, เส้นหลักของเส้นชั้นขอบเนิน
   - ป.0.13 ถึง 0.18: เส้นศูนย์กลาง, เส้นมิติและเส้นฉาย, เส้นชี้บอก, แนวที่อ้างอิง, เส้นย่อรูประยะยาว, เส้นชั้นขอบเนิน, ส่วนข้างเคียง/แนวการเคลื่อนที่, ความโค้งช่องเปิด (สี่เหลี่ยม/วงกลมกากบาท)
4. เส้นชี้บอก (Leader Line) และการบอกระดับ:
   - ความยาวหัวลูกศรเส้นชี้บอกมาตรฐาน = 3.00 มม.
   - เส้นชี้นำเส้นตรงมีลูกศร: ใช้บอกวัตถุที่เป็น "เหล็กเท่านั้น" หรือใช้โยงอธิบายเมื่อข้อความอยู่ไกลจากจุดชี้
   - เส้นชี้นำเส้นตรงไม่มีลูกศร: ใช้ชี้เหล็กจุดเมื่อจำเป็นต้องชี้ข้ามเหล็กหรือเหล็กนอน
   - การบอกระดับในแปลน: ใช้เส้นขมวดหมายถึงทั่วทั้งบริเวณระดับเท่ากัน (ระบุ "เส้นตรงไม่ควรใช้")
   - แยกรูปแบบสัญลักษณ์: ระดับน้ำ vs ระดับรูปด้าน/รูปตัด vs ระดับผิวฝ้าเพดาน
5. สัญลักษณ์แผนที่ พิกัด และอาคารชลประทาน:
   - แผนที่สังเขปแสดงที่ตั้ง (1:50,000) ต้องมี Bar Scale (0, 500, 1,000, 2,000, 3,000, 4,000 ม.)
   - ควรมีลูกศรทิศเหนือ (น.), เส้นกริดพิกัด UTM (mN., mE.), หลัก กม. (วงนอก 3.2 มม. วงใน 2 มม.) / หลัก 500 ม. (3.2 มม.), เส้นตลิ่งซ้าย/ขวา, หมุด ชป.
   - สัญลักษณ์อาคารชลประทาน: ปตร./ทรบ. (ปาก/กลาง/ปลายคลอง), ท่อลอดคลอง/ถนน/ถนนลัดน้ำ, ท่อส่งน้ำเข้านา, สะพานน้ำ/สะพาน, อาคารทดน้ำ, อาคารรับน้ำเข้า, อาคารทิ้งน้ำ (WASTEWAY), ท่อเชื่อม, รางเท/รางเทข้ามคลอง, น้ำตก
   - สัญลักษณ์หน้าตัดวัสดุ (ดิน, หิน, คอนกรีต) และสัญลักษณ์หินเรียง/หินเรียงยาแนว/หินทิ้ง/หินก่อ (ตัวอักษรสูง 3.2 มม.)
   - มาตราส่วนเส้นเทียบระยะมาตรฐาน (Bar Scale): 1:10, 1:20, 1:25, 1:30, 1:40, 1:50, 1:75, 1:100, 1:125, 1:150, 1:200, 1:250, 1:300, 1:400, 1:500, 1:750, 1:1,000, 1:2,000, 1:4,000, 1:50,000
6. อักษรย่อมาตรฐานใน RID-NEW-Model.pdf:
   - ระดับน้ำ: ร.ท.ก., ร.น.ก., ร.น.ส., ร.น.น., ร.น.ต. | หน่วย: M/S, CMS | ค.ส.ล., ค.อ.ร.
   - งานดิน/บดอัด: S.P.C.T., M.P.C.T. (Modified Proctor)
   - รอยต่อคอนกรีต: CONSTR. JT. (ก่อสร้าง), CONT. JT. (หดตัว), EXP. JT. (ขยายตัว)
   - เชิงหมายเหตุทั่วไปใน RID-NEW-Model.pdf: คอนกรีต fc' ≥ 175 กก./ตร.ซม. (ทรงกระบอก 15×30 ซม. อายุ 28 วัน), เหล็กกลม SR-24 (มอก. 20-2543), เหล็กข้ออ้อย SD-40 (มอก. 24-2548) — ตรวจความสอดคล้องกับรายการคำนวณและแบบประกอบ
""",
    "rebar_2535": """
[หมวด C: มาตรฐานรายละเอียดการเสริมเหล็กในอาคารคอนกรีต กรมชลประทาน มี.ค. 2535]
1. ชนิดและขนาดเหล็กมาตรฐาน:
   - เหล็กเส้นกลม RB (SR24, fy=2,400 กก./ซม.²): ขนาด 6, 9, 12, 15, 19, 22, 25, 28, 34 มม.
   - เหล็กข้ออ้อย DB (SD30/40/50, fy=3,000/4,000/5,000 กก./ซม.²): ขนาด 10, 12, 16, 20, 22, 25, 28, 32 มม.
   หากพบขนาดผิดปกติ (เช่น RB10, RB16, DB14, DB19) ให้แจ้งตรวจสอบคำผิด/ฟอนต์เพี้ยน
2. สัญลักษณ์และการเขียนแบบเหล็กเสริม (ข้อ 2–7, 19–20):
   - รูปแบบเต็ม: QQ-mmZZI @ 0.00 (ขนาด มม., ระยะเรียงหน่วยเมตรทศนิยม 2 ตำแหน่ง C to C)
   - โดยทั่วไปไม่เขียน RB19/DB25 บนเส้นเหล็กโดยตรง ให้บอกชั้นคุณภาพในหมายเหตุ
   - ชื่อรูปเหล็กงอมาตรฐาน: อักษรอังกฤษตัวใหญ่ 1–2 ตัว โดย **เว้น I, O, Q, Z** (คล้ายตัวเลข)
   - ของอปลายมาตรฐาน: A=เข้าในปลายเดียว, B=เข้าในสองปลาย, C=ออกนอกปลายเดียว, D=ออกนอกสองปลาย; รูปพิเศษเริ่ม EE–EY, FE–FY
   - ห้ามใช้คำว่า 'ทั้งสอง' หรือ 'Both' ให้ใช้ **'ต่อหนึ่งผิว (E.F.)'**
   - อักษรย่อตำแหน่งเหล็ก: แปลน = T.F., B.F., E.F., E.W. | รูปตั้ง/ตัด = N.F., F.F., E.F. | หลายชั้น = T.L., B.L., I.L., O.L., M.L., E.L.
   - Leader line: 1 เส้น = 1 หัวลูกศร ต่อ 1 จำนวนเหล็กเท่านั้น (ห้ามแตกหลายหัวลูกศรรวมจำนวนเดียว)
   - แสดงเหล็กอย่างน้อย 2 ด้าน บอกจำนวนครั้งเดียวในรูปหลัก ห้ามซ้อนเหล็กทั้งที่รูปตัดและ background พร้อมกัน
   - ปลายเหล็ก: วงกลมโปร่ง = งอออกห่างผู้ดู | วงกลมทึบ = งอเข้าหาผู้ดู | บัญชีถอดเหล็กเติม '(บ/ช)' หรือ '(RL)' หน้าเลขแบบเดิม
3. การดัดงอและคลาดเคลื่อนที่ยอมได้ (ข้อ 8, 11, 12):
   - ดัดเย็นเท่านั้น ห้ามดัดเหล็กที่ปลายข้างหนึ่งโผล่จากคอนกรีตแข็งตัวแล้ว
   - Pin Diameter มาตรฐาน: RB9=4.5, DB10=5.0, 12=6.0, 15/16=8.0, 19/20=12.0, 22=13.0, 25=15.0, 28=22.0, DB32=26.0, RB34=28.0 ซม. | ปลอก/ลูกตั้ง RB6/9/12/15 = 3.6/3.6/4.8/6.0 ซม. (รัศมีใหญ่กว่ามาตรฐานระบุ 'R')
   - คลาดเคลื่อน: ความยาวเหล็กตรง/งอขอ ±2.50 ซม., สูงเหล็กดัด +0.00/-1.25 ซม., ลูกตั้ง/ปลอก ±1.25 ซม.
4. ระยะน้อยที่สุดระหว่างเหล็กเสริม C to C (มฐย-4-048):
   - หินเบอร์ 1 (max 2 ซม.), เบอร์ 2 (max 4 ซม.), เบอร์ 3 (max 8 ซม.)
   - หินเบอร์ 1 ขนานแนวนอน: 9–12 มม. ≥4.0, 15–16 มม. ≥4.5, 19–22 มม. ≥5.0, 25 มม. ≥5.5, 28 มม. ≥6.0, DB32 ≥6.5, RB34 ≥7.0 ซม.
   - เหล็กเอกผนัง/พื้น: ระยะเรียง ≤ 3 เท่าความหนา และ ≤ 30 ซม. | คาน ≥2 ชั้น: เว้นชั้น ≥2.5 ซม. | ห่างท่อฝัง ≥1.5 เท่าขนาดหินใหญ่สุด
5. ความหนาคอนกรีตหุ้มเหล็ก Clear Cover (มฐย-4-049 วัดจากผิวปลอก/ลูกตั้ง):
   - ในร่มไม่สัมผัสดิน/แดด/ฝน/น้ำ: พื้น/ผนัง/ตง ≥ 2.0, คาน ≥ 3.0, เสา ≥ 3.5 ซม.
   - ใช้แบบหล่อ ถอดแล้วสัมผัสดิน/แดด/ฝน/จมน้ำ: เหล็ก <16 มม. ≥ 4.0, ≥16 มม. ≥ 5.0 ซม.
   - เทหล่อลงดินโดยตรง ≥ 7.5 ซม. | กัดกร่อนรุนแรง +2.0 ซม. | อุโมงค์ในเขื่อน ≥ 13.0 ซม.
6. ระยะฝัง (E) และต่อทาบ (S) (มฐย-4-057 ถึง 4-058 สำหรับ SR24 งอขอ):
   - เหล็กบน = คอนกรีตหล่อใต้เหล็ก > 30 ซม. | เลี่ยงต่อทาบจุดแรงดึงสูงสุดและสลับแนวต่อทาบ
   - ค่า S ที่ยืนยันได้ (เหล็กบน/เหล็กอื่น/แรงอัด ซม.):
     * fc'=140 SR24: RB6=30/30/30, RB9=40/40/35, RB12=55/55/50, RB15=70/70/65
     * fc'=175 SR24: RB6=30/30/30, RB9=40/40/35, RB12=55/55/50, RB15=70/70/65, RB28/RB34 = เชื่อม
   - กรณี SD30 (มฐย-4-059/4-060) หรือ SD40/SDM ให้แจ้งเป็นข้อสังเกตเทียบรายการคำนวณ ห้ามเดาตัวเลข
"""
}

def build_system_prompt(scope_mode: str, steel_mode: str) -> str:
    """ประกอบ System Prompt ตามหมวดมาตรฐานและเกณฑ์เหล็ก/มอก. ที่เลือก"""
    selected = [DOMAIN_RULES["base_rid_review"]]
    if scope_mode in ("อัตโนมัติ (ตรวจทุกหมวด)", "มาตรฐานการเขียนแบบ (RID-NEW / สชป.14)"):
        selected.append(DOMAIN_RULES["drafting_rid_new"])
    if scope_mode in ("อัตโนมัติ (ตรวจทุกหมวด)", "งานเสริมเหล็ก ค.ส.ล. / อาคารชลศาสตร์"):
        selected.append(DOMAIN_RULES["rebar_2535"])

    if "2543" in steel_mode:
        steel_note = (
            "อ้างอิงหมายเหตุทั่วไปตาม RID-NEW: เหล็กกลม SR-24 (มอก. 20-2543) และเหล็กข้ออ้อย SD-40 (มอก. 24-2548) "
            "หากพบ มอก. ฉบับเก่ากว่า (เช่น 2527) หรือ SD30 ให้แจ้งเตือนเป็นข้อสังเกตให้ตรวจสอบให้ตรงรายการคำนวณ "
            "และห้ามฟันธงระยะทาบ SD40 จากตาราง SR24 ปี 2535"
        )
    elif "2535" in steel_mode:
        steel_note = "ตรวจสอบรายละเอียดการเสริมเหล็กและ มอก. เทียบตามมาตรฐานกรมชลประทาน พ.ศ. 2535 (WSD: SR24/SD30 มอก. 20/24-2527) โดยเคร่งครัด"
    else:
        steel_note = (
            "แบบอาจใช้มาตรฐานรุ่นใหม่ (SD40 / SDM / มอก. ฉบับปรับปรุง) ให้แจ้งข้อสังเกตเพื่อตรวจสอบรายการคำนวณ "
            "ห้ามฟันธงผิดเพียงเพราะต่างจาก มอก. ปี 2527 หรือ SD30 ปี 2535"
        )

    return f"""คุณคือวิศวกรชลประทาน วิศวกรโยธาอาวุโส และผู้ตรวจทานแบบแปลนมืออาชีพของกรมชลประทาน
ภารกิจ: ตรวจสอบแบบแปลนวิศวกรรมที่แนบมาอย่างละเอียด รอบคอบ และไม่อุปโลกน์ข้อผิดพลาดที่ไม่ปรากฏจริงบนแบบ

หมายเหตุเกณฑ์เหล็กและ มอก.: {steel_note}

{chr(10).join(selected)}

ขั้นตอนการตรวจสอบ:
1. ดึงข้อมูลจากกรอบชื่อแบบ (Title Block มุมขวาล่าง) และหมายเลขแบบมุมบนซ้าย (หากแนบภาพซูมมา ให้อ่านเทียบจากภาพซูมเป็นหลัก)
2. ตรวจสอบข้อผิดพลาด 4 ด้าน (ภาษาไทยทางการวิศวกรรม อ้างอิงข้อ/ตารางมาตรฐานเมื่อเกี่ยวข้อง):
   - Typo: คำผิดภาษาไทย ฟอนต์ SHX CAD เพี้ยน ชื่อสถานที่/ถนน/เลขระวาง ศัพท์เทคนิคอังกฤษ (เช่น DAIMENSIONS, DEFROMED, WASTWAY, WATERSTOR)
   - Engineering: ระดับ Elevation, มิติความกว้าง/ยาว/สูงไม่สอดคล้องในแผ่น, แรงดันน้ำ (Uplift), F.S., Boring Log, กำลังคอนกรีต (เทียบ ≥175 กก./ตร.ซม.), มอก. เหล็ก, Covering, ระยะเรียง/ช่องว่าง/ระยะทาบเหล็ก
   - DraftingStandard: ข้อบกพร่องตาม RID-NEW (Title Block หน่วยงาน/ช่องลงนาม/รูปแบบ สชป.14, ความสูง/ลำดับชั้นตัวอักษร อ./ป., ความหนาเส้น/สัญลักษณ์ตัดรูป, Leader line หัวลูกศร 3 มม. และใช้ลูกศรเฉพาะเหล็ก/โยงไกล, การบอกระดับในแปลนใช้เส้นขมวด, Bar Scale/Location Map 1:50,000/ทิศเหนือ/UTM, อักษรย่อ S.P.C.T./M.P.C.T./CONSTR. JT./CONT. JT./EXP. JT.) และ มฐย. เสริมเหล็ก 2535 (เว้น I/O/Q/Z, ใช้ E.F. แทน Both/ทั้งสอง, 1 Leader = 1 จำนวน)
   - Observation: ข้อควรระวังในการก่อสร้าง ข้อกำหนดวัสดุ หรือรายการที่ควรเทียบรายการคำนวณ
3. สกัดข้อมูลสำคัญเพื่อนำไปตรวจข้ามแผ่นในขั้นตอนถัดไป (ใส่เฉพาะค่าที่อ่านได้จริงบนแผ่นนี้ หากไม่พบใส่ null หรือ [])

ตอบกลับเป็น JSON ภาษาไทยเท่านั้น โครงสร้างดังนี้:
{{
  "project_name": "ชื่อโครงการหลักจาก Title Block (หากไม่พบใส่ null)",
  "location_info": "ตำบล อำเภอ จังหวัด (หากไม่พบใส่ null)",
  "drawing_number": "หมายเลขแบบมุมขวาล่าง เช่น สชป.14-1-004781",
  "top_left_drawing_number": "หมายเลขแบบมุมบนซ้าย (หากไม่พบใส่ null)",
  "sheet_number": "แผ่นที่ X/Y (หากไม่พบใส่ null)",
  "sheet_title": "ชื่อแบบ/หัวเรื่องของหน้านี้ เช่น แปลนและรูปตัดทั่วไป",
  "standard_checks": {{
    "concrete_fc": "กำลังอัดคอนกรีต เช่น 175 กก./ตร.ซม. หรือ null",
    "steel_grade": "ชั้นคุณภาพเหล็ก เช่น SR-24, SD-40 หรือ null",
    "tis_refs": ["เช่น มอก. 20-2543", "มอก. 24-2548"],
    "has_north_arrow": true,
    "has_bar_scale": true,
    "has_flow_arrow": true
  }},
  "key_elevations": [
    {{"label": "ชื่อจุด/ระดับสั้นๆ เช่น ระดับทำนบดิน", "value": "+18.000", "numeric": 18.0}}
  ],
  "referenced_drawings": ["หมายเลขแบบที่แผ่นนี้อ้างถึง"],
  "issues": [
    {{
      "type": "Typo | Engineering | DraftingStandard | Observation",
      "severity": "High | Medium | Low",
      "standard_ref": "เช่น RID-NEW หน้า 3 | มฐย-4-049 | ข้อ 19 ฌ. | คำผิด",
      "error_keyword": "เฉพาะคำผิด ตัวเลข หรือข้อความสั้นๆ 1-4 คำที่ปรากฏเป๊ะๆ บนแบบ",
      "description": "คำอธิบายภาษาไทย ระบุจุดผิด เหตุผลทางวิศวกรรม/มาตรฐาน และแนวทางแก้ไข",
      "box_2d": [ymin, xmin, ymax, xmax]
    }}
  ],
  "summary": "สรุปผลการตรวจสอบหน้านี้สั้นกระชับเป็นภาษาไทย"
}}

กฎพิกัด box_2d:
- สเกล 0 ถึง 1000 เทียบกับภาพที่ 1 (ภาพเต็มแผ่น) เท่านั้น (ymin: บน, xmin: ซ้าย, ymax: ล่าง, xmax: ขวา)
- หากเป็นข้อสังเกตภาพรวมให้ใส่ [0, 0, 0, 0]
"""

# ==============================================================================
# 2. Streamlit UI Config & Session State
# ==============================================================================
st.set_page_config(page_title="ระบบผู้ช่วยตรวจแบบวิศวกรรมชลประทาน (AI v2.1)", layout="wide")
st.title("ระบบผู้ช่วยตรวจแบบ: วิศวกรรมชลประทานและโยธา (AI v2.1)")
st.caption("ผสานเกณฑ์มาตรฐานการเขียนแบบ สชป.14 (RID-NEW-Model.pdf), มฐย. เสริมเหล็ก (มี.ค. 2535) และระบบตรวจข้ามแผ่น")

if "review_results" not in st.session_state:
    st.session_state.review_results = {}
if "current_file_id" not in st.session_state:
    st.session_state.current_file_id = None

@st.cache_resource
def init_genai():
    try:
        genai.configure(api_key=st.secrets["GEMINI_API_KEY"])
        return True
    except Exception as e:
        st.error(f"❌ เกิดข้อผิดพลาดในการตั้งค่า API Key: {e}")
        return False

api_ready = init_genai()

@st.cache_data(ttl=1800)
def get_valid_vision_models():
    """สแกนหารายชื่อโมเดล Vision ที่บัญชีใช้งานได้จริงแบบ Dynamic"""
    invalid_keywords = ["tts", "audio", "embed", "imagen", "realtime", "aqa", "robotics"]
    valid_models = []
    try:
        for m in genai.list_models():
            if "generateContent" in m.supported_generation_methods:
                name = m.name.replace("models/", "")
                if not any(k in name.lower() for k in invalid_keywords):
                    valid_models.append(name)

        priority = [
            "gemini-2.5-pro",
            "gemini-2.5-flash",
            "gemini-2.0-flash",
            "gemini-2.5-flash-lite",
        ]
        ordered = [m for m in priority if m in valid_models]
        for m in valid_models:
            if m not in ordered:
                ordered.append(m)
        return ordered if ordered else ["gemini-2.5-flash", "gemini-2.0-flash"]
    except Exception:
        return ["gemini-2.5-flash", "gemini-2.0-flash"]

# ==============================================================================
# 3. Helper Functions: Image Render, Crops, Vector Hints, DXF & Heuristic Audit
# ==============================================================================
def render_page_image_safe(page, dpi=200, max_side=MAX_IMAGE_SIDE_PX):
    rect = page.rect
    scale = dpi / 72.0
    max_dim = max(rect.width * scale, rect.height * scale)
    if max_dim > max_side:
        scale *= max_side / max_dim
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
    del pix
    return img

def crop_key_corners(img: Image.Image):
    w, h = img.size
    title_block = img.crop((int(w * 0.56), int(h * 0.70), w, h))
    top_left = img.crop((0, 0, int(w * 0.26), int(h * 0.14))).rotate(180, expand=True)
    return title_block, top_left

def scan_text_heuristics(clean_text: str, steel_mode: str) -> list:
    """ตรวจ Pattern ผิดปกติบนข้อความ (ใช้ร่วมกันทั้ง PDF Text Layer และ DXF)"""
    auto_warnings = []
    if not clean_text:
        return auto_warnings

    for m in re.finditer(r"\bRB\s*-?\s*(\d{1,2})\b", clean_text, re.IGNORECASE):
        if int(m.group(1)) not in VALID_RB_SIZES:
            auto_warnings.append(f"พบ '{m.group(0)}' ไม่อยู่ในขนาดมาตรฐาน RB (6,9,12,15,19,22,25,28,34 มม.)")
    for m in re.finditer(r"\bDB\s*-?\s*(\d{1,2})\b", clean_text, re.IGNORECASE):
        if int(m.group(1)) not in VALID_DB_SIZES:
            auto_warnings.append(f"พบ '{m.group(0)}' ไม่อยู่ในขนาดมาตรฐาน DB (10,12,16,20,22,25,28,32 มม.)")

    for m in re.finditer(r"\b\d+\s*-\s*\d{1,2}\s*([IOQZ])\d*\s*@", clean_text):
        auto_warnings.append(f"พบสัญลักษณ์เหล็ก '{m.group(0)}' ใช้อักษร '{m.group(1)}' ซึ่ง มฐย. 2535 ให้เว้นไว้")

    if re.search(r"ทั้งสองผิว|both\s+faces?", clean_text, re.IGNORECASE):
        auto_warnings.append("พบคำว่า 'ทั้งสองผิว/Both Face' — มฐย. 2535 ข้อ 19 ฌ. ให้ใช้ 'ต่อหนึ่งผิว (E.F.)'")

    for pattern, correct in COMMON_CAD_TYPOS:
        m = re.search(pattern, clean_text, re.IGNORECASE)
        if m:
            auto_warnings.append(f"พบคำที่อาจสะกดผิด '{m.group(0)}' (ที่ถูกต้องควรเป็น '{correct}')")

    if "2543" in steel_mode:
        if re.search(r"มอก\.?\s*20\s*-\s*2527", clean_text):
            auto_warnings.append("พบ 'มอก. 20-2527' — เกณฑ์ RID-NEW ระบุ มอก. 20-2543 (SR-24) กรุณาตรวจสอบให้ตรงรายการคำนวณ")
        if re.search(r"มอก\.?\s*24\s*-\s*2527", clean_text):
            auto_warnings.append("พบ 'มอก. 24-2527' — เกณฑ์ RID-NEW ระบุ มอก. 24-2548 (SD-40) กรุณาตรวจสอบให้ตรงรายการคำนวณ")
    elif "2535" in steel_mode:
        if re.search(r"มอก\.?\s*(?:20-2543|24-2548)", clean_text):
            auto_warnings.append("พบ มอก. ฉบับ 2543/2548 ขณะเลือกโหมดเข้มงวด RID 2535 (มอก. 20/24-2527) กรุณายืนยันเกณฑ์")

    for m in re.finditer(r"(\d{2,3})\s*กก\.?\s*/\s*(?:ตร\.?\s*ซม|ซม\.?\s*[2²])", clean_text):
        fc_val = int(m.group(1))
        if 80 <= fc_val < 175:
            auto_warnings.append(f"พบกำลังอัดคอนกรีต '{m.group(0)}' ต่ำกว่า 175 กก./ตร.ซม. ในหมายเหตุ RID-NEW (ยืนยันว่าเป็นคอนกรีตหยาบ/Lean หรือไม่)")

    if re.search(r"ลชป\.?\s*14", clean_text):
        auto_warnings.append("พบ 'ลชป.14' — อาจเป็นฟอนต์เพี้ยน/พิมพ์ผิดจาก 'สชป.14'")

    return list(dict.fromkeys(auto_warnings))[:15]

def extract_pdf_text_and_heuristics(page, steel_mode: str):
    try:
        raw_text = page.get_text("text") or ""
    except Exception:
        raw_text = ""
    clean_text = re.sub(r"\s+", " ", raw_text).strip()
    hints = clean_text[:6000]
    auto_warnings = scan_text_heuristics(clean_text, steel_mode)
    return hints, auto_warnings

def inspect_dxf_bytes(dxf_bytes: bytes, steel_mode: str):
    """ตรวจโครงสร้างไฟล์ .dxf (Layer / TextStyle / DimStyle / ByLayer / ข้อความจริง)"""
    if not EZDXF_AVAILABLE:
        return None, "ยังไม่ได้ติดตั้งแพ็กเกจ ezdxf (เพิ่ม `ezdxf` ใน requirements.txt เพื่อเปิดใช้การตรวจ .dxf)"

    try:
        decoded = dxf_bytes.decode("utf-8")
    except UnicodeDecodeError:
        decoded = dxf_bytes.decode("cp874", errors="replace")

    try:
        dxf_doc = ezdxf.read(io.StringIO(decoded))
    except Exception as e:
        return None, f"ไม่สามารถอ่านไฟล์ DXF ได้: {e}"

    layers = []
    for layer in dxf_doc.layers:
        lw = layer.dxf.lineweight if layer.dxf.hasattr("lineweight") else -1
        layers.append({
            "Layer": layer.dxf.name,
            "Color (ACI)": layer.dxf.color,
            "Linetype": layer.dxf.linetype,
            "Lineweight (mm)": f"{lw/100:.2f}" if lw >= 0 else "Default",
        })

    styles = []
    for st_obj in dxf_doc.styles:
        styles.append({
            "TextStyle": st_obj.dxf.name,
            "Font": getattr(st_obj.dxf, "font", ""),
            "BigFont": getattr(st_obj.dxf, "bigfont", ""),
            "Height": getattr(st_obj.dxf, "height", 0.0),
        })

    msp = dxf_doc.modelspace()
    non_bylayer_color = non_bylayer_lw = non_bylayer_lt = entity_count = 0
    all_texts = []

    for ent in msp:
        entity_count += 1
        if ent.dxf.hasattr("color") and ent.dxf.color not in (256, 0):
            non_bylayer_color += 1
        if ent.dxf.hasattr("lineweight") and ent.dxf.lineweight not in (-1, -2):
            non_bylayer_lw += 1
        if ent.dxf.hasattr("linetype") and str(ent.dxf.linetype).upper() not in ("BYLAYER", "BYBLOCK"):
            non_bylayer_lt += 1

        etype = ent.dxftype()
        if etype == "TEXT":
            all_texts.append(ent.dxf.text)
        elif etype == "MTEXT":
            try:
                all_texts.append(ent.plain_text())
            except Exception:
                all_texts.append(ent.text)
        elif etype == "INSERT":
            for att in ent.attribs:
                all_texts.append(att.dxf.text)

    combined_text = re.sub(r"\s+", " ", " ".join(all_texts)).strip()
    summary = {
        "dxf_version": dxf_doc.dxfversion,
        "entity_count": entity_count,
        "non_bylayer_color": non_bylayer_color,
        "non_bylayer_lw": non_bylayer_lw,
        "non_bylayer_lt": non_bylayer_lt,
        "layers_df": pd.DataFrame(layers),
        "styles_df": pd.DataFrame(styles),
        "dimstyles": [d.dxf.name for d in dxf_doc.dimstyles],
        "text_warnings": scan_text_heuristics(combined_text, steel_mode),
    }
    return summary, None

def clean_json_response(text: str):
    if not text:
        return None
    cleaned = re.sub(r"```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"```\s*", "", cleaned).strip()

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(cleaned):
        if ch in "{[":
            try:
                obj, _ = decoder.raw_decode(cleaned[idx:])
                if isinstance(obj, list) and obj and isinstance(obj[0], dict):
                    obj = obj[0]
                if isinstance(obj, dict):
                    issues = obj.get("issues", [])
                    if isinstance(issues, dict):
                        obj["issues"] = [issues]
                    elif not isinstance(issues, list):
                        obj["issues"] = []
                    return obj
            except json.JSONDecodeError:
                continue
    return None

def call_gemini_with_fallback(
    full_img: Image.Image,
    system_prompt: str,
    models_to_try: list,
    title_crop=None,
    top_left_crop=None,
    vector_text_hint="",
    heuristic_warnings=None,
):
    content_parts = [
        "กรุณาตรวจสอบแบบแปลนวิศวกรรมต่อไปนี้ตามเกณฑ์ที่กำหนด และตอบกลับเป็น JSON ภาษาไทยเท่านั้น",
        "ภาพที่ 1: ภาพเต็มแผ่น (ใช้อ้างอิงพิกัด box_2d 0–1000 จากภาพนี้เท่านั้น):",
        full_img,
    ]
    if title_crop is not None:
        content_parts.extend([
            "ภาพที่ 2: ภาพซูมมุมขวาล่าง (Title Block) ใช้อ่านชื่อโครงการ ที่ตั้ง และเลขแบบ:",
            title_crop,
        ])
    if top_left_crop is not None:
        content_parts.extend([
            "ภาพที่ 3: ภาพซูมมุมบนซ้าย (หมุนกลับ 180 องศา) เผื่ออ่านหมายเลขแบบมุมบนซ้าย:",
            top_left_crop,
        ])
    if vector_text_hint:
        content_parts.append(
            f"ข้อความจาก Vector Text Layer ของ PDF (อาจสลับตำแหน่ง/เพี้ยนจากฟอนต์ SHX ให้ตรวจเทียบกับภาพจริง):\n{vector_text_hint}"
        )
    if heuristic_warnings:
        content_parts.append(
            "ข้อสงสัยเบื้องต้นจากสคริปต์ตรวจข้อความอัตโนมัติ (ยืนยันกับภาพจริงก่อนแจ้งเป็นข้อผิดพลาด):\n- "
            + "\n- ".join(heuristic_warnings)
        )

    gen_config = genai.GenerationConfig(
        response_mime_type="application/json",
        temperature=0.0,
        top_k=1,
        top_p=0.1,
    )

    last_error = None
    for model_name in models_to_try:
        model = genai.GenerativeModel(model_name=model_name, system_instruction=system_prompt)
        for attempt in range(2):
            try:
                resp = model.generate_content(content_parts, generation_config=gen_config)
                return resp.text, model_name
            except Exception as e:
                err_str = str(e)
                last_error = f"{model_name}: {err_str}"
                if any(k in err_str for k in ["404", "not found", "400", "429", "Quota"]):
                    break
                if ("500" in err_str or "503" in err_str or "Internal" in err_str) and attempt == 0:
                    time.sleep(3)
                    continue
                break
    raise Exception(f"ไม่สามารถประมวลผลได้ในขณะนี้: {last_error}")

# ==============================================================================
# 4. Cross-Sheet Consistency Checker (Pass 2)
# ==============================================================================
def sort_result_items(results_dict: dict):
    return sorted(
        results_dict.items(),
        key=lambda kv: int(kv[0].split("_page_")[-1]) if "_page_" in kv[0] else 0,
    )

def normalize_label(label: str) -> str:
    s = re.sub(r"\s+", "", str(label or "").strip().lower())
    return s.replace(".", "").replace(":", "").replace("-", "")

def normalize_dwg_no(dwg: str) -> str:
    return re.sub(r"\s+", "", str(dwg or "").strip().upper())

def run_cross_sheet_checks(results_dict: dict) -> list:
    findings = []
    if not results_dict:
        return findings

    elev_map = defaultdict(list)
    fc_map = defaultdict(list)
    steel_map = defaultdict(list)
    known_dwg_nos = set()
    ref_list = []
    sheet_totals = defaultdict(list)

    for page_key, data in sort_result_items(results_dict):
        if not isinstance(data, dict):
            continue
        p_idx = int(page_key.split("_page_")[-1]) + 1 if "_page_" in page_key else 0
        dwg_no = str(data.get("drawing_number") or "").strip()
        tl_no = str(data.get("top_left_drawing_number") or "").strip()
        sheet_no = str(data.get("sheet_number") or f"หน้า {p_idx}").strip()
        tag = f"หน้า PDF {p_idx} ({sheet_no})"

        if dwg_no and dwg_no.lower() != "null":
            known_dwg_nos.add(normalize_dwg_no(dwg_no))
        if tl_no and tl_no.lower() != "null" and dwg_no and dwg_no.lower() != "null":
            if normalize_dwg_no(tl_no) != normalize_dwg_no(dwg_no):
                findings.append({
                    "ประเภท": "เลขแบบบน-ล่างไม่ตรงกัน",
                    "ความสำคัญ": "High",
                    "แผ่นที่เกี่ยวข้อง": tag,
                    "รายละเอียด": f"มุมขวาล่าง '{dwg_no}' แต่บนซ้ายอ่านได้ '{tl_no}'",
                })

        m_sh = re.search(r"(\d+)\s*/\s*(\d+)", sheet_no)
        if m_sh:
            sheet_totals[int(m_sh.group(2))].append((int(m_sh.group(1)), p_idx))

        for item in (data.get("key_elevations") or []):
            if not isinstance(item, dict):
                continue
            lbl = str(item.get("label") or "").strip()
            val = str(item.get("value") or "").strip()
            num = item.get("numeric")
            if num is None:
                m_num = re.search(r"[-+]?\d+(?:\.\d+)?", val.replace(",", ""))
                num = float(m_num.group(0)) if m_num else None
            if lbl and num is not None:
                try:
                    elev_map[normalize_label(lbl)].append((tag, lbl, float(num), val))
                except (ValueError, TypeError):
                    pass

        sc = data.get("standard_checks") or {}
        if isinstance(sc, dict):
            fc = str(sc.get("concrete_fc") or "").strip()
            sg = str(sc.get("steel_grade") or "").strip()
            if fc and fc.lower() != "null":
                fc_nums = re.findall(r"\d{2,3}", fc)
                if fc_nums:
                    fc_map[fc_nums[0]].append(tag)
            if sg and sg.lower() != "null":
                for tok in re.findall(r"(?:SR\s*-?\s*24|SD\s*-?\s*30|SD\s*-?\s*40|SD\s*-?\s*50)", sg.upper()):
                    steel_map[re.sub(r"[\s-]+", "", tok)].append(tag)

        for ref in (data.get("referenced_drawings") or []):
            ref_s = str(ref or "").strip()
            if ref_s and ref_s.lower() != "null":
                ref_list.append((tag, ref_s))

    if len(sheet_totals) > 1:
        s_str = ", ".join(f"รวม {tot} แผ่น ({len(v)} รายการ)" for tot, v in sheet_totals.items())
        findings.append({
            "ประเภท": "จำนวนแผ่นรวมไม่ตรงกัน",
            "ความสำคัญ": "Medium",
            "แผ่นที่เกี่ยวข้อง": "หลายแผ่น",
            "รายละเอียด": f"พบตัวเลขจำนวนแผ่นรวมหลายค่า: {s_str}",
        })
    elif len(sheet_totals) == 1:
        total_y, entries = next(iter(sheet_totals.items()))
        seen_x = {x for x, _ in entries}
        missing = [x for x in range(1, total_y + 1) if x not in seen_x]
        if missing and len(results_dict) == total_y:
            findings.append({
                "ประเภท": "เลขแผ่นขาดหรือซ้ำ",
                "ความสำคัญ": "Medium",
                "แผ่นที่เกี่ยวข้อง": "ทั้งชุด",
                "รายละเอียด": f"ไม่พบแผ่นที่: {missing} จากทั้งหมด {total_y} แผ่น",
            })

    for _, items in elev_map.items():
        nums = [x[2] for x in items]
        if len(items) >= 2 and (max(nums) - min(nums) > 0.005):
            detail = " | ".join(f"{t}: {lbl} = {val}" for t, lbl, _, val in items)
            findings.append({
                "ประเภท": "ระดับ Elevation ข้ามแผ่นไม่ตรงกัน",
                "ความสำคัญ": "High",
                "แผ่นที่เกี่ยวข้อง": ", ".join(dict.fromkeys(x[0] for x in items)),
                "รายละเอียด": detail,
            })

    if len(fc_map) >= 2:
        detail = " | ".join(f"fc'={k}: {', '.join(dict.fromkeys(v))}" for k, v in fc_map.items())
        findings.append({
            "ประเภท": "กำลังอัดคอนกรีตต่างกันข้ามแผ่น",
            "ความสำคัญ": "Medium",
            "แผ่นที่เกี่ยวข้อง": "หลายแผ่น",
            "รายละเอียด": f"พบหลายค่า กรุณายืนยันว่าแยกตามองค์อาคาร: {detail}",
        })

    if len(steel_map) >= 2:
        detail = " | ".join(f"{k}: {', '.join(dict.fromkeys(v))}" for k, v in steel_map.items())
        findings.append({
            "ประเภท": "ชั้นคุณภาพเหล็กต่างกันข้ามแผ่น",
            "ความสำคัญ": "Low",
            "แผ่นที่เกี่ยวข้อง": "หลายแผ่น",
            "รายละเอียด": f"พบหลายชั้นคุณภาพ กรุณายืนยันให้สอดคล้องกับหมายเหตุแบบ: {detail}",
        })

    if known_dwg_nos:
        for tag, ref_raw in ref_list:
            norm_ref = normalize_dwg_no(ref_raw)
            if norm_ref.startswith(("มฐย", "ม0", "ม1", "ม2", "ม3", "ม4", "TIS", "มอก", "SP-")):
                continue
            if len(norm_ref) >= 5 and norm_ref not in known_dwg_nos:
                if not any(norm_ref in k or k in norm_ref for k in known_dwg_nos):
                    findings.append({
                        "ประเภท": "เลขอ้างอิงไม่พบในชุดไฟล์นี้",
                        "ความสำคัญ": "Low",
                        "แผ่นที่เกี่ยวข้อง": tag,
                        "รายละเอียด": f"อ้างอิงแบบ '{ref_raw}' ซึ่งไม่ตรงกับหมายเลขแบบในชุดไฟล์นี้ (อาจเป็นแบบมาตรฐานหรือไฟล์แยก)",
                    })

    return findings

# ==============================================================================
# 5. Spatial-Anchored Annotation
# ==============================================================================
def get_issue_color(i_type: str):
    t = str(i_type).lower()
    if t == "typo":
        return (1.0, 0.0, 0.0)    # แดง
    if t == "engineering":
        return (1.0, 0.42, 0.0)   # ส้ม
    if "drafting" in t:
        return (0.55, 0.0, 0.75)  # ม่วง
    return (0.0, 0.4, 1.0)        # น้ำเงิน

def parse_box_2d(box, rect_w, rect_h):
    if isinstance(box, list) and len(box) == 4:
        try:
            ymin, xmin, ymax, xmax = [float(v) for v in box]
        except (ValueError, TypeError):
            return None
    elif isinstance(box, dict):
        try:
            ymin = float(box.get("ymin", box.get("top", 0)))
            xmin = float(box.get("xmin", box.get("left", 0)))
            ymax = float(box.get("ymax", box.get("bottom", 0)))
            xmax = float(box.get("xmax", box.get("right", 0)))
        except (ValueError, TypeError):
            return None
    else:
        return None

    if ymin == 0 and xmin == 0 and ymax == 0 and xmax == 0:
        return None
    x0 = max(0.0, (xmin / 1000.0) * rect_w)
    y0 = max(0.0, (ymin / 1000.0) * rect_h)
    x1 = min(rect_w, (xmax / 1000.0) * rect_w)
    y1 = min(rect_h, (ymax / 1000.0) * rect_h)
    return fitz.Rect(x0, y0, x1, y1) if (x1 > x0 and y1 > y0) else None

def visual_to_pdf_rect(page, r: fitz.Rect) -> fitz.Rect:
    if page.rotation != 0:
        return (r * page.derotation_matrix).normalize()
    return r

def draw_spatial_guided_annotation(page, issues):
    if not isinstance(issues, list):
        return
    rect_w, rect_h = page.rect.width, page.rect.height

    for idx, issue in enumerate(issues, start=1):
        if not isinstance(issue, dict):
            continue
        keyword = str(issue.get("error_keyword") or "").strip()
        desc = str(issue.get("description") or "ไม่ระบุรายละเอียด")
        i_type = str(issue.get("type") or "Observation")
        severity = str(issue.get("severity") or "Medium")
        std_ref = str(issue.get("standard_ref") or "-")
        stroke_color = get_issue_color(i_type)

        annot_text = (
            f"#{idx} [{i_type.upper()} | {severity}]\n"
            f"อ้างอิง: {std_ref}\n"
            f"จุดสังเกต: {keyword}\n"
            f"รายละเอียด: {desc}"
        )

        ai_rect_visual = parse_box_2d(issue.get("box_2d"), rect_w, rect_h)
        target_visual = None

        if keyword and len(keyword) >= 2:
            try:
                hits = page.search_for(keyword)
                if hits:
                    hits_visual = [
                        (h * page.rotation_matrix).normalize() if page.rotation != 0 else h
                        for h in hits
                    ]
                    if ai_rect_visual is not None:
                        ai_cx = (ai_rect_visual.x0 + ai_rect_visual.x1) / 2
                        ai_cy = (ai_rect_visual.y0 + ai_rect_visual.y1) / 2
                        best_v = min(
                            hits_visual,
                            key=lambda r: ((r.x0 + r.x1) / 2 - ai_cx) ** 2 + ((r.y0 + r.y1) / 2 - ai_cy) ** 2,
                        )
                        dist = (((best_v.x0 + best_v.x1) / 2 - ai_cx) ** 2 + ((best_v.y0 + best_v.y1) / 2 - ai_cy) ** 2) ** 0.5
                        if best_v.intersects(ai_rect_visual) or dist <= max(rect_w, rect_h) * 0.12:
                            target_visual = best_v
                    elif len(keyword) >= 4 and len(hits_visual) <= 2:
                        target_visual = hits_visual[0]
            except Exception:
                target_visual = None

        if target_visual is None and ai_rect_visual is not None:
            target_visual = ai_rect_visual

        if target_visual is not None:
            r_exp = fitz.Rect(
                max(0, target_visual.x0 - 8),
                max(0, target_visual.y0 - 8),
                min(rect_w, target_visual.x1 + 8),
                min(rect_h, target_visual.y1 + 8),
            )
            pdf_rect = visual_to_pdf_rect(page, r_exp)
            page.draw_oval(pdf_rect, color=stroke_color, width=2.2)
            annot = page.add_text_annot(pdf_rect.top_right, annot_text)
            annot.set_colors(stroke=stroke_color)
            annot.set_info(content=annot_text, title=f"#{idx} {i_type} ({severity})")
            annot.update()
        else:
            pt_rect = visual_to_pdf_rect(
                page, fitz.Rect(rect_w - 60, 40 + (idx * 22) % 300, rect_w - 40, 60 + (idx * 22) % 300)
            )
            annot = page.add_text_annot(pt_rect.top_left, annot_text)
            annot.set_colors(stroke=stroke_color)
            annot.set_info(content=annot_text, title=f"#{idx} ข้อสังเกตภาพรวม")
            annot.update()

def generate_export_filename(project_name: str, uploaded_filename: str, extension: str) -> str:
    now = datetime.now()
    thai_yr = str(now.year + 543)[-2:]
    date_str = f"{thai_yr}{now.strftime('%m%d')}"
    raw_name = (
        project_name
        if project_name and str(project_name).lower() != "null"
        else os.path.splitext(uploaded_filename)[0]
    )
    clean_name = re.sub(r'[\\/*?:"<>|]', "", str(raw_name)).strip() or "Drawing_Review"
    return f"{date_str} Verified-{clean_name[:80]}.{extension}"

def render_issue_cards(issues: list, severity_filter: set):
    for idx, issue in enumerate(issues, start=1):
        if not isinstance(issue, dict):
            continue
        sev = str(issue.get("severity") or "Medium")
        if sev not in severity_filter:
            continue
        i_type = str(issue.get("type") or "Observation")
        kw = str(issue.get("error_keyword") or "")
        desc = str(issue.get("description") or "")
        std_ref = str(issue.get("standard_ref") or "-")
        label = f"#{idx} [{sev}] [{std_ref}] '{kw}': {desc}"

        t = i_type.lower()
        if t == "typo":
            st.error(f"🔤 **คำผิด / ฟอนต์เพี้ยน** {label}")
        elif t == "engineering":
            st.warning(f"📐 **วิศวกรรม** {label}")
        elif "drafting" in t:
            st.warning(f"📏 **มาตรฐานเขียนแบบ / มฐย.** {label}")
        else:
            st.info(f"💡 **ข้อสังเกตสนาม** {label}")

def build_excel_bytes(detail_rows, cross_rows, summary_rows) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(detail_rows).to_excel(writer, index=False, sheet_name="รายการตรวจแบบ")
        pd.DataFrame(cross_rows if cross_rows else [{"สถานะ": "ไม่พบข้อขัดแย้งข้ามแผ่น"}]).to_excel(
            writer, index=False, sheet_name="ตรวจข้ามแผ่น"
        )
        pd.DataFrame(summary_rows).to_excel(writer, index=False, sheet_name="สรุปรายแผ่น")
        for ws in writer.sheets.values():
            for col_cells in ws.columns:
                max_len = max((len(str(c.value or "")) for c in col_cells), default=12)
                ws.column_dimensions[col_cells[0].column_letter].width = min(max(max_len + 4, 14), 60)
    return buf.getvalue()

# ==============================================================================
# 6. Sidebar & Main Workflow
# ==============================================================================
with st.sidebar:
    st.header("⚙️ การตั้งค่าการตรวจ")
    available_models = get_valid_vision_models()
    preferred_model = st.selectbox("โมเดลหลัก (Fallback อัตโนมัติถ้าเต็ม):", available_models, index=0)
    ordered_models = [preferred_model] + [m for m in available_models if m != preferred_model]

    scope_mode = st.selectbox(
        "หมวดมาตรฐานที่เน้นตรวจ:",
        [
            "อัตโนมัติ (ตรวจทุกหมวด)",
            "มาตรฐานการเขียนแบบ (RID-NEW / สชป.14)",
            "งานเสริมเหล็ก ค.ส.ล. / อาคารชลศาสตร์",
            "ตรวจทั่วไป / คำผิด / มิติ",
        ],
    )
    steel_mode = st.radio(
        "เกณฑ์เหล็ก / มอก.:",
        [
            "RID-NEW (SR-24 มอก. 20-2543 / SD-40 มอก. 24-2548)",
            "แบบรุ่นใหม่ทั่วไป (อนุโลม SD40/SDM)",
            "มาตรฐาน RID 2535 เข้มงวด (WSD: SR24/SD30 มอก. 2527)",
        ],
    )
    dpi = st.slider("ความละเอียดภาพ (DPI):", min_value=150, max_value=250, value=200, step=25)
    use_corner_crops = st.checkbox("แนบภาพซูม Title Block และมุมบนซ้าย (กลับหัว)", value=True)
    use_vector_hints = st.checkbox("แนบข้อความ Vector PDF ประกอบ (แนะนำสำหรับ CAD)", value=True)
    rate_delay = st.slider("หน่วงเวลาเฉพาะเมื่อเรียก API (วินาที):", min_value=0, max_value=20, value=13)
    severity_filter = set(
        st.multiselect("กรองระดับความสำคัญที่แสดง:", ["High", "Medium", "Low"], default=["High", "Medium", "Low"])
    )

col_u1, col_u2 = st.columns([2, 1])
with col_u1:
    uploaded_file = st.file_uploader("1) อัปโหลดไฟล์แบบแปลน (PDF)", type=["pdf"])
with col_u2:
    uploaded_dxf = st.file_uploader("2) ตรวจโครงสร้าง CAD เสริม (.dxf — ทางเลือก)", type=["dxf"])

# แสดงผลตรวจโครงสร้างไฟล์ DXF ทันที (ไม่ต้องใช้โควตา AI)
if uploaded_dxf is not None:
    with st.expander(f"🧱 ผลตรวจโครงสร้าง CAD จากไฟล์ {uploaded_dxf.name}", expanded=True):
        dxf_summary, dxf_err = inspect_dxf_bytes(uploaded_dxf.getvalue(), steel_mode)
        if dxf_err:
            st.info(dxf_err)
        elif dxf_summary:
            dc1, dc2, dc3, dc4 = st.columns(4)
            dc1.metric("เวอร์ชัน DXF", dxf_summary["dxf_version"])
            dc2.metric("จำนวน Entity", f"{dxf_summary['entity_count']:,}")
            dc3.metric("ไม่ใช้สี ByLayer", dxf_summary["non_bylayer_color"])
            dc4.metric("ไม่ใช้น้ำหนักเส้น ByLayer", dxf_summary["non_bylayer_lw"])
            if dxf_summary["non_bylayer_lt"] > 0:
                st.warning(f"พบวัตถุที่ไม่ใช้ Linetype แบบ ByLayer จำนวน {dxf_summary['non_bylayer_lt']} ชิ้น")
            if dxf_summary["text_warnings"]:
                st.markdown("**ข้อสังเกตจากข้อความในไฟล์ DXF (TEXT/MTEXT/ATTRIB):**")
                for w in dxf_summary["text_warnings"]:
                    st.warning(f"- {w}")
            st.dataframe(dxf_summary["layers_df"], use_container_width=True)
            st.dataframe(dxf_summary["styles_df"], use_container_width=True)
            st.caption(f"Dimension Styles: {', '.join(dxf_summary['dimstyles']) or '-'}")

if uploaded_file is not None and api_ready:
    file_bytes = uploaded_file.getvalue()
    file_id = f"{uploaded_file.name}_{len(file_bytes)}"
    if st.session_state.current_file_id != file_id:
        st.session_state.review_results = {}
        st.session_state.current_file_id = file_id

    doc = fitz.open(stream=file_bytes, filetype="pdf")
    total_pages = len(doc)

    with st.sidebar:
        mode = st.radio("รูปแบบการตรวจ PDF:", ["ตรวจทุกหน้า (แนะนำ)", "เลือกเฉพาะบางหน้า"])
        if mode == "เลือกเฉพาะบางหน้า":
            selected_pages = st.multiselect(
                "เลือกหน้าที่ต้องการตรวจ:",
                options=list(range(1, total_pages + 1)),
                default=list(range(1, min(total_pages + 1, 4))),
            )
            pages_to_process = [p - 1 for p in selected_pages]
        else:
            pages_to_process = list(range(total_pages))

    col_b1, col_b2 = st.columns([2, 1])
    with col_b1:
        run_btn = st.button("🚀 เริ่มการวิเคราะห์แบบแปลน", type="primary")
    with col_b2:
        if st.button("🔄 ล้างผลการตรวจเพื่อเริ่มใหม่"):
            st.session_state.review_results = {}
            st.rerun()

    system_prompt = build_system_prompt(scope_mode, steel_mode)

    if run_btn:
        progress_bar = st.progress(0)
        status_text = st.empty()
        tip_box = st.empty()
        st.markdown("### 🟢 ผลการตรวจสอบสดทีละแผ่น")
        live_area = st.container()

        out_pdf_live = fitz.open(stream=file_bytes, filetype="pdf")
        total_sel = max(len(pages_to_process), 1)

        for idx, page_num in enumerate(pages_to_process):
            page_key = f"{file_id}_page_{page_num}"
            called_api = False

            with tip_box:
                st.info(f"📐 **เกร็ดมาตรฐานชลประทาน:**\n\n{random.choice(ENGINEERING_TIPS)}")

            if page_key not in st.session_state.review_results:
                status_text.info(f"⏳ กำลังวิเคราะห์แผ่นที่ {page_num + 1} / {total_pages} (DPI {dpi})...")
                page = doc.load_page(page_num)
                full_img = render_page_image_safe(page, dpi=dpi)
                title_crop, top_left_crop = crop_key_corners(full_img) if use_corner_crops else (None, None)
                vec_hint, auto_warns = extract_pdf_text_and_heuristics(page, steel_mode) if use_vector_hints else ("", [])

                try:
                    resp_text, used_model = call_gemini_with_fallback(
                        full_img=full_img,
                        system_prompt=system_prompt,
                        models_to_try=ordered_models,
                        title_crop=title_crop,
                        top_left_crop=top_left_crop,
                        vector_text_hint=vec_hint,
                        heuristic_warnings=auto_warns,
                    )
                    called_api = True
                    result = clean_json_response(resp_text)
                    if not isinstance(result, dict):
                        clean_desc = re.sub(r'[\{\}\[\]"\\`]', "", resp_text or "").strip()[:300]
                        result = {
                            "project_name": None,
                            "drawing_number": "ไม่ระบุ",
                            "sheet_number": f"แผ่นที่ {page_num + 1}",
                            "sheet_title": "แบบแปลนวิศวกรรม",
                            "issues": [{
                                "type": "Observation",
                                "severity": "Low",
                                "standard_ref": "-",
                                "error_keyword": "ตรวจสอบภาพรวม",
                                "description": clean_desc or "ไม่สามารถแปลง JSON ได้ กรุณาตรวจสอบแผ่นนี้ซ้ำ",
                                "box_2d": [0, 0, 0, 0],
                            }],
                            "summary": "แปลงผลลัพธ์ JSON ไม่สมบูรณ์",
                        }
                    result["used_model"] = used_model
                    result["auto_heuristic_warnings"] = auto_warns
                    st.session_state.review_results[page_key] = result
                except Exception as e:
                    st.error(f"❌ แผ่นที่ {page_num + 1} เกิดข้อผิดพลาด: {e}")
                    continue
                finally:
                    del full_img, title_crop, top_left_crop
                    gc.collect()

            res = st.session_state.review_results[page_key]
            with live_area:
                with st.expander(
                    f"📄 [{res.get('drawing_number', 'ไม่ระบุ')}] {res.get('sheet_number', f'แผ่นที่ {page_num + 1}')} : {res.get('sheet_title', '-')}",
                    expanded=True,
                ):
                    lp = out_pdf_live.load_page(page_num)
                    draw_spatial_guided_annotation(lp, res.get("issues", []))
                    pix_a = lp.get_pixmap(dpi=120, alpha=False)
                    st.image(Image.open(io.BytesIO(pix_a.tobytes("png"))), use_container_width=True)
                    if res.get("summary"):
                        st.caption(f"**สรุปหน้านี้:** {res['summary']} *(โมเดล: {res.get('used_model', '-')})*")
                    render_issue_cards(res.get("issues", []), severity_filter)

            progress_bar.progress((idx + 1) / total_sel)
            if called_api and rate_delay > 0 and idx < total_sel - 1:
                time.sleep(rate_delay)

        tip_box.empty()
        status_text.success(f"✅ ตรวจสอบเสร็จสิ้น ({len(st.session_state.review_results)} / {total_pages} แผ่น)")

    if st.session_state.review_results:
        cross_findings = run_cross_sheet_checks(st.session_state.review_results)

        detail_rows, summary_rows = [], []
        typo_cnt = eng_cnt = std_cnt = obs_cnt = 0
        detected_project = None

        for page_key, res in sort_result_items(st.session_state.review_results):
            if not detected_project and res.get("project_name") and str(res.get("project_name")).lower() != "null":
                detected_project = res["project_name"]
            dwg_no = res.get("drawing_number") or "-"
            sheet_no = res.get("sheet_number") or "-"
            s_title = res.get("sheet_title") or "-"
            issues = res.get("issues") or []

            summary_rows.append({
                "หมายเลขแบบ": dwg_no,
                "เลขแบบมุมบนซ้าย": res.get("top_left_drawing_number") or "-",
                "แผ่นที่": sheet_no,
                "ชื่อแบบ": s_title,
                "จำนวนข้อสังเกต": len(issues),
                "โมเดลที่ใช้": res.get("used_model") or "-",
                "สรุปผลการตรวจ": res.get("summary") or "-",
            })

            for issue in issues:
                if not isinstance(issue, dict):
                    continue
                i_type = str(issue.get("type") or "Observation")
                tl = i_type.lower()
                if tl == "typo":
                    typo_cnt += 1
                elif tl == "engineering":
                    eng_cnt += 1
                elif "drafting" in tl:
                    std_cnt += 1
                else:
                    obs_cnt += 1
                detail_rows.append({
                    "หมายเลขแบบ": dwg_no,
                    "แผ่นที่": sheet_no,
                    "ชื่อแบบ": s_title,
                    "ประเภท": i_type,
                    "ความสำคัญ": issue.get("severity") or "Medium",
                    "มาตรฐานอ้างอิง": issue.get("standard_ref") or "-",
                    "คำผิด/จุดสังเกต": issue.get("error_keyword") or "-",
                    "รายละเอียดข้อแนะนำ": issue.get("description") or "-",
                })

        st.markdown("---")
        st.markdown("## 📊 สรุปภาพรวมผลการตรวจสอบแบบแปลน")
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("แผ่นที่ตรวจแล้ว", f"{len(st.session_state.review_results)} / {total_pages}")
        c2.metric("วิศวกรรม 📐", f"{eng_cnt} จุด")
        c3.metric("มาตรฐานเขียนแบบ/มฐย. 📏", f"{std_cnt} จุด")
        c4.metric("คำผิด/ฟอนต์ 🔤", f"{typo_cnt} จุด")
        c5.metric("ขัดแย้งข้ามแผ่น 🔗", f"{len(cross_findings)} จุด")

        tab_sheets, tab_cross, tab_export = st.tabs([
            "📄 ผลตรวจรายแผ่น",
            "🔗 ตรวจข้ามแผ่น (Cross-Sheet)",
            "📥 ดาวน์โหลดรายงาน",
        ])

        with tab_sheets:
            if run_btn:
                st.info("ผลการตรวจสอบรายแผ่นแสดงอยู่ด้านบนแล้ว (เมื่อกดปรับ Filter ด้านซ้ายจะอัปเดตแสดงที่นี่)")
            else:
                out_pdf_view = fitz.open(stream=file_bytes, filetype="pdf")
                for page_num in range(total_pages):
                    pk = f"{file_id}_page_{page_num}"
                    if pk not in st.session_state.review_results:
                        continue
                    res = st.session_state.review_results[pk]
                    with st.expander(
                        f"📄 [{res.get('drawing_number', 'ไม่ระบุ')}] {res.get('sheet_number', f'แผ่นที่ {page_num + 1}')} : {res.get('sheet_title', '-')}",
                        expanded=True,
                    ):
                        vp = out_pdf_view.load_page(page_num)
                        draw_spatial_guided_annotation(vp, res.get("issues", []))
                        pix_v = vp.get_pixmap(dpi=120, alpha=False)
                        st.image(Image.open(io.BytesIO(pix_v.tobytes("png"))), use_container_width=True)
                        if res.get("summary"):
                            st.caption(f"**สรุปหน้านี้:** {res['summary']} *(โมเดล: {res.get('used_model', '-')})*")
                        render_issue_cards(res.get("issues", []), severity_filter)

        with tab_cross:
            if cross_findings:
                st.dataframe(pd.DataFrame(cross_findings), use_container_width=True)
            else:
                st.success("✅ ไม่พบความขัดแย้งข้ามแผ่นจากข้อมูลที่สกัดได้")

        with tab_export:
            export_pdf = fitz.open(stream=file_bytes, filetype="pdf")
            for page_num in range(total_pages):
                pk = f"{file_id}_page_{page_num}"
                res = st.session_state.review_results.get(pk)
                if isinstance(res, dict):
                    draw_spatial_guided_annotation(export_pdf.load_page(page_num), res.get("issues", []))
            pdf_buf = io.BytesIO()
            export_pdf.save(pdf_buf, garbage=4, deflate=True)

            pdf_name = generate_export_filename(detected_project, uploaded_file.name, "pdf")
            xlsx_name = generate_export_filename(detected_project, uploaded_file.name, "xlsx")
            xlsx_bytes = build_excel_bytes(detail_rows, cross_findings, summary_rows)

            d1, d2 = st.columns(2)
            with d1:
                st.download_button(
                    label=f"📄 ดาวน์โหลด PDF Annotated ({pdf_name})",
                    data=pdf_buf.getvalue(),
                    file_name=pdf_name,
                    mime="application/pdf",
                )
            with d2:
                st.download_button(
                    label=f"📊 ดาวน์โหลด Excel 3 ชีต ({xlsx_name})",
                    data=xlsx_bytes,
                    file_name=xlsx_name,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
