# تقرير التحصين النهائي للمرحلة 3A (Phase 3A Final Hardening Review)

**تاريخ الإغلاق النهائي:** 2026-12-03  
**المرجع الأساسي الذي تمت مراجعته:** Commit `78da9f909bdbfc84976d82899cc813830b234c96`  
**النطاق:** إغلاق نقطتي التحصين النهائيتين على مستوى طبقة المستودعات (Repositories) وقواعد البيانات (PostgreSQL) قبل اعتماد المرحلة 3A نهائيًا، دون إضافة ميزات جديدة أو المساس بسياسة PLC Read-Only.

---

## 1. عزل الفروع الكامل على مستوى المستودعات والمخطط (Repository-Level Branch Isolation)

### ما تم التحقق منه واكتشافه
- كانت جداول `work_orders` و`erp_connections` و`system_settings` تستخدم مفاتيح أساسية مفردة (`machine_id`، `conn_id`، `key`) دون `branch_id`، كما كانت عبارات `ON CONFLICT (...) DO UPDATE` تعيد تعيين `branch_id = EXCLUDED.branch_id`، ما يعني:
  1. عدم إمكانية وجود نفس `machine_id` (مثل `M-001`) أو `conn_id` في فرعين مختلفين دون تعارض.
  2. إمكانية نقل ملكية سجل (`branch_id`) عند استدعاء Upsert على مستوى المستودع دون فحص مسبق في طبقة API.
- كانت دوال القراءة المفردة (`get_work_order`, `get_cmms_order`, `get_erp_connector`, `get_user_by_id`) لا تفرض `branch_id` داخل شرط `WHERE` نفسه.

### الإصلاحات المطبّقة
1. **ترحيل غير مدمّر `backend/alembic/versions/0007_composite_branch_keys.py`:**
   - تحويل المفاتيح الأساسية بصورة آمنة مع الحفاظ الكامل على البيانات القائمة إلى مفاتيح مركبة:
     - `work_orders`: `PRIMARY KEY (branch_id, machine_id)`
     - `erp_connections`: `PRIMARY KEY (branch_id, conn_id)`
     - `system_settings`: `PRIMARY KEY (branch_id, key)`
2. **فرض العزل داخل `backend/app/repositories.py` و`backend/app/auth.py`:**
   - تحديث `get_work_order`, `get_cmms_order`, `get_erp_connector`, `get_setting`, و`get_user_by_id` لتضمين `AND branch_id = %s` داخل الاستعلام نفسه عند تمرير `branch_id`.
   - تعديل جميع عبارات `ON CONFLICT (branch_id, ...)` في `upsert_work_order`, `upsert_erp_connector`, و`set_setting` بحيث **لا يُحدَّث عمود `branch_id` أبدًا**.
   - منع `AuthStore.update_user()` من تعديل `branch_id` أو `scope` عندما يكون `required_branch_id` مضبوطًا.

---

## 2. ذرية محدد محاولات الدخول حسب عنوان IP (Atomic IP Rate Limiting)

### ما تم التحقق منه واكتشافه
- في التنفيذ السابق، كان مسار `/api/v1/auth/login` ينفّذ `is_limited(ip)` في معاملة ثم `record_failure(ip)` في معاملة منفصلة لاحقًا، ما يتيح لعدة طلبات متزامنة من نفس IP عبور حد المحاولات في اللحظة نفسها.

### الإصلاح المطبّق
- إضافة دالة ذرية `DatabaseIpRateLimiter.consume_if_allowed(ip)` في `backend/app/auth.py` تعمل داخل معاملة PostgreSQL واحدة محمية بقفل استشاري خاص بكل IP على حدة:
  - اشتقاق مفتاح قفل 64-bit حتمي لكل IP (`blake2b("sf-login-rl:<ip>")`) واستدعاء `SELECT pg_advisory_xact_lock(%s)`.
  - حذف المحاولات المنتهية ثم عدّ المحاولات النشطة ثم إدراج المحاولة الجديدة ذريًا إذا كانت أقل من الحد، أو إرجاع `False` فورًا.
  - **استقلالية الأداء:** كل عنوان IP له مفتاح قفل مستقل، فلا تعطل طلبات IP محظور أي طلبات من عناوين IP أخرى.
  - عند نجاح الدخول في `POST /api/v1/auth/login` يتم مسح سجلات هذا الـ IP عبر `clear(ip)`.

---

## 3. نتائج الاختبارات الفعلية على PostgreSQL 16 (داخل الـ VM `smart-factor-lab-01`)

تم تطبيق الترحيل `0007_composite_branch_keys` وإعادة بناء `sf-backend` وتشغيل كامل مجموعة الاختبارات (`docker exec sf-backend pytest -v`):

- **النتيجة الإجمالية:** **`16 passed in 50.76s`** (صفر فشل، صفر تخطي):
  - **اختبارات التحصين النهائي الجديدة (`tests/test_phase3a_final_hardening.py`):**
    1. `test_composite_branch_keys_identical_machine_id_and_no_hijack` — **PASSED** (تعايش نفس `machine_id` و`conn_id` و`setting` في فرعي `f1` و`f2` دون تعارض أو تغيير `branch_id`، ومنع القراءة والتعديل المتبادل على مستوى Repository لـ CMMS والمستخدمين).
    2. `test_atomic_ip_rate_limiter_concurrent_burst_and_ip_independence` — **PASSED** (12 خيطًا متزامنًا على نفس IP عبر `Barrier`: قبول 5 فقط ورفض 7، مع استقلالية IP آخر والتعافي بعد انتهاء النافذة).
    3. `test_atomic_ip_rate_limiter_across_two_separate_os_processes` — **PASSED** (**عمليتا Python/OS منفصلتان فعليًا** عبر `subprocess.Popen` تنفذان 20 محاولة متزامنة على نفس IP بحد أقصى 6: مجموع المقبول عبر العمليتين معًا = **6 بالضبط** والمرفوض = **14**).
  - **اختبارات الإغلاق السابقة (`tests/test_phase3a_closure.py`):** 5/5 **PASSED** (Lockout commit/expiry، Multi-worker limiter، Branch isolation، 503 DB outage، Concurrent bootstrap).
  - **اختبارات النواة والأمان (`tests/test_oee_and_protocols.py`):** 8/8 **PASSED** (عدم وجود أي تراجع في المصادقة أو RBAC أو OEE أو **PLC Read-Only**).
- **اختبار صمود الحالة بعد إعادة التشغيل الفعلية:**
  - `BEFORE_RESTART_ATOMIC_BLOCKED: True` → `docker compose restart backend` → `AFTER_RESTART_ATOMIC_BLOCKED: True`.

---

## الخلاصة
تم إغلاق جميع ملاحظات المرحلة 3A بنجاح مع إثبات فعلي على PostgreSQL 16 وتعدد العمليات وإعادة التشغيل، وبذلك تُعتمد **المرحلة 3A** كأساس أمني وتشغيلي جاهز للانتقال إلى **المرحلة 3B**.
