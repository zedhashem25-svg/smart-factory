# تقرير المرحلة 3B.1 – التصحيحات النهائية لسلامة البيانات الصناعية (Phase 3B.1 Final Integrity)

## 1. المشكلات التي تمت مراجعتها وما ثبت وجوده فعليًا

بعد مراجعة الكود المصدري عند Commit `95bd9f3035e8ca0c9ceeaea8dd897de5583e40d0` على الفرع `main`، ثبت وجود **خمس نقاط سلامة بيانات فعلية** تم إغلاقها بالكامل في هذه المرحلة:

1. **مقارنة ناقصة في Telemetry Deduplication (`db_write_raw` وMigration `0008`):**
   - كان `db_write_raw` في [main.py](file:///d:/manus/smart%20factor/backend/app/main.py) يقارن 7 حقول فقط (`state_desc, status, total_count, good_count, reject_count, power_kw, energy_kwh_total`) ويتجاهل `line_id`, `cycle_time_ms`, `current_a`, `voltage_v`, `pf`, `temp_c`, `data_source` وجميع حقول الفازات الثلاثة (`voltage_l1_v..l3`, `current_l1_a..l3`).
   - وكانت المهاجرة [0008_industrial_data_and_oee.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0008_industrial_data_and_oee.py) تتجاهل `line_id`, `cycle_time_ms`, `data_source`, وحقول 3-Phase و`energy_kwh_total` عند تصنيف التعارضات.
   - النتيجة السابقة: كان يمكن لسجلين مختلفي الحرارة أو الفازات أو المصدر عند نفس الطابع الزمني أن يُصنّفا خطأً كـ `EXACT_DUPLICATE`.

2. **الاستراحات المخططة كمدة مسطحة وتوزيع نسبي (`planned_break_min`):**
   - كان حساب استراحة الوردية يوزّع `planned_break_min` تناسبيًا على نافذة التقرير ويعيد تصنيف أي توقف غير موثّق كاستراحة، مما قد يخصم توقفًا عشوائيًا في ساعة لا تقع فيها الاستراحة الفعلية.

3. **خلط تغطية Telemetry مع تغطية عداد الطاقة (`meter_coverage_pct`) في `_compute_safe_energy`:**
   - كان `_compute_safe_energy` يفحص تغطية Telemetry العامة (`coverage_pct`) بدلًا من تغطية قراءات `energy_kwh_total` نفسها؛ فإذا وجدت قراءتان فقط لعداد الطاقة بفاصل 30 ثانية داخل نافذة 5 دقائق (تغطية 10% فقط للعداد) بينما Telemetry تغطي 100%، كان يظهر `VERIFIED_METER`.
   - كما أن تبدّل `data_source` في منتصف نافذة العداد أو حالة `STALE` لم تكن تمنع أو تُخفض التصنيف بدقة كافية.

4. **غياب التحقق الصارم من صحة `started_at` و`ended_at` في التوقفات:**
   - كان `DowntimeAnnotation` في [main.py](file:///d:/manus/smart%20factor/backend/app/main.py) لا يرفض الطلب إذا كان `ended_at <= started_at` بل يتجاهله صامتًا ويعود إلى `duration_min`.

5. **استخدام تاريخ UTC بدلًا من التاريخ المحلي للفرع عند غياب `shift_date`:**
   - كان `_compute_branch_oee_bundle` يستخدم `datetime.now(timezone.utc).date()`؛ فمثلاً عند `22:30 UTC` يكون التاريخ في `Africa/Cairo` (UTC+2) قد انتقل فعلًا إلى اليوم التالي (`00:30` محليًا)، مما يؤدي لاختيار يوم خاطئ للوردية.

---

## 2. التغييرات المنفذة وأسبابها

### أ. سياسة Telemetry Deduplication والأرشفة الكاملة (20 حقلًا)
- في [main.py](file:///d:/manus/smart%20factor/backend/app/main.py) (`db_write_raw`) وفي [0008_industrial_data_and_oee.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0008_industrial_data_and_oee.py):
  - شملت المقارنة **جميع حقول القياس والمصدر العشرين**: `line_id`, `state_desc`, `status`, `total_count`, `good_count`, `reject_count`, `cycle_time_ms`, `power_kw`, `current_a`, `voltage_v`, `pf`, `temp_c`, `data_source`, `voltage_l1_v`, `voltage_l2_v`, `voltage_l3_v`, `current_l1_a`, `current_l2_a`, `current_l3_a`, `energy_kwh_total`.
  - أي اختلاف في حقل واحد فقط (أو بين `NULL` وقيمة رقمية) يُصنَّف فورًا كـ **`PAYLOAD_CONFLICT`**، ولا يُصنَّف **`EXACT_DUPLICATE`** إلا عند التطابق الكامل لجميع الحقول العشرين.
  - يُحتفظ بالسجل الأصلي في `telemetry`، ويُؤرشف السجل المتعارض كاملًا بصيغة `JSONB` في `telemetry_dedup_archive` دون أي فقد صامت للبيانات التاريخية.

### ب. تصميم حساب الاستراحات والورديات الزمنية الحقيقية (`shift_breaks`)
- أُنشئت المهاجرة [0010_phase3b1_shift_breaks.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0010_phase3b1_shift_breaks.py) (تتبع `0009_phase3b_closure_integrity`):
  - إنشاء جدول **`shift_breaks`** المرتبط بمفتاح أجنبي مركب `(branch_id, shift_code) REFERENCES shifts(branch_id, shift_code) ON DELETE CASCADE` لدعم **استراحات متعددة لكل وردية** واختلافها بحرية بين الفروع (دون افتراض 3 ورديات ثابتة).
  - تهيئة فترات استراحة زمنية صريحة لورديات `f1` القائمة بصورة غير هدامة (`ON CONFLICT DO NOTHING`) مع الإبقاء على `planned_break_min` للتوافق الخلفي.
- في [oee_engine.py](file:///d:/manus/smart%20factor/backend/app/oee_engine.py):
  - يحوّل `resolve_shift_window()` كل استراحة إلى فترة UTC دقيقة عبر `ZoneInfo` مع معالجة الورديات والاستراحات العابرة لمنتصف الليل والتوقيت الصيفي (DST).
  - تُدمج فترات الاستراحات مباشرة مع فترات `PLANNED` داخل جبر الفترات (`_merge_intervals` + `_clip_intervals`)؛ وبالتالي:
    - لا يوجد أي توزيع نسبي مصطنع للاستراحة.
    - لا يُسرق أي توقف عشوائي خارج وقت الاستراحة.
    - لا يُخصم الوقت نفسه مرتين عند تداخل الاستراحة مع توقف مخطط آخر.
    - عند طلب تقرير جزئي داخل الوردية، يُحتسب الجزء المتداخل فعليًا مع الاستراحة فقط.

### ج. سياسة موثوقية الطاقة والفصل بين التغطيات
في `_compute_safe_energy()` داخل [oee_engine.py](file:///d:/manus/smart%20factor/backend/app/oee_engine.py):
- فصل صريح لثلاث تغطيات مستقلة:
  1. تغطية Telemetry العامة (`data_coverage_pct`).
  2. تغطية عداد الطاقة التراكمي (`meter_coverage_pct`).
  3. تغطية تكامل القدرة شبه المنحرف (`power_coverage_pct`).
- شروط التصنيف الصارمة:
  - **`VERIFIED_METER`:** يتطلب `meter_coverage_pct >= 80%`، وصفر فجوات (`meter_gap_skips == 0`)، وصفر تبدّل للمصدر، وصفر شذوذات، وصفر إعادة تصفير، وبيانات غير قديمة (`not is_stale`).
  - **`VERIFIED_DERIVED`:** يتطلب `power_coverage_pct >= 80%`، وصفر فجوات، وصفر تبدّل للمصدر، وصفر قراءات سالبة، وبيانات غير قديمة.
  - **`STALE`:** عندما تتجاوز عمر آخر قراءة `stale_after_sec`.
  - **`INSUFFICIENT_DATA` (`energy_kwh = None`):** عند `meter_coverage_pct < 20%` (`INSUFFICIENT_METER_COVERAGE`) أو تبدّل مصدر العداد (`SOURCE_MISMATCH_REJECTED`) أو انخفاض تالف غير منطقي (`METER_ANOMALY_REJECTED`) أو قراءات سالبة/غير صالحة — ولا تُعرض أبدًا قيمة `0.0 kWh` مضللة.

### د. التحقق من صحة فترات التوقف والتاريخ المحلي للفرع
- إضافة `model_validator` في `DowntimeAnnotation` ([main.py](file:///d:/manus/smart%20factor/backend/app/main.py)) + فحص في `repositories.py` + قيد PostgreSQL `CHECK (started_at IS NULL OR ended_at IS NULL OR ended_at > started_at)` في المهاجرة `0010`:
  - رفض `ended_at <= started_at` أو `duration_min <= 0` أو فترة تتجاوز 24 ساعة برمز HTTP `422`.
  - الحفاظ على سيناريو المشغل التشغيلي المعتمد على `duration_min` فقط أو `started_at + duration_min` دون كسر.
- إضافة `get_branch_local_date(timezone_name, now_utc)` في [oee_engine.py](file:///d:/manus/smart%20factor/backend/app/oee_engine.py) واستخدامها كافتراضي عند غياب `shift_date` في `_compute_branch_oee_bundle`.

---

## 3. نتائج الاختبارات الفعلية على PostgreSQL 16 وعمليات البناء

تم التنفيذ الفعلي على الخادم التجريبي `smart-factor-lab-01`:

1. **بناء الـ Backend والـ Frontend (`docker compose build backend frontend`):**
   - نجح بناء حاويتي `smart-factor-backend` و`smart-factor-frontend` (مع Production Build لـ Vite).
2. **ترقية قاعدة البيانات الحية (`docker exec sf-backend alembic upgrade head`):**
   - نجحت الترقية إلى `0010_phase3b1_shift_breaks` دون فقدان بيانات.
3. **مجموعة اختبارات `pytest` الكاملة (`docker exec sf-backend pytest -v`):**
   - النتيجة الفعلية: **`30 passed, 5 warnings in 72.75s`** (`0 failed`, `0 skipped`).
   - تشمل جميع اختبارات Phase 3A (16 اختبارًا) وPhase 3B (4 اختبارات) وPhase 3B Closure (6 اختبارات) بالإضافة إلى 4 مجموعات جديدة في [test_phase3b1_final_integrity.py](file:///d:/manus/smart%20factor/backend/tests/test_phase3b1_final_integrity.py) تغطي السيناريوهات الـ 14 المطلوبة بالكامل، بما فيها:
     - اختبار تغيير **كل حقل من الحقول العشرين على حدة** عند نفس الطابع الزمني والتحقق من تصنيفها جميعًا `PAYLOAD_CONFLICT` مقابل `EXACT_DUPLICATE` للتطابق الحقيقي.
     - اختبار ترقية قاعدة بيانات PostgreSQL 16 منفصلة (`sf_3b1_mig_*`) من `0007` إلى `0010` ثم التراجع الكامل `downgrade 0007_composite_branch_keys` ثم إعادة الترقية إلى `head` بنجاح تام.

---

## 4. الاختبارات غير المنفذة والمخاطر المتبقية

- **اختبارات المتصفح التفاعلية (Playwright E2E):** لم تُشغّل اختبارات متصفح آلية في هذه المرحلة؛ التحقق شمل بناء Production Build للواجهة (`vite build`) وتشغيل Nginx واختبارات الـ API والـ Backend على PostgreSQL 16 الفعلي.
- **تحذيرات FastAPI (`@app.on_event`):** ما زالت هناك 5 تحذيرات `DeprecationWarning` مؤجلة للترقية إلى `lifespan` و`psycopg_pool` في Phase 3C.
- **الأحداث المفتوحة دون نهاية (`ended_at = NULL`):** يدعم النظام حاليًا التوقفات الموثّقة بمدة أو ببداية ونهاية؛ دعم مؤقت توقف مفتوح حي (`start stop -> end stop` من إشارة PLC مباشرة) يرتبط بتكامل PLC الفعلي في Phase 3C.

---

## 5. التقييم الهندسي لمدى جاهزية Phase 3B للانتقال إلى Phase 3C

**الحكم الهندسي: جاهز للانتقال إلى Phase 3C (Field PLC & Real Metering Integration).**

بعد إغلاق Phase 3B.1، أصبحت طبقة البيانات الصناعية في PostgreSQL ومعادلات OEE والطاقة والورديات والأرشفة:
- محمية ضد التكرار الصامت وفقدان تعارضات القياس على مستوى جميع الحقول العشرين.
- قائمة على جبر فترات زمنية دقيق يحقق حفظ الزمن (`error == 0.0`) ويدعم استراحات متعددة وورديات عابرة لمنتصف الليل وتوقيتًا محليًا مستقلًا لكل فرع.
- صادقة تمامًا في تصنيف موثوقية الطاقة وOEE (`MEASURED` / `DERIVED` / `SIMULATOR` / `STALE` / `INSUFFICIENT_DATA` / `NOT_METERED`).
- معزولة بين الفروع ومحصّنة بصلاحيات RBAC وAudit Logging وسياسة **PLC Read-Only**.
