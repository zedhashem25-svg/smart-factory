# تقرير المرحلة 3B.3 – التصحيح النهائي لتصنيف الأدلة (Phase 3B.3 Final Evidence Classification)

## 1. المشكلات الدقيقة التي تم اكتشافها في Phase 3B.2

بعد مراجعة المهاجرة `0011_phase3b2_hist_integrity` (Commit `d49be1d990b2cef21d9a6f29281f799aefd0cb69`)، ثبت وجود فجوتين في معيار الأدلة:

1. **فحص اكتمال `payload_json` في `telemetry_dedup_archive` كان يقتصر على 13 مفتاحًا بدلًا من 20:**
   - كان شرط التحقق في `0011` يفحص `payload_json ?& ARRAY[...]` لـ 13 مفتاحًا أساسيًا فقط، ولا يفحص المفاتيح السبعة الاختيارية (`voltage_l1_v`, `voltage_l2_v`, `voltage_l3_v`, `current_l1_a`, `current_l2_a`, `current_l3_a`, `energy_kwh_total`).
   - نتيجة لذلك، إذا كان المفتاح **غير موجود أصلًا** في `payload_json` بينما الصف الأساسي في `telemetry` يحتوي قيمة غير `NULL`، كان تعبير `t.voltage_l1_v IS DISTINCT FROM (a.payload_json->>'voltage_l1_v')::DOUBLE PRECISION` يصنّف غياب الدليل خطأً كـ `PAYLOAD_CONFLICT` بدلًا من `UNVERIFIABLE`.
2. **تصنيف `UNRECOVERABLE_PRIOR_MUTATION` في `downtime_events` اعتمد على heuristic غير مثبت (`ended_at > ts + 1 second`):**
   - فحص مسار التسجيل الفعلي في التطبيق (`repositories.py` و`main.py`) يوضح أن `ended_at > ts` لا يُعد دليلًا قاطعًا على تعديل تاريخي صامت من نسخة أقدم لـ `0010`، وقد يؤدي إلى **نتائج إيجابية كاذبة (False Positives)** على سجلات سليمة.

---

## 2. التغييرات المنفذة وأسبابها

1. **إنشاء المهاجرة الأمامية [0012_phase3b3_evidence_class.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0012_phase3b3_evidence_class.py)** (`0012_phase3b3_evidence_class`, تتبع `0011_phase3b2_hist_integrity`):
   - فحص وجود **جميع المفاتيح العشرين** في `payload_json` قبل اعتماد `EXACT_DUPLICATE` أو `PAYLOAD_CONFLICT`.
   - التمييز الدقيق بين:
     - **مفتاح غائب (`NOT (payload_json ? key)`):** غياب دليل المقارنة ← يُصنّف **`UNVERIFIABLE`** مع تسجيل `missing_keys` وسبب `INCOMPLETE_ARCHIVE_PAYLOAD_20_KEYS` في `telemetry_dedup_reclassification_audit`.
     - **مفتاح موجود بقيمة `null` صريحة (`{"voltage_l1_v": null}`):** دليل موجود؛ إذا خالف قيمة غير فارغة في `telemetry` يظل **`PAYLOAD_CONFLICT`** حقيقيًا، وإذا طابق `NULL` يظل **`EXACT_DUPLICATE`**.
   - الاحتفاظ الكامل بجميع سجلات `telemetry` الأصلية، وبجميع قيم `payload_json` دون أي تعديل، وبجميع سجلات التدقيق السابقة من `0011` (`append-only`).
   - استبدال أي تصنيف heuristic سابق (`0011` / `UNRECOVERABLE_PRIOR_MUTATION`) بسجل تدقيق لاحق `HEURISTIC_SUPERSEDED_UNPROVEN` دون حذف السجل السابق.
2. **تحديث [0011_phase3b2_historical_integrity.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0011_phase3b2_historical_integrity.py)** للترقيات الجديدة:
   - توسيع فحص `payload_json ?& ARRAY[...]` ليشمل المفاتيح العشرين كافة.
   - إزالة heuristic `ended_at > ts + 1 second` بالكامل لمنع أي False Positives في الترقيات المستقبلية.

---

## 3. أعداد السجلات على الخادم التجريبي (`smart-factor-lab-01`)

بعد تطبيق `docker exec sf-backend alembic upgrade head` إلى `0012_phase3b3_evidence_class`:

- **سجلات `telemetry_dedup_archive` التي تغيّر تصنيفها في `0012`:** سجل **`1`** إضافي أُعيد تصنيفه إلى `UNVERIFIABLE` (مع الاحتفاظ بـ `3` سجلات تدقيق سابقة من `0011` دون أي حذف ← الإجمالي **`4` سجلات `UNVERIFIABLE`**).
- **سجلات `downtime_integrity_audit`:** **`0`** (صفر حالات إيجابية كاذبة على السجلات الفعلية).

---

## 4. نتائج الاختبارات الفعلية وأسماء بيئات الاختبار

أُجريت جميع الاختبارات فعليًا على **PostgreSQL 16** في حاوية `sf-postgres` وعلى قواعد بيانات اختبارية معزولة (`sf_3b3_test_*`, `sf_3b2_test_*`, `sf_3b1_mig_*`, `sf_mig_test_*`) داخل الخادم التجريبي `smart-factor-lab-01`:

1. **مهاجرة قاعدة البيانات الحية (`docker exec sf-backend alembic upgrade head`):** نجحت `0011_phase3b2_hist_integrity -> 0012_phase3b3_evidence_class`.
2. **بناء الـ Backend والـ Frontend (`docker compose build backend frontend`):** نجاح كامل (بما فيه Vite Production Build).
3. **مجموعة Regression الكاملة (`docker exec sf-backend pytest -v`):**
   - النتيجة الفعلية: **`34 passed, 5 warnings in 144.71s (0:02:24)`** (`0 failed`, `0 skipped`).
   - تشمل الاختبارات الجديدة في [test_phase3b3_evidence_classification.py](file:///d:/manus/smart%20factor/backend/tests/test_phase3b3_evidence_classification.py):
     - اختبار نقص **كل مفتاح من المفاتيح العشرين على حدة** (20 سجلًا مستقلًا) والتحقق من تصنيفها جميعًا `UNVERIFIABLE` (حتى لو كانت مصنفة سابقًا `PAYLOAD_CONFLICT`) دون تعديل `payload_json`.
     - اختبار وجود مفتاح بقيمة `null` صريحة مقابل قيمة غير فارغة في `telemetry` ← بقاء التصنيف `PAYLOAD_CONFLICT`.
     - اختبار اكتمال المفاتيح العشرين المتطابقة ← بقاء التصنيف `EXACT_DUPLICATE`.
     - اختبار تسجيل أحداث Downtime عبر مسار التطبيق الفعلي (`POST /api/v1/downtime/annotate`) بالوضعين (`duration_min` فقط، و`started_at/ended_at` صريحة) ← **`0` حالات إيجابية كاذبة**.
     - اختبار الترقية والتراجع في قاعدة اختبار منفصلة (`0011 -> 0012 -> downgrade 0010 -> upgrade head`) والتحقق من حفظ سجل `0011` السابق مع إضافة `HEURISTIC_SUPERSEDED_UNPROVEN` دون أي فقد للأدلة.

---

## 5. المخاطر والقيود المتبقية بصراحة

- **غياب دليل على مستوى صفوف قاعدة البيانات لإثبات تعديلات `0010` القديمة قبل Phase 3B.2:** في أي قاعدة بيانات خارجية طبّقت نسخة قديمة من `0010` دون نسخة احتياطية أو WAL، لا يمكن إثبات أي صف تعدّل بدقة دون تخمين؛ ولهذا يُترك السجل دون تصنيف كاذب ويُوثق هذا القيد صراحةً.
- **غياب النسخ الاحتياطي المجدول على الخادم التجريبي (`/opt/smart-factor/backups`):** يُنصح بإعداد `pg_dump` مجدول قبل النشر الإنتاجي.
- **5 تحذيرات `DeprecationWarning` في FastAPI (`@app.on_event`):** مؤجلة للترقية إلى `lifespan` و`psycopg_pool` في Phase 3C.
- **عدم تشغيل اختبارات متصفح آلية (Playwright E2E):** لم تُعدّل الواجهة الأمامية في Phase 3B.3.
