# تقرير المرحلة الثالثة (Phase 3A): الأساس الأمني واستمرارية البيانات في Backend

**تاريخ الإعداد:** 2026-12-03  
**نطاق المرحلة:** بناء نظام مصادقة وإدارة مستخدمين وجلسات حقيقي، وتطبيق صلاحيات Deny-by-Default على جميع نقاط API وWebSocket، وإزالة جميع الأسرار والمفاتيح الثابتة من المستودع والواجهة، ونقل البيانات التشغيلية الأساسية إلى PostgreSQL مع تهيئة المخطط لمعمارية الفروع المحلية المتعددة (On-Premises Multi-Branch)، والتحقق الفعلي على بيئة التشغيل (VM).

---

## 1. الوضع قبل التنفيذ والمشكلات الأمنية المكتشفة

قبل بدء المرحلة 3A، كشفت المراجعة الفعلية للكود عن الفجوات الحرجة التالية:
1. **غياب نظام تسجيل دخول وحسابات مستخدمين:** الاعتماد على 5 مفاتيح اختبارية ثابتة (`X-API-Key`) مضمّنة صراحةً في `backend/app/rbac.py` ومكتوبة داخل كود الواجهة الأمامية `frontend/src/services/api.js`.
2. **نقاط API حساسة مفتوحة بلا مصادقة:** `/api/v1/enterprise/suite` (التي كانت تسرّب `audit_logs` بالكامل متجاوزةً صلاحية `audit:read`)، `/api/v1/telemetry`، `/api/v1/alerts/{id}/ack`، `/api/v1/dashboard/commercial`، `/api/v1/machines`، `/api/v1/summary`، `/api/v1/reports/shift.csv`، `/api/v1/ai/ask`، وWebSocket `/ws`.
3. **أسرار وكلمات مرور ثابتة في المستودع:** كلمات مرور معملية ثابتة داخل `docker-compose.yml` و`backend/app/main.py` و`backend/alembic/env.py` و`deploy/grafana/provisioning/datasources/datasources.yml`.
4. **ضياع البيانات التشغيلية عند إعادة التشغيل:** الجداول المنشأة في هجرات Alembic (`0003` و`0004`) لم تكن مستخدمة في الكود، فكانت أوامر الشغل والتوقفات وCMMS وسجل أوامر التحكم وموصلات ERP وإعدادات OEE وتأكيدات الإنذار تُفقد بالكامل عند إعادة تشغيل `sf-backend`.

---

## 2. القرارات الهندسية وأسباب اختيارها

| المجال | القرار الهندسي المعتمد | سبب الاختيار للبيئة الصناعية المحلية (On-Premises) |
| :--- | :--- | :--- |
| **آلية المصادقة والجلسات** | **جلسات مخزنة في PostgreSQL (`user_sessions`) برموز عشوائية 256-bit (تُخزن كـ SHA-256 Hash فقط)** عبر `HttpOnly + SameSite=Lax` Cookie (`sf_session`) مع دعم `Authorization: Bearer`. | في المصانع، الإلغاء الفوري للجلسة عند تعطيل حساب أو انتهاء وردية أو تغيير كلمة المرور أمر إلزامي، وهو ما تضمنه الجلسات القابلة للإلغاء بعكس JWT عديم الحالة. كما يمنع `HttpOnly` سرقة الرمز عبر XSS، ويمنع تخزين الهاش استغلال الجلسات حتى لو تسربت نسخة DB. |
| **حماية CSRF** | إلزام ترويسة `X-Requested-With: SmartFactory` على جميع الطلبات المغيّرة للحالة (`POST/PUT/PATCH/DELETE`) عند المصادقة بالـ Cookie. | حاجز قياسي خفيف يمنع هجمات Cross-Site Request Forgery دون تعقيد تجربة SPA. |
| **تشفير كلمات المرور** | خوارزمية **`scrypt`** المدمجة في OpenSSL/Python 3.12 (`N=16384, r=8, p=1` + ملح عشوائي 16 بايت + مقارنة ثابتة الزمن `hmac.compare_digest`). | دالة اشتقاق مقاومة للذاكرة (Memory-Hard KDF) ومعتمدة أمنيًا دون تبعيات C خارجية قد تعرقل بناء الحاويات. |
| **إنشاء أول مسؤول (Bootstrap)** | نقطة `POST /api/v1/auth/bootstrap` تعمل **فقط عندما يكون جدول `users` فارغًا** (وتُغلق نهائيًا برمز `409 Conflict` بعد إنشاء أول مسؤول)، أو عبر متغيرات بيئة اختيارية وقت التشغيل فقط. | يضمن عدم وجود أي كلمة مرور افتراضية داخل المستودع أو GitHub. |
| **حماية Brute-Force** | قفل مؤقت للحساب في PostgreSQL بعد 5 محاولات فاشلة (`LOCKOUT_MINUTES=5`) + محدد معدل لكل IP (`IpRateLimiter`) مع تسجيل كل محاولة في `audit_logs`. | يحمي حسابات المشغلين والإدارة من التخمين المتكرر داخل الشبكة المحلية. |
| **معمارية الفروع المحلية** | إنشاء جدول `branches` وإضافة `branch_id` و`scope` (`branch` / `global`) على `users` و`user_sessions` وجميع الجداول التشغيلية. | يهيئ النظام محليًا لكل فرع مستقل دون أي اعتماد على Cloud خارجي، ويضمن عدم الحاجة لإعادة بناء المخطط عند تفعيل المزامنة المركزية لاحقًا. |

---

## 3. ما تم تنفيذه فعليًا

### 3.1 طبقة Backend والأمان (`backend/app/`)
- **`backend/app/db.py` (جديد):** طبقة إدارة اتصال ومعاملات PostgreSQL مع `commit/rollback` تلقائي وإلزام `DATABASE_URL` من البيئة دون كلمات مرور ثابتة.
- **`backend/app/auth.py` (جديد):** `hash_password`/`verify_password` بـ `scrypt`، `AuthStore` لإدارة المستخدمين والجلسات والقفل المؤقت وتغيير كلمة المرور (مع إلغاء جميع الجلسات الأخرى)، و`IpRateLimiter`.
- **`backend/app/rbac.py` (محدث بالكامل):**
  - إزالة جميع المفاتيح الثابتة.
  - تطبيق مبدأ **Deny by Default** عبر `require_authenticated` و`require_permission` و`require_telemetry_ingest` (التي تقبل `X-Gateway-Key` للبوابات أو مستخدمًا مصرحًا له بـ `telemetry:ingest`).
  - تطبيق فحص CSRF وحفظ جميع محاولات الوصول المصرح بها والمرفوضة في `audit_logs` مع `branch_id`.
- **`backend/app/repositories.py` (جديد):** مستودع `OperationalRepository` لحفظ واسترجاع: `work_orders`، `downtime_events`، `cmms_work_orders`، `control_command_logs`، `erp_connections`، `erp_sync_logs`، و`system_settings` (`ideal_cycle_time_ms` و`acknowledged_alerts`).
- **`backend/app/main.py` و`commercial.py` و`enterprise.py`:**
  - إضافة نقاط المصادقة وإدارة المستخدمين: `/api/v1/auth/status`, `/api/v1/auth/bootstrap`, `/api/v1/auth/login`, `/api/v1/auth/logout`, `/api/v1/auth/me`, `/api/v1/auth/change-password`, `/api/v1/users`, `PATCH /api/v1/users/{user_id}`.
  - حماية **جميع** نقاط API التشغيلية وWebSocket `/ws` (يرفض الاتصالات غير المصادق عليها برمز `4401`).
  - إغلاق تسريب سجل التدقيق: `/api/v1/enterprise/suite` لا تُرجع `event_logs` إلا للمستخدم الذي يمتلك صلاحية `audit:read`.
  - الحفاظ الصارم على سياسة **PLC Read-Only** (حظر Modbus FC05/06/15/16/23 وS7 Write و`PLC_START`/`PLC_STOP` مع تسجيل كل محاولة في PostgreSQL).

### 3.2 إزالة الأسرار وتهيئة البيئة
- إزالة جميع كلمات المرور الثابتة من `docker-compose.yml` و`backend/alembic/env.py` و`backend/app/main.py` و`deploy/grafana/provisioning/datasources/datasources.yml`.
- إضافة قالب آمن `.env.example` خالٍ من أي قيم حقيقية.

### 3.3 التكامل مع الواجهة الأمامية (الحفاظ على تصميم المرحلة الثانية)
- **`frontend/src/services/api.js`:** إزالة جميع مفاتيح الاختبار، وتفعيل `credentials: 'include'` وترويسة `X-Requested-With: SmartFactory`.
- **`frontend/src/pages/LoginPage.jsx` (جديد):** واجهة تسجيل دخول صناعية هادئة تدعم تلقائيًا شاشة «إعداد أول حساب مسؤول» عند عدم وجود مستخدمين، وتدعم العربية/الإنجليزية والوضعين الداكن والفاتح.
- **`frontend/src/App.jsx` و`Topbar.jsx` و`AdminSettingsPage.jsx`:** التحقق من الجلسة عبر `/api/v1/auth/me`، عرض المستخدم النشط وزر تسجيل الخروج في الشريط العلوي، وتفعيل إدارة المستخدمين (إنشاء، تعطيل/تفعيل) لـ `system_admin` وتغيير كلمة المرور في تبويب الأمان.

---

## 4. التغييرات على قاعدة البيانات (Alembic Migration `0005`)

تمت إضافة الترحيل الإضافي غير المدمّر `backend/alembic/versions/0005_auth_and_branch_foundation.py`:
- إنشاء جدول **`branches`** مع البذرة المحلية الافتراضية للفرع (`f1`).
- إنشاء جدول **`users`** (فريد على `username`، ربط `branch_id`، `scope`، `is_active`، `failed_login_attempts`، `locked_until`).
- إنشاء جدول **`user_sessions`** (`token_hash` فريد، `ON DELETE CASCADE`، `expires_at`، `revoked_at`).
- إنشاء جدول **`system_settings`** لحفظ الإعدادات الدائمة مثل `ideal_cycle_time_ms` و`acknowledged_alerts`.
- إضافة عمود `branch_id TEXT NOT NULL DEFAULT 'f1'` بصورة غير مدمرة (`ADD COLUMN IF NOT EXISTS`) إلى 8 جداول تشغيلية قائمة.

---

## 5. الاختبارات ونتائجها الفعلية (منفذة على بيئة الـ VM)

تم النشر والتجربة الفعلية على خادم الاختبار (`smart-factor-lab-01` — `/opt/smart-factor` مع PostgreSQL 16 وDocker):

| الاختبار / الفحص | النتيجة | الدليل الفعلي |
| :--- | :--- | :--- |
| فحص النحو البرمجي ونظافة الأسرار محليًا | **نجح** | `py_compile OK: 15 files` و`0 hardcoded secrets` في الكود والتهيئة. |
| تطبيق ترحيل Alembic `0005_auth_and_branch_foundation` على PostgreSQL 16 | **نجح** | `Running upgrade 0004_enterprise_suite -> 0005_auth_and_branch_foundation` بدون أخطاء. |
| بناء الواجهة الأمامية (`vite build` داخل Docker) | **نجح** | `35 modules transformed` في `2.08s` (`index-DXDJU7PA.js`, `index-CKKIN0MI.css`). |
| تشغيل مجموعة اختبارات **`pytest -v`** داخل `sf-backend` ضد PostgreSQL 16 | **نجح (8/8)** | `8 passed in 9.89s`: شملت تشفير `scrypt`، حسابات OEE، قفل Read-Only، Watchdog/LWT، رفض 11 نقطة غير مصادق عليها بـ `401`، دورة Login/Cookie/CSRF/Logout، ومصفوفة RBAC للأدوار الـ 5 وإغلاق تسريب `audit_logs`. |
| فحص الوصول المباشر غير المصادق عليه لـ `/api/v1/enterprise/suite` على الخدمة الحية | **نجح** | أعاد `401 Unauthorized` (`LIVE_UNAUTH_CHECK: 401 OK`). |
| اختبار استمرارية البيانات بعد إعادة تشغيل `sf-backend` (`docker compose restart backend`) | **نجح** | بقيت الصفوف محفوظة في PostgreSQL بعد إعادة التشغيل: `work_orders=5`, `cmms_work_orders=5`, `control_command_logs=1`, `audit_logs=84`, `branches=1`. |
| اختبار المتصفح التفاعلي (Click-through E2E) | **لم يُنفّذ آليًا** | تم ترك قاعدة المستخدمين نظيفة بعد حذف مستخدمي الاختبار حتى ينشئ مالك المنصة أول حساب `system_admin` بنفسه عبر `http://127.0.0.1:3000`. |

---

## 6. الوظائف التي لا تزال مؤقتة أو غير مكتملة

- **حسابات OEE والطاقة و3-Phase وMTBF/MTTR:** لم يتم تعديل منطق الحسابات في المرحلة 3A (مجدولة للمرحلة 3B)؛ ما تزال الإتاحة لحظية والطاقة/3-Phase مشتقة جزئيًا.
- **موصلات ERP:** أصبحت مسجلة ودائمة في PostgreSQL (`erp_connections` و`erp_sync_logs`)، لكن المزامنة ما زالت محاكاة دون اتصال شبكي فعلي بـ Odoo/ERPNext (نطاق المرحلة 3C).
- **مخزون قطع الغيار وسجل الأصول وملفات الماكينات وقواعد الإنذار:** ما تزال تُقرأ من كتالوجات ثابتة في `enterprise.py` ولم تُنقل بعد إلى CRUD كامل في PostgreSQL.
- **استبدال `@app.on_event` بـ `lifespan` وConnection Pooling (`psycopg_pool`):** يظهر تحذير FastAPI Deprecation؛ يُنصح بمعالجته في المرحلة 3B.

---

## 7. المخاطر المتبقية والتوصيات للمرحلة 3B

1. **تدوير كلمة مرور PostgreSQL على الـ VM:** في بيئة الإنتاج النهائية يجب تدوير كلمة مرور PostgreSQL داخل قاعدة البيانات و`.env` بدل كلمة المرور القديمة التي أُنشئ بها مجلد `postgres` سابقًا.
2. **تأمين Node-RED والمنافذ الداخلية:** إغلاق منفذ `1880` و`8000` على `127.0.0.1` وإضافة `settings.js` بمصادقة قوية لـ Node-RED، وإعادة توجيه HTTP `80` إلى HTTPS `443` مع تفعيل `COOKIE_SECURE=true` في الإنتاج.
3. **أولويات المرحلة 3B:**
   - بناء محرك OEE زمني حقيقي على نافذة الوردية (`shift_start..now`) وتكامل طاقة حقيقي بالـ `Δt`.
   - نقل `assets_registry` و`alarm_rules` و`machine_profiles` إلى PostgreSQL مع `psycopg_pool`.
   - الانتقال من `@app.on_event` إلى FastAPI `lifespan` وإضافة النسخ الاحتياطي الآلي لـ PostgreSQL.
