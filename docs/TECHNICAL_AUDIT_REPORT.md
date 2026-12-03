# التقرير الفني الشامل لمراجعة مشروع Smart Factory (MINJ Stack)

**تاريخ المراجعة:** 2026-12-03  
**نطاق المراجعة:** النسخة المحلية الكاملة لمشروع Smart Factory (`backend/`، `frontend/`، `deploy/`، `docker-compose.yml`، وهجرات قاعدة البيانات `alembic/` والاختبارات).  
**نوع المراجعة:** فحص فعلي للكود المصدري والإعدادات (Code-Level Audit) + اختبارات وفحوص آمنة متاحة محليًا، دون تعديل أي ملف برمجي أو إعدادات تشغيلية.

---

## 1. الملخص التنفيذي لحالة المشروع (Executive Summary)

يمثل مشروع **Smart Factory (MINJ Stack v2.0)** في حالته الحالية **نموذجًا أوليًا متقدمًا للعرض المعملي (Interactive Lab Prototype / Demo MVP)** بواجهة عربية/إنجليزية واسعة (11 وحدة وظيفية)، وبنية أولية جيدة لفصل طبقة الاستقبال (MQTT + FastAPI + PostgreSQL + VictoriaMetrics + SQLite Spool).

**الحكم الفني العام:** **غير جاهز حاليًا للاعتماد التجاري أو النشر في بيئة مصنع إنتاجي حقيقي (Not Production / Commercial Ready)**، وذلك لوجود فجوة كبيرة جدًا بين ما تعرضه الواجهة والوثائق وبين ما هو منفذ فعليًا في الكود.

### أبرز الخلاصات الحرجة
1. **وهم استمرارية البيانات (Persistence Mirage):** على الرغم من وجود 4 ملفات Alembic Migrations تنشئ **13 جدولًا** في PostgreSQL، فإن التطبيق فعليًا يقرأ ويكتب في **جدولين فقط** (`telemetry` و`audit_logs`). أما الجداول الـ 11 الأخرى (أوامر الشغل، التوقفات، التنبيهات، CMMS، الأصول، موصلات ERP، سجلات المزامنة، قواعد الإنذار، أوامر التحكم، ملفات الماكينات، المصانع) فهي **مخزنة في ذاكرة Python فقط (In-Memory)** بقيم أولية ثابتة، **وتُفقد بالكامل عند كل إعادة تشغيل**.
2. **ثغرات أمنية حرجة تمنع أي نشر تجاري:**
   - مفاتيح RBAC (`sf-operator-lab-key`، `sf-eng-lab-key`، `sf-maint-lab-key`) **مكتوبة صراحةً داخل كود الواجهة الأمامية (`frontend/src/App.jsx`)**، ولا يوجد نظام تسجيل دخول حقيقي (Login / JWT / Session).
   - نقطة النهاية العامة `/api/v1/enterprise/suite` **غير محمية بمصادقة** وتسرّب `audit_logs` بالكامل (تجاوز كامل لصلاحية `audit:read`).
   - نقطة النهاية `/api/v1/telemetry` و`/api/v1/alerts/{id}/ack` و`/ws` و`/api/v1/reports/shift.csv` جميعها **غير محمية بمصادقة**.
   - كلمات مرور معملية ثابتة (`change-me-lab`) في `docker-compose.yml` والكود وGrafana، ومنافذ داخلية مكشوفة على `0.0.0.0` (`8000`، `1880`، `8883`).
3. **عدم دقة حسابات OEE والطاقة والاعتمادية:**
   - حساب الإتاحة (Availability) في `/api/v1/summary` و`/api/v1/dashboard/commercial` يعتمد على **لقطة لحظية واحدة** لكل ماكينة (100% إذا كانت RUNNING و0% خلاف ذلك)، وليس على زمن التشغيل الفعلي داخل الوردية.
   - حسابات استهلاك الطاقة (`kWh`) والجهد/التيار ثلاثي الأطوار (`L1/L2/L3`) و`MTBF/MTTR` تعتمد على **قيم ابتدائية ثابتة ومعادلات اصطناعية تقريبية** وليست قياسات حقيقية متكاملة زمنيًا.
4. **تكامل ERP صوري ومرتبط بـ Dynamics AX:** دالة `trigger_erp_sync()` لا تجري **أي اتصال شبكي حقيقي** مع أي نظام ERP (تضيف سجل `SUCCESS` وهمي في الذاكرة فقط). كما أن مسميات وأكواد `Dynamics AX` (`AX-WO-*`، `smart-factor-shift-report-ax.csv`) ما تزال متداخلة داخل النواة بدلاً من نموذج محايد يدعم Odoo وERPNext وغيرها بالتساوي.
5. **مصدر البيانات الافتراضي محاكي عشوائي:** تدفق Node-RED النشط افتراضيًا (`tab-minj`) هو محاكي JavaScript يعتمد على `Math.random()`، بينما قوالب PLC الحقيقية معطلة افتراضيًا (`disabled: true`)، ولا توجد ملفات أو سكربتات تهيئة لأسرار Mosquitto وNode-RED، مما يجعل `docker compose up` يفشل في بيئة نظيفة.

### تمييز نتائج التنفيذ الفعلي عن التحليل الساكن
| نوع الفحص | الحالة | التفاصيل الدقيقة |
| :--- | :--- | :--- |
| فحص النحو البرمجي (`python -m py_compile`) لـ 6 ملفات Backend | **نُفّذ ونجح** | لا توجد أخطاء نحوية في `main.py`, `rbac.py`, `protocols.py`, `commercial.py`, `enterprise.py`, `test_oee_and_protocols.py`. |
| التحقق من صحة ملفات JSON وYAML (`flows.json`, `docker-compose.yml`, `datasources.yml`, `package.json`) | **نُفّذ ونجح** | جميع الملفات صالحة بنيويًا (Valid JSON/YAML). |
| اختبار وحدات Python الخالصة (`protocols.py` و`calculate_factory_roi`) عبر `python -B -c` | **نُفّذ ونجح** | فك ترميز Modbus FC03 وS7 DB100 نجح، وحظر 5/5 أكواد كتابة Modbus و3/3 عمليات كتابة/مناطق غير DB في S7 نجح، وحاسبة ROI أعادت فترة استرداد `4.16` شهر. |
| تشغيل `pytest` (`backend/tests/test_oee_and_protocols.py`) | **تعذّر التنفيذ محليًا** | بيئة Windows المحلية تحتوي على Python 3.12.10 بدون تثبيت `pytest` أو `fastapi` أو `pydantic` أو `psycopg` أو `httpx`. |
| بناء الواجهة (`npm run build`) وتشغيل الحاويات (`docker compose`) | **تعذّر التنفيذ محليًا** | أدوات `node` و`npm` و`docker` غير مثبتة في مسار النظام المحلي (`PATH`). جميع ملاحظات الواجهة وDocker والتشغيل مبنية على **تحليل ساكن مباشر للكود والإعدادات**. |

---

## 2. وصف البنية التقنية الحالية (Current Technical Architecture)

يتكون النظام وفقًا لملف `docker-compose.yml` والكود المصدري من 7 خدمات داخل شبكة Docker باسم `sf-internal`:

```text
[Node-RED (nodered/node-red:latest :1880)]
   ├─ Tab 1 (Active): محاكي عشوائي لـ 5 ماكينات (M-001..M-005)
   └─ Tab 2 (Disabled): قالبان للقراءة فقط (Siemens S7 DB100 / Modbus FC03)
          │ MQTTS (TLS 8883, QoS 1)
          ▼
[Eclipse Mosquitto 2 (:8883)] ──► (passwd / acl / certs غير موجودة في المستودع)
          │ Subscribe: factory/+/line/+/machine/+/telemetry
          ▼
[FastAPI Backend (Python 3.12, Uvicorn :8000)]
   ├─ PostgreSQL 16 (يكتب فعليًا في telemetry و audit_logs فقط)
   ├─ VictoriaMetrics (:8428, retention 30d عبر /api/v1/import/prometheus)
   ├─ SQLite Spool (/var/lib/smartfactor/spool.db لإعادة المحاولة)
   ├─ In-Memory State (latest, counts, CommercialStore, EnterpriseEngine)
   └─ WebSocket (/ws) + REST API (/api/v1/*)
          │
          ▼
[Nginx 1.27 Reverse Proxy (:3000 HTTP / :3443 HTTPS)] ──► React + Vite SPA (App.jsx)
[Grafana OSS (:3001, profile: engineering)] ──► VictoriaMetrics + PostgreSQL
```

### مكونات الكود الأساسية
- **Backend (`backend/app/`):**
  - `main.py` (980 سطرًا): نقاط API، عميل MQTT، `SpoolBuffer`، `ConnectionHub`، `compute_oee_metrics`، `apply_stale_watchdog`، `handle_gateway_lwt`.
  - `rbac.py` (198 سطرًا): 5 أدوار صناعية (`operator`, `maintenance_tech`, `production_eng`, `plant_manager`, `system_admin`)، التحقق عبر ترويسة `X-API-Key`، وسجل `AuditTrail`.
  - `protocols.py` (153 سطرًا): مفككات قراءة فقط لـ Modbus Holding/Input Registers (FC03/FC04) وSiemens S7 DB100، مع حظر أكواد الكتابة.
  - `commercial.py` (613 سطرًا): محرك المؤشرات المالية (`CommercialStore`)، أوامر الشغل، التوقفات وPareto، التنبيهات، تصدير CSV، وحاسبة ROI.
  - `enterprise.py` (1,105 سطور): محرك الوحدات الـ 11 (`EnterpriseEngine`)، كتالوجات الماكينات والأصول وCMMS وموصلات ERP، حسابات كهربائية مشتقة، ومساعد ذكي قائم على قواعد نصية (`if/elif`).
- **Migrations (`backend/alembic/versions/`):**
  - `0001_initial_telemetry.py`: جدول `telemetry` وفهرسان.
  - `0002_rbac_audit_log.py`: جدول `audit_logs`.
  - `0003_commercial_workorders_alerts_downtime.py`: جداول `work_orders`، `downtime_events`، `system_alerts` (**غير مستخدمة في الكود**).
  - `0004_enterprise_suite.py`: جداول `factory_sites`، `machine_profiles`، `cmms_work_orders`، `assets_registry`، `alarm_rules`، `erp_connections`، `erp_sync_logs`، `control_command_logs` (**غير مستخدمة في الكود**).
- **Frontend (`frontend/src/`):**
  - ملف واحد ضخم `App.jsx` (2,247 سطرًا) + `styles.css` (944 سطرًا)، مبني بـ React + Vite بدون Router وبدون TypeScript وبدون اختبارات.

---

## 3. تقييم كل وحدة وظيفية (Module-by-Module Assessment)

تم تصنيف كل وحدة وفق المعايير الأربعة المطلوبة بدقة:

| الوحدة / الميزة | التصنيف | التقييم التفصيلي المبني على الكود |
| :--- | :--- | :--- |
| **استقبال بيانات الماكينات عبر MQTT وHTTP وتخزينها في PostgreSQL / VictoriaMetrics** | **موجودة جزئيًا وتحتاج استكمالًا** | المسار الأساسي (`mqtt_on_message` → `ingest` → `db_insert` + `vm_insert` + `SpoolBuffer` + WebSocket) مكتوب ويعمل معماريًا، لكن ينقصه: مصادقة `/api/v1/telemetry`، تجميع اتصالات DB (Connection Pool)، معالجة حجب طابور Spool (Head-of-Line Blocking)، وسكربت تهيئة شهادات/كلمات مرور Mosquitto. |
| **استرجاع الحالة بعد إعادة التشغيل (Persistence & Recovery)** | **موجودة جزئيًا وتحتاج استكمالًا** | `load_state_from_db()` تستعيد فقط آخر قراءة لكل ماكينة وعدد الصفوف من `telemetry`، و`AuditTrail.recent()` تقرأ من `audit_logs`. أما **كل البيانات التشغيلية الأخرى** (أوامر الشغل، التوقفات، CMMS، التنبيهات، موصلات ERP، أهداف OEE، تراكم الطاقة) فتُفقد عند إعادة التشغيل لأنها في الذاكرة فقط. |
| **حسابات OEE ومؤشرات الإنتاج (Module 01 & 02)** | **موجودة جزئيًا وتحتاج استكمالًا** | المعادلة الأساسية `A × P × Q` موجودة، لكنها تُستدعى في `/api/v1/summary` و`/api/v1/dashboard/commercial` على لقطة واحدة فقط (`latest.values()`)، ما يجعل الإتاحة لحظية ثنائية وليست زمنية على مدار الوردية، والجودة تراكمية غير مقيدة بالوردية، وفاقد السرعة (`speed_loss`) يحسب خطأً على العداد التراكمي الكلي. |
| **خريطة صالة الإنتاج واللوحة الحية (Module 01)** | **موجودة جزئيًا وتحتاج استكمالًا** | تعرض البطاقات وخريطة شبكة الماكينات وتحدّث عبر WebSocket + Polling كل 4 ثوانٍ. لكن التحديث عبر WebSocket يستدعي `/api/v1/enterprise/suite` بالكامل عند كل رسالة (عاصفة استعلامات)، والتبويبات الفرعية (`live-prod`, `energy-ov`, `active-alm`) لا تبدّل العرض فعليًا، ومختار المصنع/الموقع (`f1/f2`) لا يفلتر البيانات. |
| **ملفات الماكينات وMTBF/MTTR (Module 03)** | **مجرد نموذج تجريبي أو بيانات ثابتة** | بيانات الماكينات (`MACHINE_PROFILES_CATALOG`) ثابتة بالكامل في الكود (غير مقروءة من جدول `machine_profiles`). حسابات `MTBF/MTTR` تعتمد على تقدير تعسفي (`ceil(fault_samples / 15)` وحد أدنى 4.5 ساعات تشغيل). |
| **مركز التحكم الصناعي وحماية Read-Only (Module 04)** | **موجودة جزئيًا وتحتاج استكمالًا** | طبقة `protocols.py` و`evaluate_control_command()` تمنع أوامر الكتابة برمجيًا على مستوى API. لكن **لا يوجد اتصال PLC فعلي من Backend**، وقفل Read-Only غير مفروض على مستوى Node-RED (المكشوف على 1880 وبحزم تدعم الكتابة) أو على مستوى الشبكة/الـ PLC. كما أن `MES_SETPOINT_TARGET` يدّعي التسجيل في PostgreSQL بينما يُحفظ في الذاكرة فقط. |
| **الطاقة والمرافق الكهربائية 3-Phase (Module 05)** | **مجرد نموذج تجريبي أو بيانات ثابتة** | استهلاك `kWh` يبدأ بقيم ثابتة (`118.4`, `134.8`...) ويجمع بافتراض دورة ثابتة 5 ثوانٍ. قراءات الـ 3-Phase (`v_l2`, `v_l3`, `i_l2`, `i_l3`) وعدم الاتزان (`0.3%` / `1.3%`) والتردد (`50.0 Hz`) **مُصنّعة رياضيًا** وليست من عداد ثلاثي الأطوار. حالة `UTL-UPS-01` (`Battery 100%`) ثابتة نصيًا في الكود رغم عرضها كـ `ONLINE_HEALTHY`. |
| **الصيانة والأصول CMMS وقطع الغيار (Module 06)** | **مجرد نموذج تجريبي أو بيانات ثابتة** | أوامر CMMS (`DEFAULT_CMMS_WORK_ORDERS`) والأصول (`ASSETS_REGISTRY_CATALOG`) وقطع الغيار (`SPARE_PARTS_INVENTORY`) كلها بيانات ثابتة في الذاكرة؛ الإنشاء والتحديث لا يُحفظان في جدول `cmms_work_orders`. كما أن **جدول قطع الغيار (`spare_parts`) غير معروض نهائيًا في الواجهة** رغم وجود تبويب فرعي مخصص له. |
| **الإنذارات والأحداث وقواعد الإنذار (Module 07)** | **موجودة جزئيًا وتحتاج استكمالًا** | قواعد الإنذار الحية في `commercial.py` تعمل لحظيًا (FAULT، DISCONNECTED، IDLE Power، Temp >= 63°C، Slowdown >= 10%)، لكنها **مكتوبة صلبًا (Hardcoded)** ولا تقرأ من `DEFAULT_ALARM_RULES` أو جدول `alarm_rules` (ولا توجد واجهة لتعديل القواعد). تأكيد الإنذار (`ack`) غير محمي بمصادقة ويفقد بعد إعادة التشغيل، ولا يوجد سجل تاريخي للإنذارات (Alarm History) أو تصعيد (Escalation/Email/SMS). |
| **التحليلات والتقارير وحاسبة ROI ومركز التصدير (Module 08)** | **موجودة جزئيًا وتحتاج استكمالًا** | تصدير `shift.csv` (مع UTF-8 BOM) وحاسبة ROI (`calculate_factory_roi`) يعملان فعليًا. لكن لا توجد تحليلات تاريخية/مقارنات ورديات حقيقية (`bi-comp` غير منفذة)، وتصدير PDF مجرد استدعاء `window.print()` بدون أنماط `@media print`، وتقرير CSV محصور بأعمدة Dynamics AX. |
| **المساعد الصناعي الذكي AI (Module 09)** | **مجرد نموذج تجريبي أو بيانات ثابتة** | ليس نموذج ذكاء اصطناعي أو ML؛ بل **دالة مطابقة كلمات مفتاحية (`if/elif`)** في `enterprise.py:900-964` تعيد قوالب نصية ثابتة محشوة بأرقام الحالة الحالية، وبعض الإجابات تذكر ماكينات محددة صلبًا (`M-004` و`CMMS-2026-01` في السطور 927 و940) حتى لو تغيرت البيانات! وزر "تحويل لأمر صيانة معتمد" ينقل المستخدم فقط إلى تبويب CMMS دون إنشاء أمر أو ملء النموذج. |
| **التكاملات وأنظمة ERP (Module 10)** | **غير منفذة رغم وجود واجهة أو وصف لها** | الواجهة تعرض 9 موصلات (Odoo، ERPNext، SAP، Oracle، Dynamics، Infor، Sage، REST، MQTT)، لكن `trigger_erp_sync()` لا ترسل أي طلب HTTP/RPC/SQL ولا تستورد أوامر شغل؛ هي مجرد محاكاة في الذاكرة. كما أن النظام متحيز فعليًا لـ Dynamics AX في مسميات الأوامر وملف CSV. |
| **الإدارة والمصانع المتعددة وRBAC والنسخ الاحتياطي (Module 11)** | **غير منفذة رغم وجود واجهة أو وصف لها** | لا توجد إدارة مستخدمين (CRUD)، لا يوجد تسجيل دخول، لا توجد آلية نسخ احتياطي أو استعادة (Backup/Restore) رغم وجود التبويب والعنوان، والمصنع الثاني (`f2`) والخط الثاني (`l2`) مجرد كائنات ثابتة غير قابلة للإدارة. |
| **الاتصال الفعلي بالـ PLC (Node-RED Tab 2)** | **موجودة جزئيًا وتحتاج استكمالًا** | توجد قوالب قراءة أولية في `flows.json` (معطلة افتراضيًا) لـ S7 DB100 وModbus FC03، لكنها لم تُختبر ميدانيًا، وتحتوي على خطأ Bitwise في أعداد `uint32` في JS، وحزم `node-red-contrib-s7` و`node-red-contrib-modbus` غير مثبتة داخل صورة Docker الافتراضية (`nodered/node-red:latest`). |

---

## 4. المشكلات الفنية والأمنية المكتشفة (Detailed Technical & Security Findings)

### 4.1 مشكلات أمنية حرجة (Security Vulnerabilities)
1. **تضمين مفاتيح API داخل كود الواجهة الأمامية (`frontend/src/App.jsx:399, 420, 442, 458, 471, 485, 497`):**
   - الواجهة ترسل صراحةً `sf-operator-lab-key` و`sf-eng-lab-key` و`sf-maint-lab-key` من المتصفح، مع عرض مستخدم ثابت `admin-01` بدون أي تسجيل دخول. أي شخص يفتح DevTools أو يستعرض حزمة JS يحصل على مفاتيح التشغيل والهندسة والصيانة.
2. **تجاوز RBAC وتسريب سجل التدقيق (`backend/app/main.py:779-786`):**
   - بينما `/api/v1/audit-logs` محمية بصلاحية `audit:read`، فإن `/api/v1/enterprise/suite` **مفتوحة للعموم بدون أي مصادقة** وترجع `audit.recent(25)` داخل `alarms_center.event_logs`.
3. **نقاط API حساسة بلا مصادقة:**
   - `POST /api/v1/telemetry` (`main.py:529`): تسمح لأي طرف بحقن بيانات وهمية وتشويه OEE والتقارير والتنبيهات وملء قاعدة البيانات.
   - `POST /api/v1/alerts/{alert_id}/ack` (`main.py:723`): تسمح بتأكيد الإنذارات دون هوية أو تدقيق.
   - `GET /api/v1/reports/shift.csv`، `GET /api/v1/dashboard/commercial`، `GET /api/v1/machines`، `GET /api/v1/summary`، `POST /api/v1/ai/ask`، و`WS /ws`: كلها متاحة بدون مصادقة.
4. **أسرار وكلمات مرور افتراضية ثابتة في الكود والتهيئة:**
   - `postgresql://smartfactor:change-me-lab@postgres:5432/smartfactor` في `docker-compose.yml:24,55` و`backend/app/main.py:40` و`backend/alembic/env.py:18` و`deploy/grafana/provisioning/datasources/datasources.yml:18`.
   - مفاتيح RBAC الافتراضية في `backend/app/rbac.py:73-77` وكلمة مرور Grafana الافتراضية `smartfactor-eng-lab` في `docker-compose.yml:92`.
5. **تعريض خدمات داخلية وNode-RED على جميع الواجهات (`0.0.0.0`):**
   - `docker-compose.yml` يكشف `1880:1880` (Node-RED)، `8000:8000` (FastAPI مباشرة متجاوزًا Nginx TLS)، `8883:8883` (Mosquitto)، `3001:3000` (Grafana)، وهو ما **يتعارض مع ادعاء `TODO.md:21`** بأن الخدمات مربوطة على Loopback فقط.
   - لا يوجد `settings.js` لـ Node-RED في المستودع؛ وبالتالي عند التشغيل بدون تهيئة يدوية يصبح محرر Node-RED مفتوحًا بلا مصادقة على منفذ `1880`.
6. **ضعف إعدادات Nginx وTLS (`deploy/nginx.conf` و`frontend/Dockerfile`):**
   - المنفذ `80` يخدم التطبيق عبر HTTP غير مشفر دون إعادة توجيه إلى `443`.
   - لا توجد ترويسات `Strict-Transport-Security (HSTS)` أو `Content-Security-Policy (CSP)` أو `Rate Limiting`.
   - `frontend/Dockerfile:9-13` يولّد شهادة ذاتية التوقيع ومفتاحًا خاصًا **أثناء بناء الصورة** ويضمّنهما داخل طبقة Docker Image (خطأ أمني وتشغيلي؛ الشهادات يجب حقنها وقت التشغيل).

### 4.2 فحص أمان القراءة فقط للماكينات (OT / PLC Read-Only Audit)
- **ما تم تطبيقه بشكل صحيح:**
  - `backend/app/protocols.py` يفرض قائمة بيضاء صارمة: Modbus `FC03/FC04` فقط (ويحظر `FC05, FC06, FC15, FC16, FC22, FC23`) وSiemens S7 `READ_DB` على منطقة `DB` فقط، مع تسجيل محاولات الانتهاك في `audit_logs`.
  - `backend/app/enterprise.py:1080` يحظر أوامر `PLC_START`, `PLC_STOP`, `PLC_WRITE_REGISTER`, `OVERRIDE_INTERLOCK` ولا يحتوي Backend أصلًا على أي مكتبة اتصال فعلي بالـ PLC (`pymodbus` أو `python-snap7`).
  - `deploy/nodered/flows.json` لا يحتوي حاليًا على عقد `s7 out` أو `modbus-write`.
- **الفجوة الحرجة في ضمان Read-Only فعليًا:**
  - التحقق في `protocols.py` يحمي فقط نقطتي HTTP `/api/v1/protocols/*/decode`، ولا يتحكم في الاتصال الفعلي مع الـ PLC.
  - الاتصال الفعلي بالـ PLC مخطط له عبر **Node-RED** الذي يعتمد على حزم `node-red-contrib-s7` و`node-red-contrib-modbus` **التي تتضمن عقد كتابة كاملة**، وفي ظل غياب `settings.js` وتعريض منفذ `1880` وعدم وجود حظر شبكي (Firewall/Industrial DPI) أو سياسة قراءة فقط على مستوى الـ PLC نفسه، فإن ضمان Read-Only حاليًا **تعاقدي/برمجي فقط وليس مضمونًا هندسيًا على حدود OT**.

### 4.3 أخطاء حسابات OEE والإنتاج والطاقة والاعتمادية
1. **OEE الإتاحة اللحظية بدلاً من الزمنية (`main.py:96-97, 952` و`commercial.py:308`):**
   - `summary()` تمرر `list(latest.values())` (عينة واحدة لكل ماكينة). إذا كانت 4 من 5 ماكينات تعمل في هذه الثانية، تصبح الإتاحة 80% حتى لو كانت متوقفة 6 ساعات سابقًا! كما أن `machine_oee_pct` تصبح `0%` بالكامل فور دخول الماكينة حالة `IDLE` لثانية واحدة.
2. **جودة تراكمية غير مقيدة بالوردية (`main.py:124-126` و`commercial.py:310`):**
   - تُحسب من إجمالي `good_count` و`reject_count` التراكمي للعداد وليس من الفرق (`delta`) خلال الوردية الحالية أو أمر الشغل الحالي.
3. **خطأ رياضي في فاقد السرعة (`commercial.py:288`):**
   - المعادلة `item.total_count * ((actual_ms - ideal_ms) / actual_ms)` تضرب **العداد التراكمي الكلي** في نسبة تباطؤ **اللحظة الحالية فقط**. أي ارتفاع عابر في `cycle_time_ms` يضاعف الخسارة المالية بشكل وهمي.
4. **تضارب مصدر `ideal_cycle_time_ms`:**
   - `PUT /api/v1/oee/target` يغيّر متغيرًا عامًا وحيدًا (`runtime_settings["ideal_cycle_time_ms"]`) في الذاكرة، بينما `commercial.py` يعتمد على `wo["ideal_cycle_ms"]` لكل ماكينة، ولا يتم تزامنهما ولا حفظهما في DB.
5. **حسابات الطاقة والـ 3-Phase المصنّعة (`commercial.py:156-202` و`enterprise.py:668-675`):**
   - `machine_energy_kwh` يبدأ بأرقام ثابتة ويراكم بافتراض 5 ثوانٍ لكل رسالة بغض النظر عن الفارق الزمني الفعلي `Δt`؛ كما أن `load_state_from_db()` يستدعي `record_sample()` عند الإقلاع.
   - جهود وتيارات الأطوار الثلاثة (`L1/L2/L3`) مصطنعة بضرب وطرح ثوابت (`-0.6`, `+0.5`, `*0.985`, `*1.012`) ونسبة عدم الاتزان ثابتة (`0.3%` / `1.3%`).
6. **تقدير `MTBF/MTTR` غير دقيق (`enterprise.py:599-604`):**
   - يفترض أن كل 15 عينة `FAULT` تمثل عطلًا واحدًا، ويضع حدًا أدنى قسريًا `4.5` ساعات تشغيل، ويضرب ساعات التشغيل في `3.5` عند عدم وجود أعطال.

### 4.4 مشكلات قاعدة البيانات والأداء والتشغيل
1. **11 جدولًا في Alembic غير مستخدمة إطلاقًا** (`0003` و`0004`)، مما يؤدي إلى فقدان كامل للبيانات التشغيلية عند إعادة التشغيل.
2. **غياب Connection Pooling:** كل دالة (`db_write_raw`, `health`, `audit.record`, `_query_db_history_stats`) تفتح وتغلق اتصال `psycopg.connect` جديدًا في كل مرة.
3. **عاصفة استعلامات WebSocket (`frontend/src/App.jsx:341-347`):** كل رسالة WebSocket تستدعي `fetchSuite()` بالكامل، والتي بدورها تنفّذ `SELECT ... GROUP BY machine_id FROM telemetry` **على كامل الجدول بدون حد زمني (`WHERE ts > ...`)**. مع نمو الجدول لملايين الصفوف سيتدهور الأداء بشدة.
4. **حجب طابور Spool (`main.py:360-377`):** `flush_spool_once()` يخرج بالـ `break` عند أول فشل لأي هدف (`postgres` أو `victoriametrics`)؛ تعطل VictoriaMetrics يوقف تفريغ رسائل PostgreSQL المحتجزة خلفه.
5. **فشل الإقلاع النظيف (`docker-compose.yml`):**
   - يربط ملفات غير موجودة في المستودع (`./deploy/mosquitto/passwd`, `acl`, `certs`) بدون سكربت إنشاء آلي.
   - `depends_on` بدون `healthcheck`، ما قد يسبب فشل `alembic upgrade head` قبل جاهزية Postgres.
   - خدمة `nodered` تستخدم الصورة الرسمية مع bind mount لـ `./deploy/nodered:/data` دون بناء صورة تثبّت `node-red-contrib-s7` و`node-red-contrib-modbus`.
6. **خطأ `uint32` في Node-RED Modbus Template (`deploy/nodered/flows.json:16`):**
   - التعبير `((r[1] & 0xFFFF) << 16) | (r[2] & 0xFFFF)` يعطي رقمًا سالبًا في JavaScript إذا تجاوز العداد `2^31 - 1` (يحتاج `>>> 0`).

### 4.5 مشكلات الواجهة الأمامية وتجربة المستخدم
- ملف واحد ضخم `App.jsx` (2,247 سطرًا) بدون تقسيم مكونات أو إدارة حالة مركزية أو Routing (لا يمكن مشاركة رابط صفحة محددة أو استخدام زر الرجوع).
- التبويبات الفرعية (`activeSub`) في الوحدات 02 حتى 11 **لا تؤدي أي وظيفة** (الشاشة تعرض نفس المحتوى دائمًا).
- جدول قطع الغيار (`cmms.spare_parts`) مهمل بالكامل في العرض.
- استخدام `"latest"` لجميع حزم `frontend/package.json` بدون `package-lock.json` يهدد استقرار البناء.
- استدعاء `fmt(val, digits, lang)` بثلاثة معاملات بينما الدالة تقبل معاملين فقط (`App.jsx:156`)، وخطأ CSS في `className="toast- banner-toast"` (`App.jsx:535`)، وغياب `@media print` في `styles.css`.

### 4.6 تقييم حقيقة تكامل ERP والتوجه المحايد المطلوب
- **الحالة الفعلية:** لا يوجد أي تكامل حقيقي مع أي نظام ERP. جميع الموصلات التسعة في `UNIVERSAL_ERP_CONNECTORS_CATALOG` بيانات وصفية ثابتة، و`trigger_erp_sync()` لا ترسل أي طلب خارجي.
- **مخالفة التوجه المحايد (Dynamics AX Bias):** رغم وجود Odoo وERPNext في القائمة، إلا أن النظام مبني فعليًا حول Microsoft Dynamics AX:
  - أكواد أوامر الشغل الافتراضية `AX-WO-26101..26105` والأكواد التلقائية `AX-WO-{m_id}` (`commercial.py:22-66, 177`).
  - ملف التصدير يحمل اسم `smart-factor-shift-report-ax.csv` (`main.py:907`) وعمود `كود أمر الشغل (AX Work Order)` (`commercial.py:494`).
  - `erp-dynamics` هو الموصل الوحيد المفعل افتراضيًا (`enabled: True`, `ACTIVE_STAGING`) بينما Odoo وERPNext معطلان (`enabled: False`).
- **التوجه المطلوب:** يجب فصل نموذج بيانات أوامر الشغل والتقارير تمامًا عن Dynamics AX باستخدام نموذج محايد (Canonical Production Order / Work Order Model) وبناء طبقة **ERP Adapter Interface** فعلية تبدأ بـ **Odoo (JSON-RPC / REST)** و**ERPNext (Frappe REST API)** و**Generic REST/Webhook** مع طابور إعادة محاولة (Outbox Pattern) ومصادقة آمنة، مع إبقاء Dynamics/SAP/Oracle كمُحوّلات اختيارية متساوية في المستوى.

### 4.7 تقييم جودة الاختبارات وتغطيتها
- يوجد ملف اختبار واحد فقط (`backend/tests/test_oee_and_protocols.py`، 8 اختبارات).
- **ما تغطيه الاختبارات:** حسابات `compute_oee_metrics` في الذاكرة، مفككات Modbus/S7 ورفض أكواد الكتابة، فحص سريع لـ RBAC على 3 نقاط نهاية، Watchdog/LWT في الذاكرة، والتحقق السطحي من استجابة نقاط `commercial` و`enterprise`.
- **ما لا تغطيه الاختبارات إطلاقًا:** استمرارية البيانات في PostgreSQL (إعادة تشغيل فعلية)، `SpoolBuffer` وتفريغ الطابور عند انقطاع DB/VM، عميل MQTT TLS الفعلي، WebSocket، هجرات Alembic، التحقق من عدم تسريب `audit_logs` في `/enterprise/suite`، اختبارات الأداء/التزامن، وأي اختبارات للواجهة الأمامية (Unit / E2E).

---

## 5. الفجوات بين الوظائف المعروضة والوظائف المنفذة فعليًا

| ما يُعرض للمستخدم / الوثائق | التنفيذ الفعلي في الكود |
| :--- | :--- |
| «جميع القراءات مسحوبة مباشرة من Node-RED بدون أي بيانات وهمية» | Tab 1 النشط في Node-RED محاكي عشوائي (`Math.random()`)؛ وقيم الطاقة الابتدائية والـ 3-Phase والـ UPS ثابتة/مُصنّعة. |
| «11 وحدة Enterprise كاملة مرتبطة بـ PostgreSQL» | 2 جدول فقط مستخدمان (`telemetry`, `audit_logs`)؛ 11 جدولًا من Alembic فارغة ومهجورة، وكل الوحدات الإدارية في الذاكرة فقط. |
| «نظام صلاحيات RBAC من 5 أدوار وسجل تدقيق محمي» | لا يوجد تسجيل دخول؛ مفاتيح API مكشوفة في `App.jsx`؛ سجل التدقيق يُسرّب علنًا عبر `/api/v1/enterprise/suite`. |
| «تكامل عالمي مع Odoo / ERPNext / SAP / Oracle / Dynamics» | صفر اتصالات شبكية؛ دالة المزامنة تطبع `SUCCESS` وهميًا؛ والأكواد والتصدير مرتبطة بـ Dynamics AX. |
| «مساعد صناعي ذكي AI لاكتشاف الشذوذ والصيانة التنبؤية» | جمل `if/elif` نصية ثابتة بدون أي نموذج إحصائي أو ML، مع نصوص تذكر `M-004` صلبًا. |
| «قفل أمان OT Read-Only كامل + Loopback bindings» | منافذ `1880` و`8000` و`8883` مكشوفة على `0.0.0.0`؛ Node-RED بلا `settings.js` وبحزم تدعم الكتابة. |
| «تسجيل MES Setpoint في PostgreSQL» (`enterprise.py:1089`) | يُحفظ في `deque` بالذاكرة فقط ويُفقد عند إعادة التشغيل. |
| «مخزون قطع الغيار + تحليلات BI + النسخ الاحتياطي» | قطع الغيار غير معروضة في الواجهة؛ لا توجد تحليلات تاريخية؛ لا توجد أي آلية Backup/Restore. |

---

## 6. المخاطر التي تمنع اعتماد المنتج تجاريًا (Commercial Blockers)

1. **خطر أمني وتشغيلي حرج (OT Safety & Security):** تعريض Node-RED بدون مصادقة مع مكتبات S7/Modbus القابلة للكتابة، وكشف مفاتيح API في الواجهة، وغياب المصادقة على `/api/v1/telemetry` يفتح الباب لتزوير البيانات أو العبث بالاتصال الصناعي.
2. **فقدان البيانات التشغيلية عند إعادة التشغيل:** أي إعادة تشغيل للخادم أو انقطاع كهرباء يمسح أوامر الشغل وتوثيق التوقفات وأوامر صيانة CMMS وإعدادات موصلات ERP وتراكم الطاقة، ما يجعل النظام غير صالح للاستخدام اليومي في أي مصنع.
3. **عدم موثوقية الأرقام المالية والـ OEE:** الاعتماد على إتاحة لحظية ثنائية وحسابات طاقة و3-Phase وMTBF/MTTR مصطنعة يفقد ثقة مديري المصانع ومهندسي الإنتاج فور مقارنة الأرقام بفاتورة الكهرباء أو تقارير الإنتاج الفعلية.
4. **انكشاف الفجوة في ERP وAI وCMMS أثناء أي تجربة ميدانية (Pilot):** أي عميل يختبر ربط Odoo أو ERPNext أو يراجع استمرارية أوامر CMMS سيكتشف فورًا أن هذه الوحدات صورية.
5. **عدم قابلية النشر المتكرر (Non-Reproducible Deployment):** غياب سكربتات التهيئة لـ Mosquitto/Node-RED، وتبعيات `"latest"` غير المثبتة في الواجهة، وتوليد شهادة TLS داخل Docker Image.

---

## 7. تقييم قابلية التوسع والصيانة (Scalability & Maintainability)

- **قابلية التوسع (Scalability) — ضعيفة حاليًا:**
  - استعلام `_query_db_history_stats()` يقوم بـ Full Table Scan على `telemetry` مع كل استدعاء لـ `/api/v1/enterprise/suite` (الذي يُستدعى كل 4 ثوانٍ + عند كل رسالة WebSocket لكل مستخدم متصل!). مع 20 ماكينة و10 مستخدمين خلال أسابيع قليلة سينهار زمن الاستجابة.
  - عدم وجود Connection Pool في `psycopg`، وعدم وجود Partitioning / Retention Policy لجدول `telemetry` في PostgreSQL.
  - الحالة الموجودة في ذاكرة العملية (`latest`, `CommercialStore`, `EnterpriseEngine`) تمنع تشغيل أكثر من Worker واحد في Uvicorn (`--workers > 1`) أو التوسع الأفقي.
- **قابلية الصيانة (Maintainability) — متوسطة في Backend وضعيفة في Frontend:**
  - Backend مقسم إلى 5 ملفات واضحة نسبيًا لكنها تخلط طبقة العرض (`*_ar`) مع منطق الأعمال وتخزين البيانات داخل ملفات كبيرة (`main.py` 980 سطرًا، `enterprise.py` 1,105 سطور) دون طبقة Repository/Service أو ORM/SQL منظمة.
  - Frontend غير قابل للصيانة بهذا الشكل (`App.jsx` واحد بحجم 2,247 سطرًا، بلا TypeScript، بلا Router، بلا مكونات منفصلة، بلا اختبارات).

---

## 8. قائمة مرتبة بالأولويات (Prioritized Action List)

### أولوية حرجة (Critical — P0: تمنع أي تجربة ميدانية أو تشغيل آمن)
1. **إزالة مفاتيح API من الواجهة وتطبيق مصادقة حقيقية:** نظام تسجيل دخول (JWT مع Refresh Tokens أو OIDC/Keycloak + جلسات آمنة)، وإلغاء جميع المفاتيح الافتراضية الثابتة، وحماية جميع نقاط API و`/ws` و`/api/v1/telemetry` (بمفتاح بوابة/mTLS منفصل)، وإزالة `audit_logs` من أي نقطة غير محمية.
2. **تأمين حدود OT وNode-RED وإغلاق المنافذ المكشوفة:** ربط `backend`, `nodered`, `grafana` على الشبكة الداخلية أو Loopback فقط، تأمين Node-RED بـ `settings.js` ومصادقة قوية وتعطيل/إزالة عقد الكتابة، وإلزام Redirect من HTTP إلى HTTPS مع حقن الشهادات وقت التشغيل لا داخل الصورة.
3. **ربط جميع الوحدات بقاعدة البيانات PostgreSQL فعليًا:** تنفيذ طبقة Repositories لـ 11 جدولًا المهجورة في Alembic (`work_orders`, `downtime_events`, `system_alerts`, `cmms_work_orders`, `assets_registry`, `machine_profiles`, `alarm_rules`, `erp_connections`, `erp_sync_logs`, `control_command_logs`, `factory_sites`) وإزالة الاعتماد على الحالة المؤقتة في الذاكرة.
4. **إصلاح معادلات OEE والطاقة والتوقفات:** حساب `Availability / Performance / Quality / OEE` و`Speed Loss` و`kWh` بدقة على نافذة الوردية الفعلية (`shift_start..now`) عبر تكامل زمني حقيقي (`Δt` و`Δcount`)، وإزالة القيم المصطنعة لـ 3-Phase وMTBF/MTTR وUPS (أو إظهار `Not Configured` بصدق عند غياب الحساس).

### أولوية عالية (High — P1: مطلوبة للنسخة التجارية الأولى v1.0)
5. **إصلاح أداء الاستعلامات وWebSocket:** التوقف عن استدعاء `/enterprise/suite` عند كل رسالة WebSocket (تحديث الحالة محليًا من حمولة WS)، إضافة `psycopg_pool`، تقييد استعلامات `telemetry` بنوافذ زمنية مع جداول تجميعية (Rollups / Materialized Views)، وفصل طابور `SpoolBuffer` لكل هدف لمنع Head-of-Line Blocking.
6. **بناء طبقة تكامل ERP محايدة وحقيقية:** إزالة الارتباط بـ Dynamics AX (`AX-WO-*`, `*-ax.csv`) واعتماد نموذج موحد محايد، وتنفيذ موصلات حقيقية (مع اختبارات تكامل وطابور Outbox) لـ **Odoo** و**ERPNext** و**Generic REST/Webhook** أولاً، مع إبقاء باقي الأنظمة كمُحوّلات اختيارية.
7. **ضمان نشر نظيف وقابل للتكرار:** إضافة سكربت تهيئة آمن لتوليد `.env` وشهادات/ACL Mosquitto و`settings.js` لـ Node-RED، وإضافة `healthcheck` في `docker-compose.yml`، وبناء `Dockerfile` مخصص لـ Node-RED يثبّت الحزم المطلوبة وإصلاح خطأ `uint32` في `flows.json`.
8. **إكمال وحدات CMMS والإنذارات والتقارير:** حفظ وإدارة قواعد الإنذار الديناميكية وسجل الإنذارات التاريخي، عرض وإدارة مخزون قطع الغيار في الواجهة، وإضافة تقارير تاريخية قابلة للفلترة حسب المصنع/الخط/الوردية مع تصدير Excel/PDF حقيقي.

### أولوية متوسطة (Medium — P2: قابلية الصيانة والتوسع والجودة)
9. **إعادة هيكلة الواجهة الأمامية:** تفكيك `App.jsx` إلى وحدات ومكونات مستقلة، اعتماد `React Router`، الانتقال إلى `TypeScript`، تثبيت إصدارات `package.json` مع lockfile، تفعيل جميع التبويبات الفرعية وفلترة المصنع/الموقع، وإصلاح `styles.css` و`@media print`.
10. **توسيع منظومة الاختبارات وCI/CD:** بناء اختبارات تكامل فعلية ضد PostgreSQL وMosquitto (Dockerized Integration Tests)، اختبارات استعادة بعد إعادة التشغيل، اختبارات SpoolBuffer، واختبارات واجهة (Playwright/Vitest) ضمن خط CI آلي.
11. **تحديث FastAPI إلى `lifespan` وإضافة Observability:** استبدال `@app.on_event`، وإضافة Structured Logging وPrometheus Metrics ونسخ احتياطي مجدول حقيقي لـ PostgreSQL (`pg_dump`) مع اختبار الاستعادة.

### أولوية منخفضة (Low — P3: مزايا متقدمة بعد استقرار النواة)
12. **تطوير مساعد ذكي وتحليلات تنبؤية حقيقية:** استبدال قوالب `if/elif` في Module 09 بنماذج اكتشاف شذوذ إحصائية (Z-Score / EWMA / Isolation Forest) على سلاسل زمنية حقيقية، واختياريًا ربط LLM محلي/مؤسسي مقيد ببيانات القراءة فقط.

---

## 9. خارطة طريق مقترحة للوصول إلى منتج صناعي تجاري احترافي

| المرحلة | المدة التقديرية | الأهداف الرئيسية ومخرجات القبول (Exit Criteria) |
| :--- | :--- | :--- |
| **المرحلة 1: التحصين الأمني واستمرارية البيانات (Security & Persistence Foundation)** | 3 – 4 أسابيع | نظام Login + JWT/RBAC حقيقي، إزالة المفاتيح من الواجهة، تأمين `/telemetry` و`/ws` وNode-RED والمنافذ، ربط جميع جداول PostgreSQL الفعلية، التحقق من عدم فقدان أي بيانات بعد إعادة التشغيل، وسكربت نشر نظيف مع `healthcheck`. |
| **المرحلة 2: دقة الهندسة الصناعية وخطوط PLC الحقيقية (Accurate OEE, Energy & Field OT)** | 3 – 4 أسابيع | محرك OEE وطاقة وتوقفات زمني دقيق لكل وردية وماكينة، إزالة القيم المصطنعة، Connection Pooling + Rollups، إصلاح عاصفة WebSocket، واختبار قراءة فقط ميداني لمدة 72 ساعة مع PLC حقيقي (Siemens S7 / Modbus TCP) مع التحقق من قفل Read-Only على مستوى الشبكة والـ PLC. |
| **المرحلة 3: التكامل المحايد مع ERP ووحدات CMMS والتقارير (Commercial Core)** | 3 – 4 أسابيع | نموذج أوامر شغل محايد خالٍ من ارتباط Dynamics AX، موصلات حقيقية مجربة مع **Odoo** و**ERPNext** و**Webhooks** مع Outbox Retry، واجهة CMMS/قطع غيار/قواعد إنذار متكاملة، وتقارير تاريخية وتصدير CSV/Excel/PDF احترافي. |
| **المرحلة 4: إعادة هيكلة الواجهة والجودة والتوسع (Production Hardening & QA)** | 2 – 3 أسابيع | تفكيك الواجهة الأمامية إلى React + TypeScript + Router، تغطية اختبارات Unit + Integration + E2E في CI، نسخ احتياطي آلي مجرب لقاعدة البيانات، وتوثيق تشغيل وصيانة جاهز للتسليم التجاري (Pilot-Ready Release v1.0). |
