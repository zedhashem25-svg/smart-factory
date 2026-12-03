# تقرير الإغلاق النهائي للمرحلة 3B.3 وحفظ أدلة التدقيق (Phase 3B.3 Final Closure & Audit Evidence Preservation)

## 1. المشكلات الأصلية وأسبابها

كشفت مراجعة Phase 3B.3 نقطتين دقيقتين في تصميم أدلة التدقيق وسلوك التراجع عن المهاجرات:

1. **تخزين الحقول المفقودة (`missing_keys`) داخل عمود `diff_fields` في `telemetry_dedup_reclassification_audit`:**
   - **السبب:** كانت المهاجرة `0012_phase3b3_evidence_class` تدرج قائمة المفاتيح الغائبة من `payload_json` في عمود `diff_fields` نفسه المخصص للحقول ذات القيم المختلفة فعليًا، مما يخلط دلاليًا بين **غياب الدليل (Missing Key)** و**تعارض القيم (Value Conflict)**.
2. **حذف سجلات التدقيق وعكس التصنيفات أثناء `downgrade()` في `0011` و`0012`:**
   - **السبب:** كانت دوال `downgrade()` في `0011` و`0012` تنفّذ `DELETE FROM telemetry_dedup_reclassification_audit` و`DELETE FROM downtime_integrity_audit` (بما في ذلك سجل `HEURISTIC_SUPERSEDED_UNPROVEN`) وتعيد `conflict_type` إلى القيم السابقة غير المثبتة، مما يؤدي إلى فقدان تاريخ قرارات المهاجرات عند الرجوع ثم إعادة الترقية.

---

## 2. الحل الهندسي المعتمد والمهاجرة الجديدة (`0013_phase3b3_audit_evidence`)

### أ. فصل `missing_keys` عن `diff_fields` دلاليًا وتخزينيًا
في المهاجرة الأمامية الجديدة [0013_phase3b3_audit_evidence.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0013_phase3b3_audit_evidence.py) (تتبع `0012_phase3b3_evidence_class`) وتحديث [0012_phase3b3_evidence_class.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0012_phase3b3_evidence_class.py):
- إضافة عمود مستقل **`missing_keys TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[]`** إلى جدول `telemetry_dedup_reclassification_audit`.
- ترحيل أي سجل تدقيق سابق من نوع `UNVERIFIABLE` كان يحمل مفاتيح مفقودة داخل `diff_fields` بنقلها آليًا وبأمان إلى `missing_keys` وتصفير `diff_fields` (`ARRAY[]::TEXT[]`) دون فقدان أي معلومة ودون المساس بـ `telemetry` أو `payload_json`.
- ملء `missing_keys` لأي سجل `UNVERIFIABLE` تاريخي ناقص المفاتيح مباشرة من فحص `payload_json` ضد المفاتيح العشرين.
- فرض قيد PostgreSQL صريح **`chk_reclass_audit_semantic_separation`**:
  ```sql
  CHECK (NOT (new_conflict_type = 'UNVERIFIABLE' AND cardinality(diff_fields) > 0))
  ```
  وبذلك يضمن PostgreSQL نفسه أن:
  - **مفتاح غير موجود** ← `UNVERIFIABLE` + يُسجَّل في `missing_keys` فقط (`diff_fields = []`).
  - **مفتاح موجود بقيمة `null` صريحة** مقابل قيمة غير فارغة في `telemetry` ← `PAYLOAD_CONFLICT` + يُسجَّل في `diff_fields` فقط (`missing_keys = []`).
  - **مفتاح موجود بقيمة مختلفة** ← `PAYLOAD_CONFLICT` + يُسجَّل في `diff_fields` فقط (`missing_keys = []`).

### ب. سياسة التراجع الحافظة للأدلة وحدود الرجوع المدعوم (`Append-Only Audit Evidence`)
- في [0011_phase3b2_historical_integrity.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0011_phase3b2_historical_integrity.py) و[0012_phase3b3_evidence_class.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0012_phase3b3_evidence_class.py) و[0013_phase3b3_audit_evidence.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0013_phase3b3_audit_evidence.py):
  - **منع الحذف الصامت نهائيًا:** لا تُنفّذ أي عملية `DELETE` على `telemetry_dedup_reclassification_audit` أو `downtime_integrity_audit` أثناء `downgrade()`؛ تبقى جميع الأدلة التاريخية (بما فيها `HEURISTIC_SUPERSEDED_UNPROVEN` وكل سجلات `missing_keys` و`diff_fields`) محفوظة بالكامل.
  - **اتساق الأرشيف مع الأدلة:** لا يتم عكس `telemetry_dedup_archive.conflict_type` إلى تصنيف سابق ثبت خطؤه، بحيث يظل الأرشيف متسقًا 100% مع سجلات التدقيق قبل وبعد التراجع وإعادة الترقية.
  - **حدود الرجوع المدعوم:** الرجوع الآمن المدعوم هو ضمن المسار الحافظ للأدلة (`0013 -> 0012 -> 0011 -> 0010`) حيث تُسقط `0013.downgrade()` قيد الـ CHECK فقط وتحتفظ بعمود `missing_keys` وبكامل السجلات، مع قابلية إعادة الترقية المتكررة (`Idempotent`) دون تكرار صف واحد عبر قيود `UNIQUE (archive_id, migration_ref)` و`UNIQUE (downtime_event_id, migration_ref)`.

---

## 3. نتائج الاختبارات الفعلية وأوامر تشغيلها (PostgreSQL 16 الحقيقي)

تم التنفيذ الفعلي على الخادم التجريبي `smart-factor-lab-01` (حاويات `sf-postgres` / `sf-backend` / `sf-frontend`):

1. **بناء الـ Backend والواجهة الأمامية (Vite Production Build):**
   - الأمر: `docker compose build backend frontend && docker compose up -d backend frontend`
   - النتيجة: نجاح كامل لبناء الحاويتين وتشغيلهما دون أخطاء.
2. **ترقية قاعدة البيانات الحية والتحقق من الفصل الدلالي:**
   - الأمر: `docker exec sf-backend alembic upgrade head`
   - النتيجة على قاعدة البيانات الحية (`smartfactor`):
     - `alembic_version`: `0013_phase3b3_audit_evidence`
     - `reclass_total`: `4` (جميعها `UNVERIFIABLE` بسبب `PRIMARY_ROW_MISSING`)
     - `reclass_unv_with_diff_fields`: **`0`**
     - `reclass_with_missing_keys`: `0` (السجلات الأربعة الحية كاملة المفاتيح العشرين)
     - `downtime_audit_total`: **`0`**
3. **مجموعة اختبارات `pytest` الكاملة (Regression + Phase 3B.3 Closure):**
   - الأمر: `docker exec sf-backend pytest -v`
   - النتيجة الفعلية: **`35 passed, 0 failed, 0 skipped, 5 warnings in 123.71s (0:02:03)`**.
   - شمل الاختبار الجديد [test_phase3b3_final_closure.py](file:///d:/manus/smart%20factor/backend/tests/test_phase3b3_final_closure.py) على قاعدة بيانات PostgreSQL 16 منفصلة (`sf_3b3c_test_*`):
     - التحقق من السيناريوهات الـ 9 كاملة: اكتمال 20 مفتاحًا، غياب كل مفتاح من العشرين على حدة (`missing_keys == [k]` و`diff_fields == []`)، وجود `null` صريح (`diff_fields == ['voltage_l1_v']` و`missing_keys == []`)، اختلاف قيمة فعلية (`diff_fields == ['temp_c']` و`missing_keys == []`)، عدم تغيّر `payload_json`، ترحيل سجل `0012` قديم إلى `0013`، مقارنة Snapshot كامل لـ 3 جداول (`telemetry_dedup_archive`، `telemetry_dedup_reclassification_audit`، `downtime_integrity_audit` متضمنًا `HEURISTIC_SUPERSEDED_UNPROVEN`) **قبل downgrade وبعد downgrade `0013 -> 0010` وبعد إعادة الترقية `0010 -> 0013`** وتطابقها 100%، واختبار **فشل معاملة في المنتصف (`CheckViolation`)** والتأكد من التراجع الذري الكامل دون أي حالة غير متسقة.

---

## 4. ما لم يُختبر أو لم يُثبت في بيئة مصنع حقيقية (بصراحة)

- جميع الاختبارات أُجريت على خادم المختبر (`smart-factor-lab-01`) مع PostgreSQL 16 الحقيقي وقواعد اختبار منفصلة، ولم تُجرَ اختبارات تشغيلية على مصنع إنتاجي حي أو PLC ميداني فعلي (وهو نطاق Phase 3C).
- لم تُشغّل اختبارات متصفح تفاعلية آلية (Playwright E2E) لعدم تغيير الواجهة الأمامية في Phase 3B.3.
- ما زالت 5 تحذيرات `DeprecationWarning` في FastAPI (`@app.on_event`) قائمة ومؤجلة للانتقال إلى `lifespan` و`psycopg_pool` في Phase 3C.
- يُوصى بتفعيل `pg_dump` مجدول على الخادم قبل الانتقال للإنتاج.

---

## 5. قرار الإغلاق النهائي للمرحلة 3B

تم استيفاء جميع معايير القبول الخمسة لـ **Phase 3B** بالكامل (`missing_keys` و`diff_fields` منفصلان دلاليًا وتخزينيًا مع قيد PostgreSQL، الأدلة التاريخية محفوظة 100% عند downgrade/upgrade، لا توجد تعديلات صامتة أو تصنيفات غير مثبتة، و35/35 اختبارًا على PostgreSQL 16 ناجحًا مع الحفاظ على RBAC وعزل الفروع وPLC Read-Only). **المرحلة 3B مغلقة بالكامل والنظام جاهز للانتقال إلى Phase 3C.**
