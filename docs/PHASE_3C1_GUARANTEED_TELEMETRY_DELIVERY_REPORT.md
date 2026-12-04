# تقرير المرحلة 3C.1 – ضمان تسليم البيانات الصناعية ونزاهة إقرار MQTT (Phase 3C.1)

## 1. المشكلات الأصلية التي تم اكتشافها في مسار الاستقبال

كشفت المراجعة الهندسية لمسار استقبال Telemetry بعد Phase 3C عن أربع ثغرات جوهرية قد تؤدي إلى فقدان صامت لقراءات صناعية أو إظهار بيانات غير محفوظة في الواجهة:

1. **تحديث الحالة والواجهة وإرجاع HTTP 202 قبل ضمان الحفظ الدائم (`_ingest_internal`):**
   - كان `_ingest_internal` يحدّث `latest` و`counts` و`commercial.record_sample` ويبثّ عبر WebSocket للواجهة ثم يستدعي `db_insert` دون فحص نتيجته؛ فإذا تعذّر الحفظ في PostgreSQL **و**كان الـ Edge Spool ممتلئًا أو غير متاح، كانت الواجهة تعرض قراءة لم تُحفظ، وكان `POST /api/v1/telemetry` يعيد HTTP `202` كاذبًا.
2. **إرسال MQTT `PUBACK` قبل اكتمال الحفظ الدائم (`mqtt_on_message`):**
   - كان عميل Paho MQTT يعمل بوضع الإقرار التلقائي (Auto-ACK) بينما `mqtt_on_message` يطلق الحفظ بشكل غير متزامن (`fire-and-forget`)، فيُرسَل `PUBACK` لـ Mosquitto قبل كتابة القراءة في PostgreSQL أو SQLite Spool.
3. **حذف صامت للتعارضات داخل Edge Spool (`spool.py`):**
   - كان `SpoolBuffer.enqueue` يكتفي بالتحقق من تطابق `(target, dedup_key)` (`factory_id|machine_id|ts`) دون مقارنة الحقول العشرين، مما يؤدي إلى إسقاط قراءة ثانية تحمل قيم قياس مختلفة لنفس الطابع الزمني أثناء انقطاع PostgreSQL.
4. **فتح `httpNodeRoot: "/api"` افتراضيًا في Node-RED (`deploy/nodered/settings.js`):**
   - كانت واجهة HTTP Nodes مفعّلة افتراضيًا على `/api` بدون مصادقة إذا لم تُضبط `NODERED_HTTP_USER/PASS_HASH` رغم أن النظام يعتمد كليًا على MQTT TLS.

---

## 2. التصميم النهائي وسلوك النظام عند كل حالة فشل

### أ. الحفظ الدائم أولًا (`Durable-First Ingestion`) في [main.py](file:///d:/manus/smart%20factor/backend/app/main.py)
- تعيد `db_insert(item)` و`vm_insert(item)` نتيجة صريحة (`durable: True/False`, `via: "postgres"|"spool"|"none"`, `conflict`, `reason`).
- في `_ingest_internal`:
  - لا يتم تحديث `latest` أو `counts` أو `commercial` أو البث عبر WebSocket إلا **بعد** تحقق `pg_res["durable"] is True` (سواء عبر PostgreSQL أو SQLite Spool).
  - إذا فشل الحفظ في PostgreSQL **و**فشل الحفظ في Spool معًا: يُسجل خطأ `telemetry.delivery_failed`، وتُحدَّث حالة `edge_spool` إلى `UNAVAILABLE`، ويعيد `POST /api/v1/telemetry` رمز **HTTP `503 Service Unavailable`** مع ترويسة `X-Backpressure: SPOOL_CAPACITY_EXCEEDED` دون تلويث الواجهة ببيانات غير محفوظة.

### ب. الإقرار اليدوي لرسائل MQTT QoS 1 (`Paho v2` + `manual_ack_set(True)`)
- ترقية عميل MQTT في [main.py](file:///d:/manus/smart%20factor/backend/app/main.py) إلى `CallbackAPIVersion.VERSION2` (مع إزالة جميع تحذيرات Paho v1) وتفعيل **`mqtt_client.manual_ack_set(True)`** مع `clean_session=False`.
- في `mqtt_on_message`:
  - ينتظر التنفيذ المتزامن لنتيجة الحفظ الدائم (`_ingest_internal` أو `db_insert`).
  - يُستدعى **`client.ack(message.mid, message.qos)`** لإرسال `PUBACK` **فقط** عند `res["durable"] is True`.
  - عند `res["durable"] is False` (انقطاع PostgreSQL + امتلاء Spool): **لا يُرسَل `PUBACK`**، ويُسجّل الحدث `mqtt.puback_withheld_not_durable` وتتحول حالة `mqtt` إلى `DEGRADED`؛ وبذلك يحتفظ Mosquitto بالرسالة داخل الـ Persistent Session لإعادة تسليمها فور استعادة المساحة أو قاعدة البيانات.

### ج. مقارنة الحقول العشرين وأرشفة التعارضات في Edge Spool ([spool.py](file:///d:/manus/smart%20factor/backend/app/spool.py))
- يقارن `SpoolBuffer.enqueue` جميع الحقول العشرين المطبّعة (`compute_payload_diff_fields`):
  - **تطابق تام عبر الـ 20 حقلًا:** يُعامل بأمان كـ `deduplicated=True, durable=True`.
  - **اختلاف أي حقل عند نفس المفتاح:** يُحفظ في جدول **`retry_spool_conflicts`** مع `diff_fields` ويُسجَّل تحذير `spool.payload_conflict_preserved` دون حذف أي قراءة.
  - عند تعافي PostgreSQL: يفرّغ `flush_spool_once()` جدول `retry_spool` إلى `telemetry` ويفرّغ `retry_spool_conflicts` مباشرة إلى `telemetry_dedup_archive` (`conflict_type = 'PAYLOAD_CONFLICT'`, `migration_ref = 'spool_conflict_flush'`).

### د. تعطيل `httpNodeRoot` غير المستخدم في Node-RED ([deploy/nodered/settings.js](file:///d:/manus/smart%20factor/deploy/nodered/settings.js))
- تم تعيين `httpNodeRoot: (process.env.NODERED_HTTP_USER && process.env.NODERED_HTTP_PASS_HASH) ? "/api" : false` بحيث تُعطَّل واجهات HTTP Nodes كليًا ما لم تُفعَّل صراحةً بمصادقة كاملة، بينما يظل `httpAdminRoot` محميًا بـ `adminAuth` (Fail-Closed) ويظل `/auth/login` متاحًا لفحص صحة الـ Backend الداخلي.

---

## 3. ملخص سلوك النظام حسب نوع الفشل

| سيناريو الفشل | سلوك `POST /api/v1/telemetry` | سلوك MQTT QoS 1 | حالة `latest` والواجهة | حالة الاستعادة |
|---|---|---|---|---|
| **PostgreSQL متاح** | HTTP `202` (`via: postgres`) | إرسال `PUBACK` بعد الحفظ | تُحدَّث بعد الحفظ | طبيعي (`HEALTHY`) |
| **انقطاع PostgreSQL + Spool متاح** | HTTP `202` (`via: spool`) | إرسال `PUBACK` بعد الحفظ في SQLite WAL | تُحدَّث بعد الحفظ في Spool | تفريغ تلقائي Idempotent عند عودة DB |
| **انقطاع PostgreSQL + Spool ممتلئ** | **HTTP `503`** + `X-Backpressure` | **حجب `PUBACK`** (عدم التأكيد) | **لا تُحدَّث أبدًا** | القراءات غير المرسلة محفوظة، وMosquitto يعيد التسليم عند التعافي |
| **انقطاع VictoriaMetrics** | يحفظ في VM Spool | يستمر عبر PostgreSQL/Spool | طبيعي | تفريغ تلقائي لـ VM Spool عند عودة VM |
| **تعارض Payload بنفس المفتاح أثناء انقطاع DB** | `conflict: True` محفوظة | إرسال `PUBACK` بعد أرشفة التعارض في Spool | لا تُحذف أي قراءة | ترحيل التعارض إلى `telemetry_dedup_archive` عند عودة DB |

---

## 4. نتائج الاختبارات الفعلية على الخادم التجريبي (`smart-factor-lab-01`)

1. **Docker Healthchecks وإعادة تشغيل Backend الحية أثناء بث QoS 1:**
   - جميع الحاويات الست في حالة `(healthy)` (`sf-postgres`, `sf-mosquitto`, `sf-victoriametrics`, `sf-nodered`, `sf-backend`, `sf-frontend`).
   - بعد `docker compose restart backend` أثناء البث الحي: `POST_RESTART_HEALTH: HEALTHY mqtt: HEALTHY last_rx: 2026-12-04T00:46:34.757206+00:00 nodered: HEALTHY spool_pending: 0`.
2. **Vite Production Build (`docker compose build frontend`):** نجاح كامل دون أخطاء.
3. **اختبارات `pytest` الكاملة على PostgreSQL 16 وMosquitto MQTTS وNode-RED الحقيقية:**
   - **45/45 اختبارًا ناجحًا (`0 failed`, `0 skipped`, `1 warning` فقط من `starlette/anyio` — صفر تحذيرات من FastAPI أو Paho!)**
   - تشمل الاختبارات الجديدة في [test_phase3c1_guaranteed_delivery.py](file:///d:/manus/smart%20factor/backend/tests/test_phase3c1_guaranteed_delivery.py):
     - حجب MQTT `PUBACK` عند امتلاء Spool أثناء انقطاع PostgreSQL، وعدم تحديث `latest` أو `counts`، وإرجاع HTTP `503` مع `X-Backpressure: SPOOL_CAPACITY_EXCEEDED` من `POST /api/v1/telemetry`.
     - إرسال MQTT `PUBACK` فقط بعد نجاح الحفظ الدائم في SQLite Spool.
     - التطابق الكامل (20 حقلًا) مقابل تعارض القيم (`power_kw, temp_c`) في Spool وترحيل التعارض إلى `telemetry_dedup_archive` في PostgreSQL 16 دون تكرار صفوف `telemetry`.
     - انقطاع VictoriaMetrics وتفريغ VM Spool عند الاستعادة.
     - اتصال Paho MQTT v2 (`CallbackAPIVersion.VERSION2` + `manual_ack_set(True)`) بـ Mosquitto 8883 TLS الحقيقي.
     - رفض Node-RED الحقيقي لـ `/flows` (`401`) وتعطيل `/api/test` (`401/404`) مع بقاء `/auth/login` (`200`) للفحص الداخلي.

### ما لم يُختبر آليًا (بصراحة)
- لم تُشغّل اختبارات متصفح آلية (Playwright E2E) أو اختبارات ضغط طويلة الأمد على PLC ميداني فعلي (نطاق المراحل الميدانية القادمة).
