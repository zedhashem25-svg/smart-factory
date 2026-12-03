import {
  DataSourceBadge,
  EmptyState,
  StatusBadge,
  TabBar,
} from '../components/UiPrimitives';
import { fmt, fmtTime } from '../utils/format';

const TABS = [
  { id: 'active', ar: 'الإنذارات النشطة', en: 'Active Alarms' },
  { id: 'rules', ar: 'قواعد وحدود الإنذار', en: 'Alarm Rules' },
  { id: 'events', ar: 'سجل الأحداث والتدقيق', en: 'Audit & Event Logs' },
];

export function AlarmsPage({ suite, lang, activeTab, onChangeTab, onAckAlert }) {
  const isAr = lang === 'ar';
  const alarmsCenter = suite?.alarms_center || {
    active_alarms: [],
    alarm_rules: [],
    event_logs: [],
  };
  const activeAlarms = alarmsCenter.active_alarms || [];
  const rules = alarmsCenter.alarm_rules || [];
  const events = alarmsCenter.event_logs || [];
  const tab = TABS.some((t) => t.id === activeTab) ? activeTab : 'active';

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <TabBar tabs={TABS} activeTab={tab} onChange={onChangeTab} lang={lang} />

      {tab === 'active' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'الإنذارات النشطة (المصدر الموحد)' : 'Active Alarms (Single Source of Truth)'}</h2>
              <p>
                {isAr
                  ? 'تأكيد استلام الإنذار يُسجل في الذاكرة للجلسة الحالية.'
                  : 'Alarm acknowledgments are currently tracked in-memory for the active session.'}
              </p>
            </div>
            <DataSourceBadge type="IN_MEMORY" lang={lang} />
          </div>

          {activeAlarms.length === 0 ? (
            <EmptyState message={isAr ? 'لا توجد إنذارات نشطة حاليًا.' : 'No active alarms.'} />
          ) : (
            <div className="sf-stack">
              {activeAlarms.map((a) => (
                <div
                  key={a.alert_id}
                  className={`sf-alarm-card ${a.severity === 'CRITICAL' ? 'critical' : ''}`}
                >
                  <div className="sf-row-between">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <StatusBadge
                        label={a.severity}
                        tone={a.severity === 'CRITICAL' ? 'fault' : 'idle'}
                      />
                      <strong>{a.title_ar}</strong>
                    </div>
                    <span className="txt-warn" dir="ltr">
                      {fmt(a.impact_egp_hr, 0)} {isAr ? 'ج.م/ساعة' : 'EGP/hr'}
                    </span>
                  </div>
                  <p className="txt-muted" style={{ margin: 0, fontSize: 12.5 }}>{a.detail_ar}</p>
                  <div className="sf-row-between">
                    <span className="txt-muted mono" style={{ fontSize: 11.5 }}>
                      {a.machine_id} · {a.category}
                    </span>
                    {a.acknowledged ? (
                      <StatusBadge label={isAr ? 'تم التأكيد' : 'Acknowledged'} tone="running" />
                    ) : (
                      <button
                        type="button"
                        className="sf-btn sf-btn-primary sf-btn-sm"
                        onClick={() => onAckAlert(a.alert_id)}
                      >
                        {isAr ? 'تأكيد الاستلام' : 'Acknowledge'}
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {tab === 'rules' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'قواعد الإنذار القياسية' : 'Standard Alarm Rules'}</h2>
              <p>
                {isAr
                  ? 'عرض للقراءة فقط — تعديل الحدود الديناميكي وحفظها في قاعدة البيانات مخطط للمرحلة التالية.'
                  : 'Read-only view — dynamic rule editing and PostgreSQL persistence are planned for the next phase.'}
              </p>
            </div>
            <StatusBadge label="PostgreSQL" tone="running" />
          </div>
          <div className="sf-table-wrap">
            <table className="sf-table">
              <thead>
                <tr>
                  <th>Rule ID</th>
                  <th>{isAr ? 'المتغير' : 'Metric'}</th>
                  <th>{isAr ? 'الشرط' : 'Condition'}</th>
                  <th>{isAr ? 'الخطورة' : 'Severity'}</th>
                  <th>{isAr ? 'الوصف' : 'Description'}</th>
                </tr>
              </thead>
              <tbody>
                {rules.map((r) => (
                  <tr key={r.rule_id}>
                    <td><code>{r.rule_id}</code></td>
                    <td><code>{r.metric_key}</code></td>
                    <td dir="ltr"><code>{r.operator} {r.threshold}</code></td>
                    <td>
                      <StatusBadge
                        label={r.severity}
                        tone={r.severity === 'CRITICAL' ? 'fault' : r.severity === 'HIGH' ? 'idle' : 'info'}
                      />
                    </td>
                    <td>{isAr ? r.title_ar : r.title_en}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === 'events' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'سجل التدقيق والأحداث الأمنية والتشغيلية' : 'Security & Operational Audit Log'}</h2>
            </div>
          </div>
          {events.length === 0 ? (
            <EmptyState message={isAr ? 'لا توجد أحداث مسجلة.' : 'No audit events recorded.'} />
          ) : (
            <div className="sf-table-wrap">
              <table className="sf-table">
                <thead>
                  <tr>
                    <th>{isAr ? 'الوقت' : 'Time'}</th>
                    <th>{isAr ? 'المستخدم' : 'Actor'}</th>
                    <th>{isAr ? 'الدور' : 'Role'}</th>
                    <th>{isAr ? 'العملية' : 'Action'}</th>
                    <th>{isAr ? 'المورد' : 'Resource'}</th>
                    <th>{isAr ? 'النتيجة' : 'Outcome'}</th>
                    <th>{isAr ? 'التفاصيل' : 'Detail'}</th>
                  </tr>
                </thead>
                <tbody>
                  {events.map((log, i) => (
                    <tr key={`${log.ts}-${i}`}>
                      <td className="mono">{fmtTime(log.ts)}</td>
                      <td><b>{log.actor}</b></td>
                      <td><code>{log.role}</code></td>
                      <td><code>{log.action}</code></td>
                      <td className="mono">{log.resource}</td>
                      <td>
                        <StatusBadge
                          label={log.outcome}
                          tone={log.outcome?.includes('DENIED') || log.outcome?.includes('BLOCKED') ? 'fault' : 'running'}
                        />
                      </td>
                      <td>{log.detail}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
