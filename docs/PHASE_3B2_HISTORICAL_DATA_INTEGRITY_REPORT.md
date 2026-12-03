# تقرير المرحلة 3B.2 – إغلاق سلامة البيانات التاريخية (Phase 3B.2 Historical Data Integrity Closure)

## 1. المشكلة الأصلية وسببها

بعد إغلاق Phase 3B.1 (Commit `f9b939d21897eb79e12c82d90b9ec36df5a5298a`)، ظهرت ملاحظتان دقيقتان تخصّان قواعد البيانات القائمة التي سبق ترقيتها قبل Phase 3B.1:

1. **تعديل Migration `0008` لا يُعاد تشغيله تلقائيًا على قواعد البيانات القائمة:**
   - توسيع مقارنة حقول Telemetry العشرين داخل `0008_industrial_data_and_oee.py` كان يحمي قواعد البيانات الجديدة فقط، بينما أي قاعدة بيانات سبق أن طبقت `0008` قد تحتوي في `telemetry_dedup_archive` على سجلات مصنّفة تاريخيًا كـ `EXACT_DUPLICATE` رغم اختلافها في أحد الحقول العشرين أو غياب السجل الأساسي المقابل لها.
2. **معالجة `ended_at <= started_at` في Migration `0010` دون سجل تدقيقي للقيمة الأصلية:**
   - كانت `0010_phase3b1_shift_breaks.py` تصلح أي سجل تاريخي فيه `ended_at <= started_at` باستخدام `duration_min` قبل إضافة قيد `chk_downtime_events_valid_interval` دون حفظ القيمة الأصلية في جدول تدقيق قبل التعديل.

---

## 2. ما تم اكتشافه فعليًا في البيانات التاريخية على الخادم التجريبي (`smart-factor-lab-01`)

أُجري فحص مباشر للقراءة فقط على قاعدة بيانات **PostgreSQL 16** الحية قبل تطبيق المهاجرة `0011`:

| المقياس | قبل المهاجرة `0011` | بعد المهاجرة `0011` | التفسير الفني الدقيق |
|---|---:|---:|---|
| إصدار قاعدة البيانات | `0010_phase3b1_shift_breaks` | `0011_phase3b2_hist_integrity` | ترقية أمامية ناجحة وآمنة |
| إجمالي سجلات `telemetry` | `20,427` | `20,427` | لم يُحذف أو يُعدّل أي سجل أصلي |
| إجمالي سجلات `telemetry_dedup_archive` | `3` | `3` | لم يُحذف أو يُعدّل أي `payload_json` |
| سجلات أرشيف مصنّفة `EXACT_DUPLICATE` | `3` | `0` | أُعيد تقييم السجلات الثلاثة بالكامل |
| سجلات أرشيف مصحّحة إلى `PAYLOAD_CONFLICT` | `0` | `0` | لم تُكتشف تعارضات حقول على سجلات حية |
| سجلات أرشيف غير قابلة للحسم (`UNVERIFIABLE`) | `0` | **`3`** | سجلات يتيمة من اختبارات سابقة (`PRIMARY_ROW_MISSING`)؛ لم يتم التخمين وصُنّفت بصدق `UNVERIFIABLE` |
| إجمالي سجلات `downtime_events` | `7` | `7` | جميع السجلات السبعة سليمة (`0` قيم فارغة، `0` فترات معكوسة، `0` سجلات `ended_at > ts`) |
| سجلات Downtime مصحّحة أو غير قابلة للاستعادة (`downtime_integrity_audit`) | — | **`0`** | لا توجد سجلات تالفة أو معدّلة صامتًا على قاعدة البيانات الحية |
| نسخ احتياطية سابقة في `/opt/smart-factor/backups` | غير موجودة (`NO_BACKUPS_DIR`) | غير موجودة | موثّق كقيد تشغيلي للمراحل القادمة |

---

## 3. كيف تم الحفاظ على الأدلة الأصلية والمهاجرات الجديدة

### أ. المهاجرة الأمامية الجديدة [0011_phase3b2_historical_integrity.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0011_phase3b2_historical_integrity.py) (`0011_phase3b2_hist_integrity`)
- **جدول `telemetry_dedup_reclassification_audit`:**
  - يحفظ `archive_id`, `factory_id`, `machine_id`, `ts`, `previous_conflict_type`, `new_conflict_type`, `diff_fields` (`TEXT[]`), `reason`, `migration_ref`, `reclassified_at` مع قيد تفرد `UNIQUE (archive_id, migration_ref)` لضمان قابلية إعادة التشغيل الآمنة (`Idempotent`).
  - يعيد تقييم كل سجل `EXACT_DUPLICATE` مقابل صفه الأساسي في `telemetry` عبر **جميع الحقول العشرين**:
    - إذا غاب الصف الأساسي أو نقصت المفاتيح الجوهرية في `payload_json` ← يُصنّف **`UNVERIFIABLE`** مع تسجيل السبب (`PRIMARY_ROW_MISSING` أو `INCOMPLETE_ARCHIVE_PAYLOAD`) دون تخمين.
    - إذا اختلف أي حقل من الحقول العشرين ← يُصنّف **`PAYLOAD_CONFLICT`** مع توثيق قائمة `diff_fields` الدقيقة، دون المساس مطلقًا بصف `telemetry` أو بـ `payload_json` المؤرشف.
    - إذا تطابقت جميع الحقول العشرين فعليًا ← يبقى `EXACT_DUPLICATE` دون تغيير.
- **جدول `downtime_integrity_audit`:**
  - أُضيف في كل من [0010_phase3b1_shift_breaks.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0010_phase3b1_shift_breaks.py) (لحماية أي ترقية جديدة من `0009 -> 0010` بحيث تُحفظ `original_started_at`, `original_ended_at`, `original_duration_min` قبل أي تصحيح مع حالة `REPAIRED_WITH_ORIGINAL_PRESERVED`) وفي `0011` لقواعد البيانات التي سبق أن وصلت إلى `0010`.
  - إذا وُجد سجل قديم تظهر عليه آثار تعديل سابق قبل `0011` (`ended_at > ts + 1s` دون سجل تدقيق `REPAIRED_WITH_ORIGINAL_PRESERVED`) ← يُسجّل بوضوح بحالة **`UNRECOVERABLE_PRIOR_MUTATION`** مع `original_ended_at = NULL` دون اختلاق قيمة أصلية.

### ب. سياسة التراجع (`downgrade()`) والقيود غير القابلة للعكس
- `0011 -> 0010`: يعكس فقط تحديثات `telemetry_dedup_archive.conflict_type` التي سجلها `0011` ويعيدها إلى `previous_conflict_type` ويزيل صفوف تدقيق `0011` فقط بحيث تصبح إعادة الترقية نظيفة ومتكررة بأمان، مع الإبقاء على جدول `downtime_integrity_audit` لحماية سجلات `0010`.
- **ما لا يمكن عكسه دون فقد بيانات:** إذا كانت قاعدة بيانات خارجية قد طبقت النسخة القديمة من `0010` على سجل معطوب سابقًا دون نسخة احتياطية خارجية، فإن القيمة الأصلية لـ `ended_at` قبل تلك الترقية غير قابلة للاستعادة تلقائيًا، ولهذا تُصنّف صراحةً كـ `UNRECOVERABLE_PRIOR_MUTATION`.

---

## 4. الاختبارات المنفذة ونتائجها الفعلية (PostgreSQL 16 الحقيقي)

تم تشغيل جميع الاختبارات على الخادم التجريبي `smart-factor-lab-01` مقابل **PostgreSQL 16**:

1. **مهاجرة قاعدة البيانات الحية:** `docker exec sf-backend alembic upgrade head` ← نجحت إلى `0011_phase3b2_hist_integrity`.
2. **بناء الـ Backend والـ Frontend (`docker compose build backend frontend`):** نجح بناء الحاويتين (بما فيها Vite Production Build) دون أخطاء.
3. **اختبارات Regression وPhase 3B.2 الكاملة (`docker exec sf-backend pytest -v`):**
   - النتيجة الفعلية: **`32 passed, 5 warnings in 109.52s`** (`0 failed`, `0 skipped`).
   - تتضمن [test_phase3b2_historical_integrity.py](file:///d:/manus/smart%20factor/backend/tests/test_phase3b2_historical_integrity.py) الذي ينشئ قواعد بيانات PostgreSQL 16 اختبارية منفصلة (`sf_3b2_test_*`) ويثبت فعليًا:
     - الترقية من `0010 -> 0011` مع 1 سجل مطابق (`EXACT_DUPLICATE`) + 20 اختلافًا فرديًا للحقول العشرين + 1 اختلاف متعدد الحقول (`temp_c, pf, voltage_l2_v`) + 2 سجل غير قابل للحسم (`PRIMARY_ROW_MISSING` و`INCOMPLETE_ARCHIVE_PAYLOAD`) ← التحقق من عدم تغيّر `payload_json` حرفًا واحدًا، والتصنيف الدقيق (`1 EXACT_DUPLICATE`, `21 PAYLOAD_CONFLICT`, `2 UNVERIFIABLE`)، واختبار `downgrade 0010 -> upgrade 0011` دون تكرار أي صف تدقيق.
     - الترقية من `0007 -> 0009 -> 0010 -> 0011 -> downgrade 0007 -> upgrade head` مع سجل Downtime سليم (لم يتغير)، وسجل تاريخي غير سليم في الفرع `f2` (حُفظت قيمته الأصلية في `downtime_integrity_audit` كـ `REPAIRED_WITH_ORIGINAL_PRESERVED`)، وسجل محاكاة لتعديل سابق غير موثق في الفرع `f1` (صُنّف `UNRECOVERABLE_PRIOR_MUTATION` مع `original_ended_at IS NULL`)، ورفض إدخال فترة جديدة غير صالحة عبر `CheckViolation`.

---

## 5. المخاطر والقيود المتبقية بصراحة

- **غياب نسخ احتياطية مجدولة على الخادم التجريبي (`/opt/smart-factor/backups` غير موجود):** يُوصى بإعداد `pg_dump` دوري قبل بدء المرحلة 3C على بيئة الإنتاج.
- **تحذيرات FastAPI (`@app.on_event`):** ما زالت 5 تحذيرات `DeprecationWarning` قائمة ومؤجلة للترقية إلى `lifespan` و`psycopg_pool` في Phase 3C.
- **عدم تنفيذ اختبارات متصفح آلية (Playwright E2E):** لم تُعدّل الواجهة الأمامية في Phase 3B.2، واقتصر التحقق على بناء الإنتاج (`vite build`) وتشغيل حاوية Nginx واختبارات PostgreSQL 16 والـ API.

---

## 6. الحكم الهندسي النهائي

**الحكم: تم إغلاق سلامة البيانات التاريخية للمرحلة 3B بالكامل وبشكل قابل للتدقيق.**
لا يوجد أي تصحيح صامت للبيانات التاريخية بعد الآن، وكل أرشيف Telemetry وتصحيحات Downtime محفوظة بأثر تدقيقي كامل ومتوافقة مع عزل الفروع وRBAC وسياسة **PLC Read-Only**. المنصة جاهزة تمامًا للانتقال إلى **Phase 3C**.
