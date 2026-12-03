# تقرير إغلاق المرحلة الثالثة B وتصحيحات سلامة البيانات الصناعية (Phase 3B Closure & Corrections)

## 1. الملاحظات التي تمت مراجعتها والمشكلات التي ثبت وجودها فعليًا

أُعيد فحص الكود المصدري على الفرع `main` ([oee_engine.py](file:///d:/manus/smart%20factor/backend/app/oee_engine.py)، [repositories.py](file:///d:/manus/smart%20factor/backend/app/repositories.py)، [main.py](file:///d:/manus/smart%20factor/backend/app/main.py)، [commercial.py](file:///d:/manus/smart%20factor/backend/app/commercial.py)، [0008_industrial_data_and_oee.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0008_industrial_data_and_oee.py)، وصفحات الواجهة الأمامية)، وثبت وجود **خمس مشكلات هندسية فعلية**:

1. **حساب التوقفات كأرقام مسطحة (Scalars) وتجاهل `unplanned_annotated_sec`:**
   - كان `repositories.py` يجمع التوقفات بـ `SUM(duration_min) * 60` دون قصّها على نافذة التقرير `[window_start, window_end]` أو دمج الأحداث المتداخلة، مما يؤدي إلى احتساب الثانية نفسها أكثر من مرة عند تداخل حدثين أو تضخيم التوقف عند امتداد الحدث خارج النافذة.
   - كان المعامل `unplanned_annotated_sec` يُمرَّر إلى `compute_machine_timeseries_oee_and_energy` ولا يؤثر فعليًا في حساب `Availability` أو `planned_production_time_sec`.
   - كان التوقف المخطط يُطرح من `observed_time_sec` مباشرة حتى لو حدث أثناء وقت التشغيل أو فجوة انقطاع.

2. **ثغرات حساب الطاقة (`energy_kwh_total` والتكامل شبه المنحرف):**
   - كان حساب عداد الطاقة يأخذ `metered_vals[-1] - metered_vals[0]` فقط؛ وهذا يفشل عند إعادة تصفير العداد أثناء النافذة، ولا يميز بين إعادة التصفير الحقيقية (`Reset to 0`) والقفزة التراجعية التالفة (`150 -> 142 kWh`)، ولا يرفض القيم السالبة أو `NaN/Inf`، ولا يتحقق من تبدّل `data_source` أو وجود فجوات اتصال.
   - كان `commercial.py` يحوّل `energy_kwh = None` إلى `0.0` عند نقص البيانات مما يوحي باستهلاك صفري بدلًا من `INSUFFICIENT_DATA`.

3. **حذف التكرارات في المهاجرة `0008` دون أرشفة التعارضات:**
   - كانت `0008_industrial_data_and_oee.py` تنفّذ `DELETE FROM telemetry ...` لإزالة السجلات ذات الطابع المتكرر `(factory_id, machine_id, ts)` قبل إنشاء الفهرس الفريد دون التمييز بين التكرار المطابق (`EXACT_DUPLICATE`) وتعارض القيم (`PAYLOAD_CONFLICT`) ودون أرشفة السجل المتعارض.
   - كان `downgrade()` في `0008` جزئيًا ولم يكن مختبرًا على قاعدة بيانات PostgreSQL فعلية منفصلة.

4. **عدم تفعيل الورديات فعليًا في حساب تقارير OEE:**
   - كان جدول `shifts` محفوظًا في PostgreSQL لكن `GET /api/v1/oee/report` لم يكن يدعم `shift_code` أو `shift_date` أو الورديات التي تعبر منتصف الليل (`22:00 -> 06:00`) أو المنطقة الزمنية المحلية لكل فرع (`timezone_name`) أو خصم الاستراحات المخططة نسبيًا.

5. **نقص تمييز مصدر الموثوقية (Provenance) في الواجهة الأمامية:**
   - كان مكون `RadialGauge` يعرض `0%` عند `value === null`، ولم تكن هناك شارات موحدة تميز صراحةً بين `MEASURED` و`DERIVED` و`SIMULATOR` و`STALE` و`INSUFFICIENT_DATA` و`NOT_METERED`.

---

## 2. الإصلاحات الهندسية المنفذة

### أ. محرك OEE بـ جبر الفترات الزمنية الدقيقة (Half-Open Interval Algebra)
في [oee_engine.py](file:///d:/manus/smart%20factor/backend/app/oee_engine.py):
- تطبيق دوال جبر الفترات (`_merge_intervals`, `_clip_intervals`, `_intersect_intervals`, `_subtract_intervals`) على `[window_start, window_end]`.
- قصّ جميع أحداث التوقف (`started_at`, `ended_at`) على حدود نافذة التقرير ودمج أي أحداث متداخلة قبل التقاطع لمنع احتساب أي ثانية مرتين.
- تقسيم كل ثانية في النافذة إلى فئات متنافية تمامًا تحقق **قانون حفظ الزمن**:
  $$T_{\text{run}} + T_{\text{unplanned}} + T_{\text{planned}} + T_{\text{missing}} + T_{\text{edge}} = T_{\text{window}}$$
  - **فترات التشغيل المرصودة (`RUNNING`):** تُحسب دائمًا ضمن `run_time_sec` ولا تُخصم منها فترات التوقف المخطط.
  - **فترات التوقف المرصودة (`STOP`):** تقاطعها مع `planned_intervals` ← `planned_downtime_sec`، والباقي ← `unplanned_stop_time_sec`.
  - **فجوات انقطاع القياس (`dt > max_gap_sec` أو `DISCONNECTED`):**
    - تقاطعها مع `planned_intervals` ← `planned_downtime_sec`.
    - تقاطع المتبقي مع `unplanned_intervals` (دليل مسجل صراحةً) ← `unplanned_stop_time_sec` (وموثق في `annotated_unplanned_during_gap_sec`).
    - المتبقي دون دليل ← `missing_data_sec` فقط (لا يتحول أبدًا إلى تشغيل أو توقف مؤكد!).
- **المعادلات النهائية ومبرراتها:**
  - $T_{\text{planned\_prod}} = T_{\text{run}} + T_{\text{unplanned}}$
  - $A = \frac{T_{\text{run}}}{T_{\text{planned\_prod}}} \in [0, 1]$ (وبذلك فإن التوقف المخطط لا يرفع الإتاحة فوق 100% أبدًا، والتوقف غير المخطط يخفضها بدقة).
  - $P = \min\left(\frac{t_{\text{ideal}} \times \Delta N_{\text{total}}}{T_{\text{run}}}, 1.0\right)$ مع حفظ `raw_performance_pct` للتدقيق.
  - $Q = \frac{\Delta N_{\text{good}}}{\Delta N_{\text{good}} + \Delta N_{\text{reject}}}$.
  - $\text{OEE} = A \times P \times Q$، وإرجاع `None` + `INSUFFICIENT_DATA` إذا كانت تغطية البيانات `< 20%` أو `< 2` عينة.

### ب. تصحيح حساب الطاقة (`_compute_safe_energy`)
- فحص صلاحية كل قراءة (`math.isfinite` و`>= 0.0`) ورفض القيم السالبة أو `NaN/Inf`.
- **لعداد الطاقة التراكمي (`energy_kwh_total`):**
  - التحقق خطوة بخطوة مع تخطي فجوات الاتصال وتغيّر `data_source`.
  - عند انخفاض القراءة (`e1 < e0`): التمييز بين **إعادة تصفير حقيقية** (`e1 <= max_step_kwh` و`e1 <= max(2.0, 0.20 * e0)`) حيث يُضاف `e1` ويُسجل `meter_resets_detected += 1`، وبين **انخفاض تالف غير منطقي** (مثل `150 -> 142 kWh`) حيث يُرفض العداد وتُرجع النتيجة `energy_kwh = None` مع `energy_source = "METER_ANOMALY_REJECTED"` و`INSUFFICIENT_DATA`.
- **للتكامل شبه المنحرف للقدرة (`power_kw`):**
  - استبعاد فجوات الانقطاع وتبدّل المصدر ورفض القراءات السالبة بدلًا من تقريبها للصفر.
  - عند عدم كفاية الفترات الصالحة أو التغطية `< 20%` ← إرجاع `None` و`INSUFFICIENT_DATA` (وكذلك في `commercial.py` بدلًا من `0.0 kWh`).

### ج. حماية بيانات Telemetry والمهاجرة `0009` + تحديث `0008`
- إنشاء جدول **`telemetry_dedup_archive`** (في كل من [0008_industrial_data_and_oee.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0008_industrial_data_and_oee.py) للترقيات من `0007` و[0009_phase3b_closure_integrity.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0009_phase3b_closure_integrity.py) لقواعد البيانات القائمة).
- **سياسة معالجة التكرارات والتعارض:**
  - عند وجود طابع زمني مكرر `(factory_id, machine_id, ts)` أثناء المهاجرة أو أثناء الاستقبال الحي في `db_write_raw`، تُقارن حقول القياس (`state_desc`, `status`, `total_count`, `good_count`, `reject_count`, `power_kw`, `current_a`, `voltage_v`, `pf`, `temp_c`, `energy_kwh_total`).
  - يُحفظ السجل الزائد كاملًا في `telemetry_dedup_archive` بصيغة `JSONB` مع تصنيف `EXACT_DUPLICATE` أو `PAYLOAD_CONFLICT`.
- إضافة `branches.timezone_name` (مع تعيين `Africa/Cairo` لفرع `f1` و`UTC` كقيمة افتراضية عامة) وإضافة `downtime_events.started_at` و`ended_at` مع تعبئة غير هدامة للسجلات السابقة.
- **قابلية التراجع (`downgrade()`):**
  - `0009 -> 0008` يعكس إضافة `ix_downtime_events_branch_window` و`started_at`/`ended_at` و`timezone_name` بأمان تام.
  - `0008 -> 0007` يعكس الفهارس وجدول `shifts` والأعمدة الاختيارية، مع **الإبقاء المتعمّد على `telemetry_dedup_archive`** حتى لا تُفقد أدلة التعارض المؤرشفة، وعدم فرض إعادة المفاتيح الأحادية عند وجود فروع متعددة متصادمة المعرفات.

### د. تفعيل الورديات والمنطقة الزمنية في تقارير OEE
- تنفيذ `resolve_shift_window()` و`compute_shift_break_overlap_sec()` باستخدام `zoneinfo.ZoneInfo` القياسية:
  - دعم الورديات العادية والورديات العابرة لمنتصف الليل (`end_time_local <= start_time_local` ← اليوم التالي محليًا ثم التحويل لـ UTC).
  - خصم الاستراحات المخططة (`planned_break_min`) نسبيًا للجزء المتداخل مع نافذة التقرير دون ازدواجية مع التوقفات المخططة المسجلة ودون الخصم من وقت التشغيل.
  - تفعيل `GET /api/v1/oee/report?shift_code=...&shift_date=...` مع عزل صارم للفروع (`404` عند طلب وردية فرع آخر).

### هـ. تحديثات الواجهة الأمامية
- إضافة شارة `ProvenanceBadge` وتصحيح `RadialGauge` (لعرض `—` بدلًا من `0%` عند `null`) في [UiPrimitives.jsx](file:///d:/manus/smart%20factor/frontend/src/components/UiPrimitives.jsx).
- عرض شارات الموثوقية ومصدر البيانات (`MEASURED` / `DERIVED` / `SIMULATOR` / `STALE` / `INSUFFICIENT_DATA` / `NOT_METERED`) في [DashboardPage.jsx](file:///d:/manus/smart%20factor/frontend/src/pages/DashboardPage.jsx) و[EnergyPage.jsx](file:///d:/manus/smart%20factor/frontend/src/pages/EnergyPage.jsx) و[ProductionOeePage.jsx](file:///d:/manus/smart%20factor/frontend/src/pages/ProductionOeePage.jsx).
- إضافة محدد الوردية والتاريخ في تبويب OEE داخل [ProductionOeePage.jsx](file:///d:/manus/smart%20factor/frontend/src/pages/ProductionOeePage.jsx) للاتصال المباشر بـ `GET /api/v1/oee/report`.

---

## 3. نتائج الاختبارات الفعلية وأوامر تشغيلها

تم التنفيذ الفعلي على الخادم التجريبي `smart-factor-lab-01` مقابل **PostgreSQL 16** الحقيقي:

1. **بناء الحاويات وProduction Build للواجهة (Vite):**
   - الأمر: `docker compose build backend frontend && docker compose up -d backend frontend`
   - النتيجة: نجاح بناء `smart-factor-backend` و`smart-factor-frontend` (`vite build` دون أخطاء).
2. **ترقية قاعدة البيانات الحية:**
   - الأمر: `docker exec sf-backend alembic upgrade head`
   - النتيجة: نجاح الترقية إلى `0009_phase3b_closure_integrity` دون فقدان أي بيانات.
3. **مجموعة اختبارات `pytest` الكاملة (تشمل جميع سيناريوهات Phase 3A وPhase 3B و15 سيناريو الإغلاق):**
   - الأمر: `docker exec sf-backend pytest -v`
   - النتيجة الفعلية: **`26 passed, 5 warnings in 38.01s`** (`0 failed`, `0 skipped`).
   - تشمل 6 مجموعات اختبار جديدة في [test_phase3b_closure_integrity.py](file:///d:/manus/smart%20factor/backend/tests/test_phase3b_closure_integrity.py) تغطي السيناريوهات 1 إلى 15 بالكامل، بما فيها:
     - إنشاء قاعدة بيانات اختبار PostgreSQL 16 منفصلة تمامًا (`sf_mig_test_*`)، الترقية إلى `0007`، زرع سجل تكرار مطابق (`EXACT_DUPLICATE`) وسجل تعارض قيم (`PAYLOAD_CONFLICT`)، الترقية إلى `head` (`0008 -> 0009`)، التحقق من بقاء السجلين الفريدين وأرشفة التعارضين، ثم اختبار **`alembic downgrade 0007_composite_branch_keys`** وإعادة الترقية إلى `head` بنجاح تام، ثم حذف قاعدة بيانات الاختبار المؤقتة.

---

## 4. ما أصبح موثوقًا وما لا يزال يحتاج أجهزة حقيقية والمخاطر المتبقية

- **أصبح موثوقًا ومثبتًا بالاختبارات:** جبر الفترات الزمنية لـ OEE وحفظ الزمن (`error == 0.0`)، منع الازدواجية في التوقفات، حساب الطاقة الآمن ضد إعادة التصفير والقراءات التالفة والفجوات، أرشفة تعارضات `telemetry` دون حذف صامت، حساب تقارير OEE حسب ورديات ومنطقة زمنية مستقلة لكل فرع، وعزل الفروع وRBAC وAudit Logging.
- **ما لا يزال يحتاج أجهزة ميدانية حقيقية:**
  - قراءات PLC حقيقية (OPC UA / Modbus TCP / S7 Read-Only) بدلًا من محاكي Node-RED Tab 1 (والذي يظهر الآن صراحةً بشارة `SIMULATOR`).
  - عدادات طاقة 3-Phase فعلية لتعبئة `voltage_l1_v..l3` و`current_l1_a..l3` و`energy_kwh_total` (وتظهر الآن صراحةً بشارة `NOT METERED`).
  - حساس UPS فعلي، وجدول حركات مخزون لقطع الغيار (`Spare Parts`).
- **المخاطر المتبقية بصراحة:**
  - ما زالت هناك 5 تحذيرات `DeprecationWarning` من FastAPI حول `@app.on_event("startup"/"shutdown")` (تُعالج بالانتقال إلى `lifespan` و`psycopg_pool`).
  - في حال وجود بيانات تيليمتري تاريخية متكررة أُزيلت بالفعل أثناء التشغيل السابق لـ `0008` قبل هذا التصحيح، فإن الأرشفة تحمي جميع الترقيات الجديدة وجميع عمليات الإدخال الحية المستقبلية (`runtime_ingest`).
  - الواجهة الأمامية تم التحقق من بنائها الإنتاجي (`vite build`) وتشغيلها في حاوية Nginx، ولم تُجرَ اختبارات E2E آلية للمتصفح (Playwright) في هذه المهمة.

---

## 5. التوصية الفنية للمرحلة التالية (Phase 3C)

1. تنفيذ **التكامل الميداني Read-Only مع PLC وعدادات الطاقة الحقيقية** (OPC UA / Modbus TCP / S7) وتحديد `data_source = 'plc'` / `'meter'` مع تعطيل محاكي المختبر في بيئة الإنتاج.
2. بناء **محولات ERP الفعلية** (Odoo / ERPNext) لمزامنة أوامر التشغيل ونتائج الإنتاج الموثّقة.
3. الترقية إلى FastAPI `lifespan` و`psycopg_pool` وتشديد أمان محرر Node-RED.
