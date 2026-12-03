import {
  DataSourceBadge,
  NoticeBanner,
  StatusBadge,
  TabBar,
} from '../components/UiPrimitives';
import { fmt } from '../utils/format';

const TABS = [
  { id: 'branches', ar: 'الفروع المحلية والمواقع', en: 'On-Prem Branches' },
  { id: 'health', ar: 'صحة العقدة و Store-and-Forward', en: 'Node Health & Spool' },
  { id: 'security', ar: 'الأدوار والصلاحيات (RBAC)', en: 'RBAC & Security Status' },
];

export function AdminSettingsPage({ suite, lang, activeTab, onChangeTab }) {
  const isAr = lang === 'ar';
  const health = suite?.health || {};
  const oee = suite?.oee || {};
  const factories = suite?.factories || [];
  const tab = TABS.some((t) => t.id === activeTab) ? activeTab : 'branches';

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <TabBar tabs={TABS} activeTab={tab} onChange={onChangeTab} lang={lang} />

      {tab === 'branches' && (
        <div className="sf-stack" style={{ gap: 16 }}>
          <NoticeBanner
            tone="info"
            title={isAr ? 'إدارة الفروع والتبديل الفعلي غير منفذين بعد — تعمل هذه الواجهة على عقدة الفرع المحلي الحالية فقط' : 'Multi-Branch Switching Not Implemented Yet — Connected to Local Branch Node Only'}
            action={<DataSourceBadge type="NOT_CONFIGURED" lang={lang} customLabel={isAr ? 'التبديل متعدد الفروع قيد التخطيط' : 'Multi-Branch Planned'} />}
          >
            {isAr
              ? 'وفق المعمارية المعتمدة (On-Premises)، يمتلك كل فرع خادمًا محليًا مستقلاً (Branch Server) بقاعدة بياناته وNode-RED وMosquitto. تعرض هذه الواجهة حاليًا بيانات العقدة المحلية النشطة (f1) فقط، بينما سيتم تفعيل الربط والمزامنة المركزية بين الفروع في المراحل القادمة.'
              : 'Per the approved on-premises architecture, each branch operates on its own autonomous Branch Server. This UI currently serves the active local node (f1) only; central cross-branch aggregation and switching will be implemented in a future phase.'}
          </NoticeBanner>

          <div className="sf-grid-2">
            {factories.map((f) => (
              <div key={`${f.factory_id}-${f.site_id}`} className="sf-card">
                <div className="sf-row-between">
                  <strong>{isAr ? f.factory_name_ar : f.factory_name_en}</strong>
                  <StatusBadge
                    label={f.active ? (isAr ? 'العقدة المحلية النشطة' : 'LOCAL NODE ACTIVE') : (isAr ? 'غير مهيأ (مستقبلي)' : 'NOT CONFIGURED')}
                    tone={f.active ? 'running' : 'offline'}
                  />
                </div>
                <p className="txt-muted" style={{ margin: 0, fontSize: 13 }}>
                  {isAr ? f.site_name_ar : f.site_name_en}
                </p>
                <span className="txt-muted" style={{ fontSize: 12 }}>
                  {f.location_city} · {f.timezone} · Branch ID: <code>{f.factory_id}</code>
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === 'health' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'حالة عقدة الفرع وطابور عدم فقد البيانات' : 'Branch Node Health & Store-and-Forward Spool'}</h2>
            </div>
            <DataSourceBadge type="NOT_CONFIGURED" lang={lang} customLabel={isAr ? 'النسخ الاحتياطي الآلي غير منفذ بعد' : 'Auto-Backup Not Implemented'} />
          </div>
          <div className="sf-kv-list">
            <div className="sf-kv-row"><span>Backend API Version</span><b>{health.version || '—'}</b></div>
            <div className="sf-kv-row">
              <span>PostgreSQL 16</span>
              <StatusBadge label={`${health.database || 'unknown'} (${fmt(oee.samples, 0)} rows)`} tone={health.database === 'up' ? 'running' : 'fault'} />
            </div>
            <div className="sf-kv-row">
              <span>Mosquitto MQTTS 8883</span>
              <StatusBadge label={health.mqtt || 'unknown'} tone={health.mqtt === 'connected' ? 'running' : 'idle'} />
            </div>
            <div className="sf-kv-row"><span>SQLite Spool Pending</span><b>{fmt(health.spool_pending || 0, 0)} messages</b></div>
            <div className="sf-kv-row"><span>PLC Watchdog Timeout</span><b>{health.plc_watchdog_timeout_sec || 15}s</b></div>
          </div>
        </section>
      )}

      {tab === 'security' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'حالة المصادقة ومصفوفة الأدوار (RBAC)' : 'Authentication & RBAC Roles'}</h2>
            </div>
            <DataSourceBadge type="IN_MEMORY" lang={lang} customLabel={isAr ? 'وضع مختبر (Lab Keys)' : 'Lab API-Key Mode'} />
          </div>

          <NoticeBanner tone="warn">
            {isAr
              ? 'إدارة المستخدمين وتسجيل الدخول الفعلي (Login / JWT) غير منفذة بعد في Backend؛ التطبيق يعمل حاليًا بمفاتيح اختبارية موحدة داخل services/api.js كإجراء مؤقت قبل مرحلة التحصين الأمني.'
              : 'User management CRUD and JWT login are not yet implemented in the backend; requests currently use centralized lab keys in services/api.js pending Phase 3 security hardening.'}
          </NoticeBanner>

          <div className="sf-kv-list">
            <div className="sf-kv-row">
              <span>{isAr ? 'الأدوار المعرّفة في Backend' : 'Configured RBAC Roles'}</span>
              <code>{(health.rbac_roles || []).join(', ') || '—'}</code>
            </div>
            <div className="sf-kv-row">
              <span>{isAr ? 'وضع الأمان الصناعي' : 'OT Safety Mode'}</span>
              <StatusBadge label={health.safety_mode || 'strict-read-only'} tone="running" />
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
