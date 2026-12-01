# دليل التركيب والتشغيل الميداني في المصنع (Field PLC Commissioning Guide)

هذا الدليل مخصص ليوم النزول الميداني للمصنع لتوصيل منصة **Smart Factor (MINJ Stack)** بماكينة حقيقية (`Siemens S7-1200/1500` أو `Modbus TCP/RTU`) بنظام **القراءة فقط (100% Read-Only)**.

---

## 1. قائمة التحقق قبل التوصيل في المصنع (Pre-Flight Checklist)

1. **الخدمات الست تعمل على الـ VM (`smart-factor-lab-01`):**
   * `sf-mosquitto` (منفذ `8883` بـ TLS + ACL).
   * `sf-nodered` (يحتوي على `node-red-contrib-s7` و `node-red-contrib-modbus` وقوالب القراءة فقط + LWT).
   * `sf-backend` (FastAPI `v0.8.0` مع Alembic + Store-and-Forward Spool + RBAC + PLC Watchdog).
   * `sf-postgres` و `sf-victoriametrics`.
   * `sf-frontend` (Nginx Reverse Proxy على `http://localhost:3000` و `https://localhost:3443`).

---

## 2. خطوات توصيل كابل الشبكة بالـ PLC (Network & Dual-NIC Setup)

تطبيقاً لعزل شبكة الماكينات (OT) عن شبكة المكاتب (IT):

1. وصّل كابل Ethernet من سويتش الماكينة/الـ PLC إلى منفذ الشبكة في جهاز الـ Host (أو USB-to-Ethernet Adapter).
2. في إعدادات **VirtualBox** للـ VM (`smart-factor-lab-01`):
   * اترك **Adapter 1 (NAT)** كما هو لوصول لوحة التحكم من Windows (`localhost:3000`).
   * فعّل **Adapter 2** واجعله **Bridged Adapter** مربوطاً بكارت الشبكة الموصل بالـ PLC.
3. داخل الـ VM، أعطِ كارت الشبكة الثاني (`enp0s8`) عنوان IP ثابت في نفس نطاق الـ PLC **بدون Default Gateway** (مثلاً لو الـ PLC عنوانه `192.168.0.10`):
   ```bash
   sudo ip addr add 192.168.0.250/24 dev enp0s8
   sudo ip link set enp0s8 up
   ping -c 3 192.168.0.10
   ```
4. لتمرير شبكة الـ PLC مباشرة إلى Node-RED، أضف السطر التالي أو افتح الاتصال عبر الـ VM Host إلى عنوان الـ PLC (`192.168.0.10:102` لـ S7 أو `192.168.0.20:502` لـ Modbus).

---

## 3. إعدادات الـ PLC (مع مهندس الأتمتة في المصنع)

### أ) في حالة Siemens S7-1200 / S7-1500 (TIA Portal)
1. أنشئ Data Block مخصص للمراقبة باسم **`DB100`**.
2. من خصائص `DB100` (Properties -> Attributes)، ألغِ تفعيل **"Optimized block access"** ليصبح بالعناوين القياسية (Standard Offset):
   | المتغير | العنوان في Node-RED | النوع | الوصف |
   | :--- | :--- | :--- | :--- |
   | `DBW0_Status` | `DB100,INT0` | `INT` | `1=RUNNING`, `2=IDLE`, `0=FAULT` |
   | `DBD2_TotalCount` | `DB100,DINT2` | `DINT` | إجمالي الإنتاج |
   | `DBD6_GoodCount` | `DB100,DINT6` | `DINT` | الإنتاج الجيد |
   | `DBD10_RejectCount` | `DB100,DINT10` | `DINT` | الإنتاج المرفوض |
   | `DBD14_CycleTimeMs` | `DB100,REAL14` | `REAL` | زمن الدورة بالمللي ثانية |
   | `DBD18_PowerKw` | `DB100,REAL18` | `REAL` | القدرة المسحوبة (kW) |
   | `DBD22_CurrentA` | `DB100,REAL22` | `REAL` | التيار (A) |
   | `DBD26_VoltageV` | `DB100,REAL26` | `REAL` | الجهد (V) |
   | `DBD30_PowerFactor` | `DB100,REAL30` | `REAL` | معامل القدرة (PF) |
   | `DBD34_TempC` | `DB100,REAL34` | `REAL` | درجة الحرارة (°C) |
3. من خصائص الـ CPU -> **Protection & Security -> Connection mechanisms**، فعّل:
   * `Permit access with PUT/GET communication from remote partner`.
   *(ملاحظة أمنية لمدير الصيانة: النظام يستخدم عقدة `s7 in` فقط ولا يحتوي على أي كود أو عقدة كتابة `s7 out`، كما أن الـ Backend يحظر برمجياً أي أمر كتابة ويرسل حدث تدقيق `BLOCKED_SAFETY_VIOLATION`)*.

### ب) في حالة Modbus TCP (PLC أو عداد طاقة رقمي)
* يستخدم النظام فقط **Function Code 03 (`Read Holding Registers`)** لقراءة 12 مسجل بداية من `40001` (Offset `0` إلى `11`) كل 1 ثانية.

---

## 4. التبديل من المحاكي (Simulator) إلى الـ PLC الحقيقي في Node-RED

1. افتح واجهة Node-RED من المتصفح: `http://localhost:1880`.
2. ستجد تبويبين جاهزين:
   * **التبويب الأول:** `1. MINJ Telemetry Simulator (Lab)` (يعمل افتراضياً للعروض التوضيحية).
   * **التبويب الثاني:** `2. Real PLC Templates (Siemens S7 & Modbus TCP - Read-Only)` (معطل افتراضياً حتى لا يعطي أخطاء اتصال قبل توصيل الكابل).
3. عند توصيل الـ PLC:
   * افتح التبويب الثاني، واضغط مرتين على عقدة **`Siemens S7-1200/1500 (DB100 RO)`** أو **`Modbus TCP PLC/Meter (RO)`**، واكتب الـ IP الحقيقي للـ PLC.
   * فعّل التبويب الثاني (Enable Flow)، وعطّل التبويب الأول إذا أردت الاكتفاء بالماكينة الحقيقية، ثم اضغط **Deploy**.
4. افتح لوحة التحكم العربية `http://localhost:3000`:
   * ستظهر الماكينة الحقيقية فوراً بحالة **"اتصال لحظي"** مع حساب OEE اللحظي (`Availability × Performance × Quality`).
   * في حال فصل كابل الـ PLC لأكثر من 15 ثانية أو انقطاع البوابة (LWT)، ستتحول حالة الماكينة تلقائياً على الشاشة إلى **"غير متصلة" (`DISCONNECTED`)**.
