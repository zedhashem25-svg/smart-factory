# تقرير المرحلة الثالثة B – سلامة البيانات الصناعية وحساب OEE الحقيقي (Phase 3B)

## 1. الوضع السابق والمشكلات المكتشفة

قبل بدء Phase 3B، أظهر فحص الكود المصدري (`backend/app/commercial.py`، `backend/app/enterprise.py`، `backend/app/main.py`، `backend/app/repositories.py`) وجود عدة ثغرات في موثوقية البيانات الصناعية والمؤشرات التشغيلية:

1. **حسابات OEE لحظية ومختلقة:**
   - كان حساب `Availability` يعتمد فقط على نسبة الماكينات التي حالتها الحالية `RUN` في آخر عينة، وليس على الزمن التشغيلي الفعلي عبر السلسلة الزمنية (`telemetry`).
   - كانت `Performance` تُحسب من مقارنة معدل لحظي (`rate_mpm`) بدلاً من الوحدات المنتجة فعليًا عبر نافذة زمنية.
   - كانت `Quality` تُحسب من آخر قراءة للعداد (`good_count` / `total_count`) مما يخلط الإنتاج التاريخي القديم مع إنتاج الوردية الحالية ويفشل عند إعادة تصفير عدادات الـ PLC.
   - عند نقص البيانات، كانت الواجهة تعرض أرقامًا مشتقة بدلاً من الإبلاغ الصريح عن عدم كفاية البيانات.

2. **حسابات الطاقة وتوازن الفازات الثلاثة (3-Phase) غير حقيقية:**
   - كان `commercial.py` يضيف قيمًا ابتدائية ثابتة للـ `kWh` (مثل `118.4` و`94.2`) مع تقديرات تقريبية بدلاً من التكامل الزمني الحقيقي للقدرة (`kW`) أو قراءة عداد `energy_kwh_total`.
   - كان `enterprise.py` يولّد قيم الفازات الثلاثة `L1 / L2 / L3` بمعادلات صناعية مفترضة (مثل `v_line - 0.6` و`i_total * 0.985`) ويضع نسب عدم اتزان ثابتة (`0.3%` و`1.3%`) رغم عدم وجود عداد 3-Phase فعلي متصل.

3. **غياب التمييز بين التوقف المخطط وغير المخطط والورديات القابلة للتهيئة:**
   - جدول `downtime_events` لم يكن يميز بين `PLANNED` (صيانة مجدولة/تغيير قالب/توقف وردية) و`UNPLANNED` (أعطال مفاجئة)، ولم يكن يحمي من تكرار تسجيل نفس الحدث (`event_key`).
   - لم يكن هناك جدول ورديات (`shifts`) قابل للتهيئة لكل فرع.

4. **بيانات مرجعية صناعية محفوظة في الذاكرة فقط:**
   - `machine_profiles` و`assets_registry` و`alarm_rules` كانت تُعرّف في قواميس داخل الذاكرة في `enterprise.py`، مما يؤدي إلى فقدان أي تعديلات عند إعادة تشغيل الـ Backend، ولم تكن معزولة بمفاتيح مركبة مع `branch_id`.

5. **عدم حماية السلسلة الزمنية من العينات المكررة أو فجوات الانقطاع:**
   - جدول `telemetry` لم يكن يمنع تكرار نفس الطابع الزمني `(factory_id, machine_id, ts)` عند إعادة الإرسال (MQTT QoS 1 / Replay)، ولم تكن هناك معالجة صريحة للفجوات الزمنية الطويلة عند انقطاع الاتصال.

---

## 2. القرارات الهندسية وأسبابها

- **محرك OEE وطاقة مستقل وقابل للتدقيق (`backend/app/oee_engine.py`):**
  فصل المعادلات الصناعية في وحدة نقية (`pure functions`) تستقبل عينات السلسلة الزمنية وفترات التوقف المخطط وغير المخطط وتعيد تفصيلًا رقميًا كاملًا (`observed_sec`, `run_sec`, `planned_downtime_sec`, `unplanned_downtime_sec`, `missing_data_sec`, `planned_production_sec`, `delta_total`, `delta_good`, `delta_reject`, `oee_reliability`)، مما يسمح باختبارها بدقة وإثبات مصدر كل رقم معروض في الواجهة.

- **مهاجرة غير هدامة بالكامل (`0008_industrial_data_and_oee.py`):**
  تنظيف أي تكرارات قائمة في `telemetry` قبل إضافة الفهرس الفريد `uq_telemetry_branch_machine_ts`، وترقية الجداول المرجعية (`machine_profiles`, `assets_registry`, `alarm_rules`) إلى مفاتيح أساسية مركبة تبدأ بـ `branch_id` مع الحفاظ التام على البيانات الحالية.

- **الشفافية الصناعية (Honest Metering & Data Gaps):**
  - أي فجوة زمنية تتجاوز `max_gap_sec` (افتراضيًا `60` ثانية) أو عينة بحالة `DISCONNECTED` تُصنَّف ضمن `missing_data_sec` ولا تُحسب أبدًا كوقت تشغيل أو إنتاج.
  - عند غياب قراءات الفازات الثلاثة (`voltage_l1_v..l3`, `current_l1_a..l3`) يُرجع النظام `None` و`three_phase_metered: false` وتعرض الواجهة `Not Metered / غير مقاس` بدلاً من اختلاق أرقام.
  - عند عدم وجود وقت تشغيل أو بيانات كافية في النافذة الزمنية، يُرجع المحرك `oee: None` مع تصنيف `INSUFFICIENT_DATA`.

- **الحفاظ الكامل على سياسات Phase 3A:**
  - الإبقاء الصارم على سياسة **PLC Read-Only** (لا توجد أي كتابة على الـ PLC).
  - عزل كامل للفروع على مستوى الاستعلام والمفاتيح المركبة في `repositories.py`.
  - حماية جميع واجهات التعديل الجديدة بصلاحيات RBAC وتسجيلها في `audit_logs`.

---

## 3. التغييرات في قاعدة البيانات والمهاجرات

تم إنشاء المهاجرة [0008_industrial_data_and_oee.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0008_industrial_data_and_oee.py) (تتبع `0007_composite_branch_keys`):

1. **جدول `telemetry`:**
   - إضافة الأعمدة الاختيارية: `data_source`, `voltage_l1_v`, `voltage_l2_v`, `voltage_l3_v`, `current_l1_a`, `current_l2_a`, `current_l3_a`, `energy_kwh_total`.
   - إزالة التكرارات الدقيقة على `(factory_id, machine_id, ts)` ثم إنشاء الفهرس الفريد `uq_telemetry_branch_machine_ts` وفهرس الاستعلام الزمني `ix_telemetry_factory_machine_ts`.
   - تعديل `db_write_raw` في `main.py` لاستخدام `ON CONFLICT (factory_id, machine_id, ts) DO NOTHING`.

2. **جدول `shifts` (جديد):**
   - مفتاح أساسي مركب `(branch_id, shift_code)` مع `name`, `start_time`, `end_time`, `planned_break_min`, `is_active`, `created_at`, `updated_at`.
   - تهيئة ثلاث ورديات قياسية لفرع `f1` (`SHIFT-1`, `SHIFT-2`, `SHIFT-3`) عبر `ON CONFLICT DO NOTHING`.

3. **جدول `downtime_events`:**
   - إضافة `downtime_type` (`UNPLANNED` افتراضيًا، ويدعم `PLANNED`)، و`work_order_code`، و`event_key`.
   - إضافة فهرس فريد جزئي `uq_downtime_events_branch_key` على `(branch_id, event_key) WHERE event_key IS NOT NULL` لمنع تكرار نفس حدث التوقف.

4. **ترقية الجداول المرجعية الصناعية لمفاتيح مركبة مع `branch_id`:**
   - `machine_profiles`: المفتاح الأساسي `(branch_id, machine_id)`.
   - `assets_registry`: المفتاح الأساسي `(branch_id, asset_id)`.
   - `alarm_rules`: المفتاح الأساسي `(branch_id, rule_id)`.

---

## 4. المعادلات الصناعية ومصادر بياناتها

المنفذة في [oee_engine.py](file:///d:/manus/smart%20factor/backend/app/oee_engine.py):

### أ. مؤشرات OEE على نافذة زمنية `[window_start, window_end]`

1. **تصفية العينات وترتيبها وإزالة التكرار:**
   - تُقبل فقط العينات الواقعة داخل `[window_start, window_end]` وتُرتّب زمنيًا وتُحذف الطوابع المكررة.
2. **تصنيف الفترات الزمنية (`dt` بين عينتين متتاليتين):**
   - إذا كانت `dt > max_gap_sec` (60 ثانية) أو حالة العينة `DISCONNECTED` ← تُضاف إلى `missing_data_sec`.
   - إذا كانت الحالة `RUN` ← تُضاف إلى `run_sec`.
   - بخلاف ذلك ← تُضاف إلى `non_run_sec` (تُوزّع مع سجلات `downtime_events` إلى `planned_downtime_sec` و`unplanned_downtime_sec`).
3. **الوقت الإنتاجي المخطط (Planned Production Time):**
   $$T_{\text{planned}} = \max(T_{\text{observed}} - T_{\text{planned\_downtime}},\ 0)$$
4. **الإتاحة (Availability):**
   $$A = \frac{T_{\text{run}}}{T_{\text{planned}}} \quad (\text{إذا كان } T_{\text{planned}} > 0)$$
5. **حساب الإنتاج الآمن ضد إعادة تصفير العداد (Counter-Reset-Safe Delta):**
   - لكل فترتين متتاليتين داخل نفس الاتصال الصالح: إذا كان `curr >= prev` يُضاف `curr - prev`، وإذا انخفض العداد (PLC Reset) يُضاف `curr` فقط دون قيم سالبة.
6. **الأداء (Performance):**
   $$P = \min\left(\frac{t_{\text{ideal\_cycle}} \times \Delta N_{\text{total}}}{T_{\text{run}}},\ 1.0\right) \quad (\text{مع تسجيل الأداء الخام للتدقيق})$$
7. **الجودة (Quality):**
   $$Q = \frac{\Delta N_{\text{good}}}{\Delta N_{\text{good}} + \Delta N_{\text{reject}}}$$
8. **الكفاءة الكلية (OEE):**
   $$\text{OEE} = A \times P \times Q$$
   - إذا لم تتوفر بيانات كافية (`T_planned == 0` أو غياب عينات صالحة) يُرجع النظام `None` مع `oee_reliability = "INSUFFICIENT_DATA"`.

### ب. حساب الطاقة (Trapezoidal Integration & Metered Totalizer)

- إذا توفرت قراءات عداد تراكمي `energy_kwh_total`: تُحسب الطاقة من فرق العداد الآمن ضد إعادة التصفير.
- وإلا تُحسب بالتكامل شبه المنحرف (Trapezoidal Rule) للقدرة الفعالة `power_kw` على الفترات الصالحة فقط (مع استبعاد فجوات الانقطاع):
  $$E_{\text{kWh}} = \sum \frac{P_{i-1} + P_i}{2} \times \frac{\Delta t_i}{3600}$$

### ج. عدم اتزان الفازات الثلاثة (IEEE / NEMA 3-Phase Imbalance)

- لا يُحسب إلا عند توفر قراءات فعلية لـ `L1, L2, L3`:
  $$\text{Imbalance \%} = \frac{\max(|X_1 - \bar{X}|, |X_2 - \bar{X}|, |X_3 - \bar{X}|)}{\bar{X}} \times 100$$
- وعند غياب القراءات يُرجع النظام `None` و`three_phase_metered = false`.

---

## 5. واجهات الـ API والواجهة الأمامية

### واجهات API الجديدة والمحدّثة (`backend/app/main.py`)
- `GET /api/v1/oee/report` — تقرير OEE والطاقة التفصيلي القابل للتدقيق حسب النافذة الزمنية (`window_minutes`) أو الوردية.
- `GET/POST /api/v1/shifts` — إدارة الورديات لكل فرع (محمي بـ RBAC + Audit Log).
- `GET/POST /api/v1/machine-profiles` — إدارة ملفات تعريف الماكينات وزمن الدورة المثالي (`ideal_cycle_sec`) في PostgreSQL.
- `GET/POST/DELETE /api/v1/assets` — إدارة سجل الأصول في PostgreSQL.
- `GET/POST/DELETE /api/v1/alarm-rules` — إدارة قواعد الإنذارات في PostgreSQL.
- ربط `GET /api/v1/enterprise/suite` و`GET /api/v1/dashboard/commercial` و`GET /api/v1/summary` بمحرك OEE والطاقة الحقيقي (`_compute_branch_oee_bundle`).

### تحديثات الواجهة الأمامية (تعديلات محدودة ومحافظة على تصميم Phase 2)
- [Modals.jsx](file:///d:/manus/smart%20factor/frontend/src/components/Modals.jsx): إضافة اختيار نوع التوقف (`UNPLANNED` / `PLANNED`) في نافذة تسجيل التوقف.
- [ProductionOeePage.jsx](file:///d:/manus/smart%20factor/frontend/src/pages/ProductionOeePage.jsx): إضافة بطاقة تفصيل تدقيق OEE (`Run Time`, `Planned Prod. Time`, `Planned/Unplanned Downtime`, `Missing Data Gap`, وشارة `oee_reliability`).
- [EnergyPage.jsx](file:///d:/manus/smart%20factor/frontend/src/pages/EnergyPage.jsx): تحديث بيان مصدر الحساب إلى التكامل الزمني شبه المنحرف وعرض `Not Metered / غير مقاس` لفازات `L1/L2/L3` عند غياب العداد.
- [DashboardPage.jsx](file:///d:/manus/smart%20factor/frontend/src/pages/DashboardPage.jsx): عرض شارة `oee_reliability` وعلامة `—` بدلًا من رقم مختلق عند عدم توفر بيانات كافية.
- [MaintenanceAssetsPage.jsx](file:///d:/manus/smart%20factor/frontend/src/pages/MaintenanceAssetsPage.jsx) و[AlarmsPage.jsx](file:///d:/manus/smart%20factor/frontend/src/pages/AlarmsPage.jsx): تحديث شارات التخزين إلى `PostgreSQL` مع الإبقاء الصادق على وصف كتالوج قطع الغيار كعرض قراءة فقط.

---

## 6. ما أصبح حقيقيًا وما لا يزال يحتاج أجهزة أو تكاملًا إضافيًا

| المجال | الوضع بعد Phase 3B | المتبقي للتشغيل الميداني الكامل |
|---|---|---|
| **حساب OEE (A/P/Q)** | حقيقي بالكامل من السلسلة الزمنية في PostgreSQL مع معالجة الفجوات وتصفير العدادات | ضبط `ideal_cycle_sec` لكل منتج/أمر تشغيل عند ربط الـ PLC الحقيقي |
| **الطاقة (`kWh`)** | حقيقي بالتكامل الزمني شبه المنحرف أو قراءة `energy_kwh_total` | ربط عدادات الطاقة الميدانية (Modbus/MQTT) لتزويد `energy_kwh_total` مباشرة |
| **فازات الطاقة (3-Phase)** | صادق 100% — يعرض `Not Metered` عند غياب القراءات ويحسب IEEE/NEMA عند توفرها | تركيب/ربط عداد 3-Phase يرسل `voltage_l1_v..l3` و`current_l1_a..l3` |
| **التوقف المخطط/غير المخطط والورديات** | محفوظ فعليًا في PostgreSQL مع منع التكرار (`event_key`) وعزل الفروع | استكمال ربط أسباب التوقف التلقائية من إشارات أعطال الـ PLC |
| **البيانات المرجعية (`profiles`, `assets`, `alarm_rules`, `shifts`)** | محفوظة فعليًا في PostgreSQL وتصمد أمام إعادة التشغيل مع RBAC وAudit | تطوير إدارة مخزون وحركات قطع الغيار (`Spare Parts`) كجدول فعلي لاحقًا |
| **مصدر القياسات (Telemetry Source)** | البنية تدعم `data_source` وتمنع التكرار وتكتشف الانقطاع | في بيئة المختبر ما زال محاكي Node-RED Tab 1 نشطًا؛ يلزم استبداله بقراءة PLC حقيقية (OPC UA / S7 / Modbus Read-Only) عند التركيب الميداني |
| **حالة UPS والبطارية** | معروضة كبيانات مراقبة أولية | ربط حساس SNMP / Modbus حقيقي لوحدة UPS |
| **مزامنة ERP** | جدول وأوامر تشغيل محلية في PostgreSQL | تنفيذ محولات Odoo / ERPNext الفعلية في Phase 3C |

---

## 7. الاختبارات المنفذة ونتائجها الفعلية

تم تنفيذ جميع الاختبارات فعليًا على الخادم التجريبي `smart-factor-lab-01` مقابل **PostgreSQL 16** الحي والحاويات الفعلية:

1. **مهاجرة قاعدة البيانات (Alembic):**
   - `Running upgrade 0007_composite_branch_keys -> 0008_industrial_data_and_oee` — **نجحت بالكامل دون فقدان بيانات**.
2. **بناء الواجهة الأمامية (Vite Production Build):**
   - `✓ 35 modules transformed`, `dist/assets/index-CKKIN0MI.css` (`17.45 kB`), `dist/assets/index-CSFPD5eR.js` (`329.89 kB`), `✓ built in 2.69s` — **نجح دون أخطاء**.
3. **اختبارات Backend الشاملة (`docker exec sf-backend pytest -v`):**
   - النتيجة الفعلية: **`20 passed, 5 warnings in 24.85s`** (`0 failed`, `0 skipped`).
   - تشمل 16 اختبارًا سابقًا (أمان Phase 3A وعزل الفروع والـ Lockout والـ Rate Limiting) بالإضافة إلى 4 اختبارات جديدة في [test_phase3b_industrial_oee.py](file:///d:/manus/smart%20factor/backend/tests/test_phase3b_industrial_oee.py):
     - التحقق من حسابات محرك OEE مع التوقف المخطط/غير المخطط، فجوات الانقطاع، إعادة تصفير العدادات، التكامل شبه المنحرف للطاقة، وقياس عدم اتزان الفازات الثلاثة (مقاس وغير مقاس).
     - التحقق من منع تكرار عينات `telemetry` ومنع تكرار أحداث `downtime_events` عبر `event_key` على PostgreSQL 16 الفعلي.
     - التحقق من استمرارية البيانات المرجعية (`shifts`, `machine_profiles`, `assets_registry`, `alarm_rules`) وعزلها بين الفروع وحمايتها بصلاحيات RBAC وتسجيلها في `audit_logs`.
     - التحقق من واجهة `GET /api/v1/oee/report` وعدم اختلاق قيم 3-Phase أو OEE عند غياب البيانات.
4. **اختبار الصمود بعد إعادة التشغيل (`docker compose restart backend`):**
   - تم التحقق من استعادة السجلات مباشرة من PostgreSQL 16: `shifts=3`, `profiles=5`, `assets=6`, `rules=5`.

---

## 8. القيود والمخاطر المتبقية

- **تحذيرات الإيقاف التدريجي في FastAPI:** ما زالت هناك 5 تحذيرات متعلقة باستخدام `@app.on_event("startup"/"shutdown")`؛ يُنصح بالانتقال إلى `lifespan` و`psycopg_pool` في مرحلة لاحقة.
- **اعتماد بيئة المختبر على محاكي Node-RED:** طالما أن Tab 1 يعمل في بيئة المختبر، فإن البيانات الداخلة تبقى تجريبية (`SIMULATOR`) حتى يتم التحويل إلى قراءة PLC حقيقية في المصنع.
- **مخزون قطع الغيار (`Spare Parts`):** لا يزال كتالوجًا للعرض فقط ولم يُحوَّل بعد إلى جدول حركات مخزنية.
- **تكامل ERP والمزامنة متعددة الفروع:** مؤجلة عمدًا للمراحل التالية وفق الخطة.

---

## 9. الخطوات المنطقية التالية (Phase 3C)

1. **التكامل الميداني الحقيقي مع PLC وعدادات الطاقة (Read-Only):** تعطيل محاكي Node-RED في بيئة الإنتاج، وتفعيل قراءة حقيقية عبر OPC UA / Modbus TCP / S7 مع تسجيل `data_source` الفعلي وعدادات 3-Phase.
2. **محولات ERP الفعلية:** بناء تكامل حقيقي قابل للتوسع مع Odoo / ERPNext لمزامنة أوامر التشغيل والإنتاج الفعلي بدلاً من الاستجابة التجريبية الحالية.
3. **تحصين Node-RED وتحديث `lifespan`:** إغلاق تحذيرات FastAPI وتفعيل تجميع اتصالات `psycopg_pool` وتشديد صلاحيات محرر Node-RED.
