# تقرير مراجعة إغلاق المرحلة 3A (Phase 3A Security & Reliability Closure Review)

**تاريخ الإغلاق:** 2026-12-03  
**المرجع الأساسي الذي تمت مراجعته:** Commit `b056cc64c979222c589b08397f87499cc01d7492`  
**الهدف:** التحقق الفعلي من 5 نقاط أمنية واعتمادية حرجة في تنفيذ المرحلة 3A، وإصلاح كل مشكلة ثبت وجودها، وإثبات الإصلاح باختبارات حقيقية على PostgreSQL 16.

---

## ملخص نتائج التحقق والإصلاح

| # | النقطة التي تم فحصها | الحكم الفعلي | التعديل الهندسي المنفذ | الاختبار الفعلي المثبت |
| :-: | :--- | :--- | :--- | :--- |
| 1 | **Login Lockout Transaction** | **مشكلة فعلية مؤكدة** | فصل `raise PermissionError(...)` خارج كتلة `with db_connection() as conn:` في `backend/app/auth.py` بحيث يتم `COMMIT` لتحديث `failed_login_attempts` و`locked_until` قبل رمي الخطأ، مع إعادة تصفير العداد بعد انتهاء مدة القفل. | `test_login_lockout_persists_and_expires` (**PASSED** على PostgreSQL 16) |
| 2 | **IP Rate Limiting** | **مشكلة فعلية مؤكدة** | استبدال المحدد المعتمد على ذاكرة العملية بجدول PostgreSQL دائم `login_rate_limits` (ترحيل Alembic `0006`) وفئة `DatabaseIpRateLimiter` تعمل عبر جميع الـ Workers وتصمد بعد إعادة التشغيل، دون إضافة Redis أو اعتماد خارجي. | `test_db_ip_rate_limiter_multi_worker_and_recovery` (**PASSED**) + فحص إعادة تشغيل فعلي (`BEFORE_RESTART_LIMITED: True` → `docker compose restart backend` → `AFTER_RESTART_LIMITED: True`) |
| 3 | **Branch Data Isolation** | **مشكلة فعلية مؤكدة** | إضافة `principal.effective_branch()` في `rbac.py` وفرض التصفية والتحقق بـ `branch_id` في جميع استعلامات القراءة والإضافة والتعديل في `auth.py` و`repositories.py` و`commercial.py` و`enterprise.py` و`main.py` (المستخدمون، CMMS، أوامر الشغل، التوقفات، التنبيهات، ERP، أوامر التحكم، سجل التدقيق، وبيانات الماكينات)، مع رفض أي محاولة عبور فروع برمز `403 Forbidden`. | `test_branch_data_isolation_across_two_branches` (**PASSED** بين فرعي `f1` و`f2`) |
| 4 | **Database Failure Handling** | **مشكلة فعلية مؤكدة** | تعريف `DatabaseUnavailableError` و`DatabaseIntegrityError` في `db.py`، وإزالة جميع كتل `except Exception: pass / return []` الصامتة من `repositories.py` و`commercial.py` و`enterprise.py` و`auth.py`، وتسجيل معالج أخطاء عام في `main.py` يُرجع `HTTP 503 Service Unavailable` برسالة آمنة لا تكشف أي تفاصيل داخلية. | `test_database_outage_returns_503_on_reads_and_writes` (**PASSED** — أثبت `DatabaseUnavailableError` و`HTTP 503` وعدم تسريب أي بيانات اتصال) |
| 5 | **Atomic First Admin Bootstrap** | **مشكلة فعلية مؤكدة** | تنفيذ `AuthStore.bootstrap_first_admin()` داخل معاملة PostgreSQL واحدة محمية بقفل استشاري ذري `SELECT pg_advisory_xact_lock(73910421)` يمنع أي حالة سباق (TOCTOU) عند تزامن طلبات إنشاء أول مسؤول، ويرفض جميع الطلبات اللاحقة برمز `409 Conflict`. | `test_concurrent_bootstrap_allows_strictly_one_admin` (**PASSED** — 6 خيوط متزامنة عبر `threading.Barrier(6)`: فوز طلب واحد فقط ورفض 5 بـ `BootstrapAlreadyInitializedError`) |

---

## تفاصيل المشكلات المكتشفة والإصلاحات

### 1. Login Lockout Transaction Rollback (مشكلة فعلية)
- **المشكلة قبل الإصلاح:** في `authenticate_and_create_session()` كان يتم تنفيذ `UPDATE users SET failed_login_attempts = ..., locked_until = ...` ثم رمي `raise PermissionError(...)` داخل نفس كتلة `with db_connection() as conn:`، مما كان يدفع مدير السياق لتنفيذ `conn.rollback()` وإلغاء تحديث عداد المحاولات والقفل بالكامل.
- **الإصلاح:** تخزين رمز الخطأ `failure_code` داخل الكتلة والخروج الطبيعي من `with db_connection()` لإتمام `COMMIT` فعلي في PostgreSQL، ثم رمي `PermissionError(failure_code)` بعدها.

### 2. IP Rate Limiting (مشكلة فعلية)
- **المشكلة قبل الإصلاح:** كان `IpRateLimiter` يحفظ الطوابع الزمنية في قاموس `dict` بالذاكرة، ما يعني ضياع الحد عند إعادة تشغيل الحاوية وتفككه عند تشغيل أكثر من Worker.
- **الإصلاح:** إضافة جدول `login_rate_limits (id, ip_address, attempted_at)` مع فهرس مركب `(ip_address, attempted_at DESC)` عبر ترحيل `0006_security_closure_fixes.py`، واستبداله بـ `DatabaseIpRateLimiter` الذي يعمل بصورة مشتركة بين جميع الـ Workers ويصمد بعد إعادة التشغيل مع تنظيف تلقائي للسجلات المنتهية.

### 3. Branch Data Isolation (مشكلة فعلية)
- **المشكلة قبل الإصلاح:** وجود عمود `branch_id` في الجداول لم يكن مصحوبًا بشرط `WHERE branch_id = %s` في استعلامات القراءة أو التعديل، فكان يمكن لمستخدم من فرع `f2` رؤية مستخدمي أو سجلات `f1` أو تعديلها بتغيير المعرّف في طلب API.
- **الإصلاح:**
  - تصفية `GET /api/v1/users` و`GET /api/v1/audit-logs` و`GET /api/v1/enterprise/suite` و`GET /api/v1/dashboard/commercial` و`GET /api/v1/machines` و`GET /api/v1/summary` و`GET /api/v1/reports/shift.csv` وفق `principal.effective_branch()`.
  - التحقق الصارم ومنع العبور بين الفروع (`403 Forbidden`) في `POST /api/v1/users`، `PATCH /api/v1/users/{id}`، `PUT /api/v1/work-orders/{machine_id}`، `POST /api/v1/downtime/annotate`، `PUT /api/v1/cmms/work-orders/{id}/status`، `POST /api/v1/control/command`، `POST /api/v1/integrations/erp`، و`POST /api/v1/integrations/erp/{conn_id}/sync`.

### 4. Database Failure Handling (مشكلة فعلية)
- **المشكلة قبل الإصلاح:** دوال القراءة في `repositories.py` كانت تُرجع `[]` أو `{}` عند أي خطأ، ودوال الكتابة في `commercial.py` و`enterprise.py` كانت تبتلع الأخطاء بـ `except Exception: pass` فتُظهر نجاحًا كاذبًا (`200/201`) رغم عدم حفظ العملية.
- **الإصلاح:** رفع `DatabaseUnavailableError` صراحةً عند أي فشل اتصال أو تشغيل في PostgreSQL، ومعالجته مركزيًا في FastAPI بإرجاع `HTTP 503 Service Unavailable` مع رسالة عامة آمنة دون كشف أي تفاصيل داخلية.

### 5. Atomic First Admin Bootstrap (مشكلة فعلية)
- **المشكلة قبل الإصلاح:** التحقق عبر `has_any_users()` ثم `create_user()` في معاملتين منفصلتين كان يتيح لطلبين متزامنين إنشاء حسابي `system_admin`.
- **الإصلاح:** دمج الفحص وإنشاء الحساب وإنشاء الجلسة داخل معاملة PostgreSQL واحدة محمية بـ `pg_advisory_xact_lock(73910421)`.

---

## نتائج الاختبارات الفعلية على الـ VM (`smart-factor-lab-01` — PostgreSQL 16)

تم تطبيق الترحيل `0006_security_closure_fixes` وإعادة بناء `sf-backend` ثم تنفيذ `docker exec sf-backend pytest -v`:

- **النتيجة الإجمالية:** **`13 passed in 28.27s`** (صفر فشل، صفر تخطي):
  - 8 اختبارات من `tests/test_oee_and_protocols.py` (بدون أي تراجع في OEE أو PLC Read-Only أو RBAC أو Watchdog/LWT).
  - 5 اختبارات إغلاق فعلية على PostgreSQL من `tests/test_phase3a_closure.py`:
    1. `test_login_lockout_persists_and_expires` — **PASSED**
    2. `test_db_ip_rate_limiter_multi_worker_and_recovery` — **PASSED**
    3. `test_branch_data_isolation_across_two_branches` — **PASSED**
    4. `test_database_outage_returns_503_on_reads_and_writes` — **PASSED**
    5. `test_concurrent_bootstrap_allows_strictly_one_admin` — **PASSED**
- **اختبار إعادة تشغيل حقيقي لـ Rate Limiter:** `BEFORE_RESTART_LIMITED: True` → `docker compose restart backend` → `AFTER_RESTART_LIMITED: True`.
- **سياسة PLC Read-Only:** محفوظة بالكامل دون إضافة أي مسار تحكم بالماكينات.

---

## المخاطر المتبقية (نطاق المرحلة 3B)

1. **تدوير كلمة مرور PostgreSQL على الـ VM الإنتاجية** وتأمين منفذ Node-RED `1880` بملف `settings.js` وحصر المنافذ الداخلية على `127.0.0.1` وتفعيل `COOKIE_SECURE=true` خلف HTTPS.
2. **استبدال `@app.on_event` بـ FastAPI `lifespan`** وإضافة Connection Pooling (`psycopg_pool`).
3. **الانتقال للمرحلة 3B:** دقة حسابات OEE الزمنية، وتكامل الطاقة الحقيقي، ونقل باقي الكتالوجات الثابتة (`machine_profiles`, `assets_registry`, `alarm_rules`) إلى PostgreSQL.
