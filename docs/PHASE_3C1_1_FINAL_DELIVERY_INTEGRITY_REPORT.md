# تقرير المرحلة 3C.1.1 – الإغلاق النهائي لنزاهة تسليم البيانات الصناعية (Phase 3C.1.1)

## 1. الأسباب الجذرية للمشكلات المتبقية من Phase 3C.1

كشفت المراجعة النهائية لمسار تسليم البيانات الصناعية عن أربع نقاط محددة تم إغلاقها جذريًا في هذه المرحلة:

1. **إثبات دورة إقرار MQTT QoS 1 الفعلية بين Paho وMosquitto:**
   - كانت اختبارات 3C.1 تعتمد على Spy Client لإثبات حجب `PUBACK`؛ لم يكن هناك اختبار تكامل حقيقي يثبت إعادة تسليم Mosquitto لرسالة QoS 1 غير مُقرَّة بعد انقطاع/إعادة تشغيل العميل ثم توقف إعادة التسليم بعد إرسال `PUBACK` الفعلي عقب الحفظ في PostgreSQL 16.
2. **احتمال تكرار سجل التعارض عند الانهيار بين PostgreSQL Commit وحذف SQLite:**
   - كان `flush_spool_once()` يدرج صفوف `retry_spool_conflicts` في `telemetry_dedup_archive` دون مفتاح فريد (`conflict_key`) أو `ON CONFLICT DO NOTHING`؛ وبالتالي فإن تعطل الـ Backend بعد نجاح Commit في PostgreSQL وقبل حذف الصف من SQLite كان سيُنتج صف تعارض مكررًا عند إعادة التشغيل.
3. **حذف تعارضات VictoriaMetrics من SQLite دون أرشفتها في مخزن دائم:**
   - كان `flush_spool_once()` يدرج صفوف `target == 'postgres'` فقط في PostgreSQL ثم يحذف جميع `flushed_cids` من SQLite بما فيها صفوف `target == 'victoriametrics'`.
4. **غياب الحفظ الدائم لرسائل `GATEWAY_LWT` قبل إرسال `PUBACK`:**
   - كانت رسائل `GATEWAY_LWT` تُحدّث الذاكرة فقط ثم ترسل `PUBACK` فورًا دون حفظ دائم في PostgreSQL أو Spool؛ كما أظهر الاختبار الفعلي أثناء التطوير أن تضمين `mqtt_mid` (معرف حزمة النقل المتغيّر عند إعادة الإرسال) داخل حساب `event_key` كان يكسر التفرد عند إعادة التسليم، فتم فصله بحيث يُحفظ `mqtt_mid` في `payload_json` للتدقيق بينما يُحسب `event_key` من محتوى الحدث الثابت فقط.

---

## 2. الملفات والتغييرات المنفذة

1. **[0014_phase3c11_delivery_int.py](file:///d:/manus/smart%20factor/backend/alembic/versions/0014_phase3c11_delivery_int.py)** (`0014_phase3c11_delivery_int`، تتبع `0013_phase3b3_audit_evidence`):
   - إضافة العمود `conflict_key TEXT NULL` والفهرس الفريد الجزئي **`uq_telemetry_dedup_archive_conflict_key ON telemetry_dedup_archive (factory_id, conflict_key) WHERE conflict_key IS NOT NULL`**.
   - إنشاء جدول **`gateway_events`** مع قيد تفرد **`UNIQUE (branch_id, event_key)`** وفهرس `ix_gateway_events_branch_ts`.
2. **[spool.py](file:///d:/manus/smart%20factor/backend/app/spool.py):**
   - حساب مفتاح SHA-256 ثابت **`conflict_key`** (`compute_conflict_key`) وتخزينه بفهرس فريد `uq_retry_spool_conflicts_key` في SQLite.
   - إضافة جدول **`retry_spool_gateway_events`** ودوال `enqueue_gateway_event` / `fetch_gateway_events` / `delete_gateway_event_ids` مع نفس سياسة السعة القصوى (`PRESERVE_UNSENT_REJECT_NEW`).
3. **[main.py](file:///d:/manus/smart%20factor/backend/app/main.py):**
   - في `flush_spool_once()`: ترحيل **جميع** تعارضات `retry_spool_conflicts` (لكل من `postgres` و`victoriametrics` مع `migration_ref = spool_conflict_flush_postgres | spool_conflict_flush_victoriametrics`) إلى `telemetry_dedup_archive` عبر `ON CONFLICT (factory_id, conflict_key) WHERE conflict_key IS NOT NULL DO NOTHING`، وعدم حذفها من SQLite إلا **بعد** نجاح Commit في PostgreSQL.
   - إضافة `persist_gateway_event()` (PostgreSQL أولًا، ثم `retry_spool_gateway_events` عند انقطاع DB) وربط `mqtt_on_message` بها بحيث **يُحجب `PUBACK` لرسائل `GATEWAY_LWT`** إذا تعذّر الحفظ الدائم في كليهما، مع تفريغ Idempotent إلى `gateway_events` عند تعافي PostgreSQL.
4. **[test_phase3c11_delivery_closure.py](file:///d:/manus/smart%20factor/backend/tests/test_phase3c11_delivery_closure.py):** اختبارات تكامل حقيقية على Mosquitto MQTTS 8883 وPostgreSQL 16.

---

## 3. تصميم دورة التسليم والإقرار بعد الإصلاح

1. **استقبال Telemetry أو `GATEWAY_LWT` عبر MQTT QoS 1 (`clean_session=False`, `manual_ack_set(True)`):**
   - فحص عزل الفرع (`factory_id == LOCAL_BRANCH_ID`).
   - محاولة الحفظ الدائم في PostgreSQL (`telemetry` أو `gateway_events`) ← عند تعذر PostgreSQL، الحفظ الدائم في SQLite WAL Spool (`retry_spool` / `retry_spool_conflicts` / `retry_spool_gateway_events`).
   - **فقط بعد تأكيد `durable == True`:** تحديث الذاكرة والواجهة وإرسال **`client.ack(mid, qos)` (`PUBACK`)**.
   - **عند `durable == False`:** حجب `PUBACK` فيحتفظ Mosquitto بالرسالة في الجلسة المستمرة لإعادة التسليم عند التعافي.
2. **التفريغ والتعافي (`flush_spool_once`):**
   - كل من `telemetry` و`telemetry_dedup_archive` (`conflict_key`) و`gateway_events` (`event_key`) محمية بقيود فريدة في PostgreSQL (`ON CONFLICT DO NOTHING`)، ولا يُحذف أي صف من SQLite إلا بعد Commit ناجح في PostgreSQL.

---

## 4. نتائج الاختبارات الفعلية وسيناريوهات الانهيار والاستعادة (`smart-factor-lab-01`)

1. **مهاجرة قاعدة البيانات الحية:** `docker exec sf-backend alembic upgrade head` ← نجحت إلى `0014_phase3c11_delivery_int`.
2. **بناء الـ Backend والـ Frontend (Vite) وفحوصات Docker:** جميع الحاويات الست في حالة `(healthy)`.
3. **مجموعة اختبارات `pytest` الكاملة على Mosquitto MQTTS 8883 وPostgreSQL 16 الحقيقيين:**
   - **49/49 اختبارًا ناجحًا (`0 failed`, `0 skipped`, `1 warning` خارجي من `starlette/anyio`)**:
     - **`test_01_real_mosquitto_qos1_manual_puback_redelivery_and_crash_restart`:** اتصال Paho v2 حقيقي بـ `mosquitto:8883` TLS، استلام رسالة QoS 1 حية، حجب `PUBACK` وفصل الاتصال (محاكاة انهيار)، إعادة الاتصال بنفس `client_id` ← **إعادة تسليم Mosquitto لنفس الرسالة بالضبط**، الحفظ الدائم في PostgreSQL 16 ثم إرسال `client.ack()` ← إعادة الاتصال ثالثة ← **عدم إعادة تسليم الرسالة مجددًا**.
     - **`test_02_idempotent_conflict_archival_crash_between_pg_commit_and_sqlite_delete`:** حقن انهيار (`RuntimeError`) مباشرة بعد PostgreSQL Commit وقبل حذف SQLite ← عند الاستعادة أُزيل الصف من SQLite وبقي صف واحد فقط (`count == 1`) في `telemetry_dedup_archive` دون أي تكرار.
     - **`test_03_victoriametrics_conflict_archived_to_postgresql_before_sqlite_delete`:** بقاء تعارض VM في SQLite أثناء انقطاع PostgreSQL، وترحيله الدائم إلى `telemetry_dedup_archive` (`spool_conflict_flush_victoriametrics`) قبل حذفه من SQLite عند عودة PostgreSQL.
     - **`test_04_gateway_lwt_durable_before_puback_spool_recovery_and_branch_isolation`:** حجب `PUBACK` لـ `GATEWAY_LWT` عند امتلاء Spool، التخزين والتفريغ Idempotent إلى `gateway_events` حتى عند إعادة التسليم بـ `mqtt_mid` مختلف (`count == 1`)، ورفض `GATEWAY_LWT` من فرع `f2` على حدود فرع `f1`.

---

## 5. القيود المتبقية بصراحة

- لم تُشغّل اختبارات متصفح آلية (Playwright E2E) لعدم تغيير الواجهة الأمامية في 3C.1.1.
- النسخ الاحتياطي الآلي لـ PostgreSQL (`pg_dump`) والتكامل الميداني مع PLCs حقيقية ومحولات ERP ومزامنة الفروع مؤجلة للمراحل التالية وفق الخطة المعتمدة.
