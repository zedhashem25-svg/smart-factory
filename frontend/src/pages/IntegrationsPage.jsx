import { useState } from 'react';
import {
  DataSourceBadge,
  NoticeBanner,
  StatusBadge,
  TabBar,
} from '../components/UiPrimitives';

const TABS = [
  { id: 'connectors', ar: 'موصلات أنظمة ERP', en: 'ERP Connectors' },
  { id: 'logs', ar: 'سجل المزامنة', en: 'Sync Logs' },
];

export function IntegrationsPage({
  suite,
  lang,
  activeTab,
  onChangeTab,
  onRegisterErp,
  onTriggerSync,
}) {
  const isAr = lang === 'ar';
  const integrations = suite?.integrations || { erp_connectors: [], sync_logs: [] };
  // Enforce ERP-neutral UI: exclude legacy vendor-specific Dynamics AX entries
  const isLegacyDynamics = (item) =>
    item?.conn_id === 'erp-dynamics' ||
    String(item?.erp_type || '').toLowerCase().includes('dynamics');
  const connectors = (integrations.erp_connectors || []).filter((c) => !isLegacyDynamics(c));
  const syncLogs = (integrations.sync_logs || []).filter((l) => !isLegacyDynamics(l));
  const tab = TABS.some((t) => t.id === activeTab) ? activeTab : 'connectors';

  const [form, setForm] = useState({
    erp_type: 'Odoo',
    display_name: 'Odoo ERP (Manufacturing MRP)',
    protocol_type: 'JSON-RPC / REST API',
    endpoint_url: 'https://odoo.branch.local/jsonrpc',
    auth_mode: 'API Key / OAuth2',
    sync_schedule: 'Every 15 Minutes',
  });
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await onRegisterErp(form);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <TabBar tabs={TABS} activeTab={tab} onChange={onChangeTab} lang={lang} />

      <NoticeBanner
        tone="demo"
        title={isAr ? 'تكامل ERP محايد — الحالة الحالية: محاكاة جاهزة للتنفيذ' : 'ERP-Neutral Layer — Current Status: Simulated Stub'}
        action={<DataSourceBadge type="STUB" lang={lang} />}
      >
        {isAr
          ? 'المنصة مصممة بتوجه محايد لدعم Odoo و ERPNext و REST Webhooks وأي نظام ERP آخر دون الارتباط بنظام واحد. حاليًا زر «مزامنة» يسجل محاكاة في الذاكرة فقط دون اتصال شبكي فعلي حتى تنفيذ محولات Odoo/ERPNext في المرحلة التالية.'
          : 'Designed with an ERP-neutral model supporting Odoo, ERPNext, REST Webhooks, and other ERPs. Currently, Manual Sync records an in-memory simulation without outbound network calls until real adapters are implemented.'}
      </NoticeBanner>

      {tab === 'connectors' && (
        <>
          <div className="sf-grid-auto">
            {connectors.map((conn) => (
              <div key={conn.conn_id} className="sf-card">
                <div className="sf-row-between">
                  <strong style={{ fontSize: 13.5 }}>{conn.display_name}</strong>
                  <StatusBadge
                    label={
                      conn.conn_id?.startsWith('int-')
                        ? conn.status
                        : isAr
                          ? 'محاكاة / غير متصل'
                          : 'SIMULATED / STUB'
                    }
                    tone={conn.conn_id?.startsWith('int-') ? 'running' : 'demo'}
                  />
                </div>
                <span className="txt-muted" style={{ fontSize: 12 }}>
                  <b>{conn.erp_type}</b> · {conn.protocol_type}
                </span>
                <code style={{ fontSize: 11.5, wordBreak: 'break-all' }}>{conn.endpoint_url}</code>
                <span className="txt-muted" style={{ fontSize: 11.5 }}>{conn.last_sync_result}</span>
                <div className="sf-row-between">
                  <span className="txt-muted" style={{ fontSize: 11.5 }}>{conn.sync_schedule}</span>
                  <button
                    type="button"
                    className="sf-btn sf-btn-ghost sf-btn-sm"
                    onClick={() => onTriggerSync(conn.conn_id)}
                  >
                    {isAr ? 'اختبار مزامنة (محاكاة)' : 'Test Sync (Stub)'}
                  </button>
                </div>
              </div>
            ))}
          </div>

          <section className="sf-card">
            <div className="sf-card-head">
              <div>
                <h2>{isAr ? 'إضافة / تهيئة موصل ERP' : 'Register / Configure ERP Connector'}</h2>
              </div>
              <DataSourceBadge type="IN_MEMORY" lang={lang} />
            </div>
            <form className="sf-form" onSubmit={handleSubmit}>
              <div className="sf-grid-2">
                <label className="sf-field">
                  <span>{isAr ? 'نظام الـ ERP' : 'ERP System'}</span>
                  <select
                    value={form.erp_type}
                    onChange={(e) =>
                      setForm({
                        ...form,
                        erp_type: e.target.value,
                        display_name: `${e.target.value} Production Connector`,
                      })
                    }
                  >
                    <option value="Odoo">Odoo ERP (Recommended)</option>
                    <option value="ERPNext">Frappe ERPNext (Recommended)</option>
                    <option value="Custom REST Webhook">Generic REST API / Webhook</option>
                    <option value="SAP">SAP S/4HANA / B1</option>
                    <option value="Oracle">Oracle Fusion / EBS</option>
                    <option value="Infor">Infor CloudSuite</option>
                    <option value="Sage">Sage X3</option>
                  </select>
                </label>
                <label className="sf-field">
                  <span>{isAr ? 'اسم الاتصال' : 'Display Name'}</span>
                  <input
                    type="text"
                    required
                    value={form.display_name}
                    onChange={(e) => setForm({ ...form, display_name: e.target.value })}
                  />
                </label>
                <label className="sf-field">
                  <span>Endpoint URL</span>
                  <input
                    type="text"
                    required
                    value={form.endpoint_url}
                    onChange={(e) => setForm({ ...form, endpoint_url: e.target.value })}
                  />
                </label>
                <label className="sf-field">
                  <span>{isAr ? 'الجدول الزمني' : 'Sync Schedule'}</span>
                  <input
                    type="text"
                    value={form.sync_schedule}
                    onChange={(e) => setForm({ ...form, sync_schedule: e.target.value })}
                  />
                </label>
              </div>
              <button type="submit" className="sf-btn sf-btn-primary" disabled={busy}>
                {busy ? '...' : isAr ? '+ حفظ الموصل' : '+ Save Connector'}
              </button>
            </form>
          </section>
        </>
      )}

      {tab === 'logs' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'سجل عمليات المزامنة' : 'Integration Sync Logs'}</h2>
            </div>
          </div>
          <div className="sf-table-wrap">
            <table className="sf-table">
              <thead>
                <tr>
                  <th>ERP</th>
                  <th>{isAr ? 'الاتجاه' : 'Direction'}</th>
                  <th>{isAr ? 'السجلات' : 'Records'}</th>
                  <th>{isAr ? 'الحالة' : 'Status'}</th>
                  <th>{isAr ? 'التفاصيل' : 'Details'}</th>
                </tr>
              </thead>
              <tbody>
                {syncLogs.map((l) => (
                  <tr key={l.id}>
                    <td><b>{l.erp_type}</b></td>
                    <td><code>{l.direction}</code></td>
                    <td dir="ltr">{l.records_count}</td>
                    <td><StatusBadge label={l.status} tone={l.status === 'SUCCESS' ? 'running' : 'idle'} /></td>
                    <td>{l.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
