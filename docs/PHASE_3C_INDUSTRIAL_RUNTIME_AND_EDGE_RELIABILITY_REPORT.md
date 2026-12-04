# تقرير المرحلة الثالثة C – اعتمادية التشغيل الصناعي وموثوقية الحافة (Phase 3C: Industrial Runtime & Edge Reliability)

## 1. تقييم الوضع قبل التنفيذ والمشكلات المكتشفة

قبل بدء Phase 3C، أظهر الفحص المباشر للـ Backend وDocker Compose وMosquitto وNode-RED وEdge Spool وجود عدة فجوات تشغيلية أمام التشغيل الصناعي المستمر داخل المصانع:

1. **إدارة اتصالات ودورة حياة Backend:**
   - كان [db.py](file:///d:/manus/smart%20factor/backend/app/db.py) يفتح اتصالًا جديدًا مع PostgreSQL ويغلقه لكل استعلام دون `ConnectionPool`، مما يرفع الحمل ويزيد خطر تعليق الطلبات عند الذروة.
   - كان [main.py](file:///d:/manus/smart%20factor/backend/app/main.py) يعتمد على `@app.on_event("startup"/"shutdown")` المهجور في FastAPI، ولم تكن هناك نقطة Readiness صارمة (`/ready`) تعيد HTTP `503` عند سقوط قاعدة البيانات.
2. **أمان Node-RED وعزل MQTT:**
   - لم يكن يوجد ملف `deploy/nodered/settings.js`، مما جعل محرر Node-RED وواجهة HTTP Admin API على المنفذ `1880` مفتوحين بدون مصادقة وعلى كل الواجهات الشبكية (`0.0.0.0:1880`).
   - كان الـ Backend يشترك على `factory/+/line/+/machine/+/telemetry` (عابر للفروع `+`) بدون Persistent Session (`clean_session=False`) ودون تتبّع `on_disconnect` أو إعادة الاتصال التلقائي المنضبط.
3. **طابور Store-and-Forward (SQLite Spool):**
   - لم يكن يفعّل وضع `WAL` مع `synchronous=FULL`، ولا يمنع التكرار داخل الطابور، ولا يملك سياسة سعة قصوى (`SPOOL_MAX_ROWS`) أو جدول Dead-Letter للرسائل التالفة أو قياس عمر أقدم رسالة معلقة.
4. **جاهزية الخدمات (Docker Compose) والمراقبة التشغيلية:**
   - لم تكن أي من الحاويات الست تحتوي على `healthcheck:` فعلي، وكان `depends_on` يكتفي ببدء الحاوية دون انتظار جاهزيتها (`service_healthy`).
   - لم تكن السجلات مهيكلة بصيغة JSON مع `X-Correlation-ID` وإخفاء تلقائي للأسرار، ولم تكن الواجهة الأمامية تعرض الحالة التشغيلية الحقيقية (`HEALTHY` / `DEGRADED` / `UNAVAILABLE` / `RECOVERING`) لكل خدمة ومصدر ماكينة.

---

## 2. القرارات الهندسية والتغييرات المنفذة

### أ. اعتمادية الـ Backend (`FastAPI Lifespan` + `psycopg_pool` + `/ready`)
- **ترقية [db.py](file:///d:/manus/smart%20factor/backend/app/db.py) وإضافة `psycopg-pool==3.2.4` في [requirements.txt](file:///d:/manus/smart%20factor/backend/requirements.txt):**
  - تفعيل `psycopg_pool.ConnectionPool` (`DB_POOL_MIN_SIZE=2`, `DB_POOL_MAX_SIZE=16`, `DB_POOL_TIMEOUT_SEC=5.0`, `max_lifetime=1800s`, `max_idle=300s`, `check=ConnectionPool.check_connection`) لاكتشاف الاتصالات المقطوعة تلقائيًا عند إعادة تشغيل PostgreSQL وإعادة بنائها دون إسقاط الخدمة، مع `row_factory=dict_row|tuple_row` وإغلاق آمن عبر `close_db_pool()`.
- **الانتقال إلى `@asynccontextmanager async def lifespan`** في [main.py](file:///d:/manus/smart%20factor/backend/app/main.py) (وإزالة جميع تحذيرات `@app.on_event` بالكامل) لإدارة فتح الـ Pool والـ Spool والـ MQTT وإغلاقها بنظافة عند الإيقاف.
- **نقاط الفحص الحقيقية:**
  - `GET /ready`: يعيد HTTP `200` (`HEALTHY`) **فقط** عند نجاح الاتصال بـ PostgreSQL، وإلا يعيد HTTP `503` (`UNAVAILABLE`).
  - `GET /health`: يعرض `runtime_status` (`HEALTHY` / `DEGRADED` / `UNAVAILABLE` / `RECOVERING`) وحالة PostgreSQL Pool وMosquitto وNode-RED وEdge Spool.
  - `GET /api/v1/system/runtime` (محمي بصلاحية `telemetry:read` وعزل الفروع): يوفر بيانات المراقبة التفصيلية للواجهة الأمامية.

### ب. تأمين Mosquitto MQTTS وNode-RED
- **[deploy/mosquitto.conf](file:///d:/manus/smart%20factor/deploy/mosquitto.conf) و[deploy/mosquitto/acl.template](file:///d:/manus/smart%20factor/deploy/mosquitto/acl.template):**
  - الإبقاء الصارم على `allow_anonymous false` مع TLS 8883، وإضافة `persistence true`, `autosave_interval 60`, `persistent_client_expiration 7d`, `max_queued_messages 5000`.
  - فصل الصلاحيات بالحد الأدنى لكل فرع: `sf-nodered` يملك `write` فقط على `factory/f1/line/+/machine/+/telemetry` و`factory/f1/gateway/status`، بينما `sf-backend` يملك `read` فقط (تأكيدًا لسياسة **PLC Read-Only** وعزل الفروع).
  - تقييد اشتراك `sf-backend` بالفرع المحلي (`LOCAL_BRANCH_ID`) ورفض أي رسالة MQTT تحمل `factory_id` مختلفًا، مع `clean_session=False` و`reconnect_delay_set(1, 30)` وتتبع `on_disconnect`.
- **[deploy/nodered/settings.js](file:///d:/manus/smart%20factor/deploy/nodered/settings.js) و[deploy/nodered/flows.json](file:///d:/manus/smart%20factor/deploy/nodered/flows.json):**
  - تفعيل `adminAuth` (بيانات من متغيرات البيئة فقط: `NODERED_ADMIN_USER`, `NODERED_ADMIN_PASS_HASH`, `NODERED_CREDENTIAL_SECRET`) بسلوك **Fail-Closed** إذا غاب الـ hash، وتقييد منفذ Node-RED بـ `127.0.0.1:1880:1880` فقط.
  - تفعيل `cleansession: false` وإضافة `data_source: 'simulator'` صراحةً في تدفق المختبر.

### ج. آلية Store-and-Forward الموثوقة ([spool.py](file:///d:/manus/smart%20factor/backend/app/spool.py))
- SQLite بوضع `PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA busy_timeout=5000`.
- منع التكرار داخل الطابور عبر `UNIQUE (target, dedup_key)` مع تفريغ مرتب زمنيًا (`ORDER BY event_ts ASC, id ASC`) وتكامل Idempotent مع PostgreSQL (`ON CONFLICT DO NOTHING`).
- **سياسة السعة القصوى (`PRESERVE_UNSENT_REJECT_NEW`):** عند بلوغ `SPOOL_MAX_ROWS` (افتراضيًا `50,000`) لا يُحذف أي سجل غير مرسل بصمت؛ بل تُرفض القراءة الجديدة مع تسجيل تحذير `spool.capacity_exceeded` وزيادة عداد `capacity_rejects` وتغيير الحالة إلى `UNAVAILABLE`.
- جدول `retry_spool_dead_letter` لعزل الرسائل التالفة بدلًا من حذفها، وتتبع `oldest_pending_age_sec` و`last_flush_at` و`last_flush_delivered` و`last_flush_error`.

### د. السجلات المهيكلة وDocker Healthchecks والواجهة الأمامية
- **[runtime_obs.py](file:///d:/manus/smart%20factor/backend/app/runtime_obs.py):** سجل JSON مهيكل مع إخفاء تلقائي لجميع حقول الأسرار (`password|token|secret|auth|cookie|key|credential`) وMiddleware لربط `X-Correlation-ID` عبر الطلبات.
- **[docker-compose.yml](file:///d:/manus/smart%20factor/docker-compose.yml):** إضافة فحوصات `healthcheck` حقيقية لكل الخدمات الست مع `depends_on: condition: service_healthy`.
- **[AdminSettingsPage.jsx](file:///d:/manus/smart%20factor/frontend/src/pages/AdminSettingsPage.jsx):** تحديث تبويب `صحة العقدة و Store-and-Forward` لعرض حالة `HEALTHY / DEGRADED / UNAVAILABLE / RECOVERING` لكل خدمة، وإحصاءات PostgreSQL Pool، وحالة Mosquitto وNode-RED، وتفاصيل Spool، وجدول حالة مصادر الماكينات في الفرع الحالي مع الحفاظ الكامل على الهوية البصرية لـ Phase 2.

---

## 3. إعدادات الأمان المطلوبة للتشغيل (`.env`)

لا تُخزّن أي أسرار في المستودع؛ يلزم ضبط المتغيرات التالية في `.env` على خادم الفرع:
- `POSTGRES_PASSWORD`, `MQTT_BACKEND_PASSWORD`, `GRAFANA_ADMIN_PASSWORD`
- `NODERED_ADMIN_USER`, `NODERED_ADMIN_PASS_HASH` (مع تهريب `$` إلى `$$` في Docker Compose), `NODERED_CREDENTIAL_SECRET`
- اختياري: `DB_POOL_MIN_SIZE=2`, `DB_POOL_MAX_SIZE=16`, `SPOOL_MAX_ROWS=50000`, `LOCAL_BRANCH_ID=f1`

---

## 4. نتائج اختبارات الفشل والاستعادة والاختبارات الفعلية (`smart-factor-lab-01`)

1. **Docker Compose Healthchecks (جميع الحاويات الست `healthy`):**
   - `sf-postgres (healthy)`، `sf-mosquitto (healthy)`، `sf-victoriametrics (healthy)`، `sf-nodered (healthy)`، `sf-backend (healthy)`، `sf-frontend (healthy)`.
2. **Vite Frontend Production Build (`docker compose build frontend`):**
   - `✓ 35 modules transformed`, `dist/assets/index-CKKIN0MI.css (17.45 kB)`, `dist/assets/index-DGC-SspP.js (336.94 kB)`, `✓ built in 3.41s`.
3. **اختبارات إعادة التشغيل والتعافي الحية على الخادم التجريبي:**
   - `docker compose restart mosquitto nodered`: استعادة تلقائية للاتصال، `GET /ready` أعاد HTTP `200 HEALTHY`، و`GET /health` أعاد `runtime_status: HEALTHY` لجميع الخدمات (`db`, `mqtt`, `nodered`, `spool`).
   - `docker compose restart postgres`: استعاد `psycopg_pool` الاتصالات تلقائيًا دون إعادة تشغيل الـ Backend (`POST_PG_RESTART_READY: 200`, `pool_size: 5`, `pool_available: 5`).
4. **اختبارات `pytest` الكاملة على PostgreSQL 16 وMosquitto MQTTS وNode-RED الحقيقية:**
   - **40 اختبارًا ناجحًا (`0 failed`, `0 skipped`)** تشمل 35 اختبارًا سابقًا (Phase 3A + 3B + 3B.1 + 3B.2 + 3B.3) و5 مجموعات جديدة في [test_phase3c_runtime_and_edge.py](file:///d:/manus/smart%20factor/backend/tests/test_phase3c_runtime_and_edge.py):
     - إخفاء الأسرار في السجلات وبقاء سياسة **PLC Read-Only** (`Modbus FC06` و`S7 WRITE_DB` مرفوضان).
     - متانة Edge Spool (WAL)، منع التكرار، التفريغ الزمني للرسائل غير المرتبة، العزل في Dead-Letter، ورفض الإدخال عند الامتلاء (`SPOOL_CAPACITY_EXCEEDED`) دون حذف القراءات غير المرسلة.
     - Lifespan + `psycopg_pool` + محاكاة انقطاع PostgreSQL (`/ready -> 503 UNAVAILABLE`) + التخزين في Spool + الاستعادة والتفريغ Idempotent دون مضاعفة الصفوف في PostgreSQL 16.
     - رفض Mosquitto MQTTS الحقيقي للاتصال المجهول (`anonymous`) وكلمة المرور الخاطئة.
     - رفض Node-RED Admin API الحقيقي للوصول غير المصرح به إلى `/flows` برمز HTTP `401`.

---

## 5. النقاط المؤجلة والقيود المتبقية بصراحة

- **تحذيرات `paho-mqtt` Callback API v1 (3 تحذيرات في `pytest`):** تمت إزالة جميع تحذيرات FastAPI `@app.on_event` الأربعة، وتبقت 3 تحذيرات بسيطة من `paho-mqtt` v2 حول `CallbackAPIVersion.VERSION1` (لا تؤثر على التشغيل ويمكن ترقيتها لاحقًا).
- **اختبارات المتصفح التفاعلية (Playwright E2E):** لم تُشغّل اختبارات متصفح آلية؛ التحقق شمل Production Build (`vite build`) وتشغيل حاوية Nginx واختبارات `/api/v1/system/runtime` و`/ready` و`/health`.
- **النسخ الاحتياطي الآلي لـ PostgreSQL (`pg_dump`) والتكامل الميداني مع PLCs حقيقية ومحولات ERP ومزامنة الفروع:** مؤجلة للمراحل التالية وفق الخطة المعتمدة.
