import { useState } from 'react';
import {
  DataSourceBadge,
  EmptyState,
  KpiCard,
  NoticeBanner,
  StatusBadge,
  TabBar,
} from '../components/UiPrimitives';
import { fmt } from '../utils/format';

const TABS = [
  { id: 'orders', ar: 'أوامر الصيانة (CMMS)', en: 'CMMS Work Orders' },
  { id: 'spares', ar: 'دليل قطع الغيار (عرض فقط)', en: 'Spare Parts Catalog (Read-Only)' },
  { id: 'assets', ar: 'سجل الأصول الصناعية', en: 'Asset Registry' },
];

export function MaintenanceAssetsPage({
  suite,
  lang,
  activeTab,
  onChangeTab,
  onCreateCmms,
  onUpdateCmmsStatus,
}) {
  const isAr = lang === 'ar';
  const machines = suite?.machines || [];
  const cmms = suite?.cmms || { work_orders: [], spare_parts: [], summary: {} };
  const assets = suite?.assets || [];
  const tab = TABS.some((t) => t.id === activeTab) ? activeTab : 'orders';

  const [form, setForm] = useState({
    machine_id: 'M-002',
    maintenance_type: 'PREVENTIVE',
    priority: 'HIGH',
    title_ar: '',
    assigned_tech: 'م. طارق حسن',
    estimated_cost_egp: 1500,
    spare_parts: 'SP-HYD-22',
  });
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!form.title_ar.trim()) return;
    setBusy(true);
    try {
      await onCreateCmms({
        ...form,
        estimated_cost_egp: Number(form.estimated_cost_egp) || 1200,
      });
      setForm({ ...form, title_ar: '' });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <TabBar tabs={TABS} activeTab={tab} onChange={onChangeTab} lang={lang} />

      <NoticeBanner
        tone="warn"
        title={isAr ? 'حالة تخزين CMMS والأصول' : 'CMMS & Assets Persistence Notice'}
        action={<DataSourceBadge type="IN_MEMORY" lang={lang} />}
      >
        {isAr
          ? 'أوامر الصيانة ومخزون قطع الغيار وسجل الأصول تعمل حاليًا بالبيانات المبدئية في الذاكرة (تُعاد عند إعادة تشغيل الخادم) لحين ربطها بجداول PostgreSQL.'
          : 'CMMS orders, spare parts, and asset records currently run on seeded in-memory state (reset on backend restart) until PostgreSQL CRUD repositories are completed.'}
      </NoticeBanner>

      <div className="sf-grid-4">
        <KpiCard label={isAr ? 'أوامر مفتوحة' : 'Open Orders'} value={fmt(cmms.summary?.open_orders, 0)} tone="idle" />
        <KpiCard label={isAr ? 'أوامر مكتملة' : 'Completed'} value={fmt(cmms.summary?.completed_orders, 0)} tone="running" />
        <KpiCard label={isAr ? 'التكلفة التقديرية' : 'Est. Cost'} value={`${fmt(cmms.summary?.total_maintenance_cost_egp, 0)} EGP`} tone="info" />
        <KpiCard label={isAr ? 'الأصول المسجلة' : 'Registered Assets'} value={fmt(assets.length, 0)} tone="running" />
      </div>

      {/* TAB 1: CMMS WORK ORDERS */}
      {tab === 'orders' && (
        <div className="sf-grid-2">
          <section className="sf-card">
            <div className="sf-card-head">
              <div>
                <h2>{isAr ? 'أوامر شغل الصيانة' : 'Maintenance Work Orders'}</h2>
              </div>
            </div>
            <div className="sf-table-wrap">
              <table className="sf-table">
                <thead>
                  <tr>
                    <th>WO #</th>
                    <th>{isAr ? 'الماكينة' : 'Machine'}</th>
                    <th>{isAr ? 'النوع' : 'Type'}</th>
                    <th>{isAr ? 'الوصف' : 'Description'}</th>
                    <th>{isAr ? 'التكلفة' : 'Cost'}</th>
                    <th>{isAr ? 'الحالة' : 'Status'}</th>
                  </tr>
                </thead>
                <tbody>
                  {(cmms.work_orders || []).map((w) => (
                    <tr key={w.id}>
                      <td><code>{w.wo_number}</code></td>
                      <td><span className="sf-code-pill">{w.machine_id}</span></td>
                      <td>{w.maintenance_type}</td>
                      <td>{isAr ? w.title_ar : w.title_en}</td>
                      <td dir="ltr">{fmt(w.estimated_cost_egp, 0)}</td>
                      <td>
                        {w.status === 'COMPLETED' ? (
                          <StatusBadge label="COMPLETED" tone="running" />
                        ) : (
                          <button
                            type="button"
                            className="sf-btn sf-btn-primary sf-btn-sm"
                            onClick={() => onUpdateCmmsStatus(w.id, 'COMPLETED')}
                          >
                            {isAr ? 'إغلاق' : 'Complete'}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="sf-card">
            <div className="sf-card-head">
              <div>
                <h2>{isAr ? 'إنشاء أمر صيانة جديد' : 'Create Maintenance Order'}</h2>
              </div>
            </div>
            <form className="sf-form" onSubmit={handleSubmit}>
              <div className="sf-grid-2">
                <label className="sf-field">
                  <span>{isAr ? 'الماكينة' : 'Machine'}</span>
                  <select
                    value={form.machine_id}
                    onChange={(e) => setForm({ ...form, machine_id: e.target.value })}
                  >
                    {machines.map((m) => (
                      <option key={m.machine_id} value={m.machine_id}>{m.machine_id}</option>
                    ))}
                  </select>
                </label>
                <label className="sf-field">
                  <span>{isAr ? 'نوع الصيانة' : 'Type'}</span>
                  <select
                    value={form.maintenance_type}
                    onChange={(e) => setForm({ ...form, maintenance_type: e.target.value })}
                  >
                    <option value="PREVENTIVE">Preventive</option>
                    <option value="CORRECTIVE">Corrective</option>
                    <option value="PREDICTIVE">Predictive</option>
                    <option value="EMERGENCY">Emergency</option>
                  </select>
                </label>
              </div>
              <label className="sf-field">
                <span>{isAr ? 'وصف المهمة' : 'Task Title'}</span>
                <input
                  type="text"
                  required
                  value={form.title_ar}
                  onChange={(e) => setForm({ ...form, title_ar: e.target.value })}
                  placeholder={isAr ? 'مثال: فحص مبادل التبريد وتغيير فلتر الزيت' : 'e.g. Inspect oil cooler & replace filter'}
                />
              </label>
              <div className="sf-grid-2">
                <label className="sf-field">
                  <span>{isAr ? 'الفني المكلف' : 'Technician'}</span>
                  <input
                    type="text"
                    value={form.assigned_tech}
                    onChange={(e) => setForm({ ...form, assigned_tech: e.target.value })}
                  />
                </label>
                <label className="sf-field">
                  <span>{isAr ? 'التكلفة التقديرية (ج.م)' : 'Estimated Cost (EGP)'}</span>
                  <input
                    type="number"
                    min="0"
                    value={form.estimated_cost_egp}
                    onChange={(e) => setForm({ ...form, estimated_cost_egp: e.target.value })}
                  />
                </label>
              </div>
              <button type="submit" className="sf-btn sf-btn-primary" disabled={busy}>
                {busy ? '...' : isAr ? '+ إصدار أمر الصيانة' : '+ Issue CMMS Order'}
              </button>
            </form>
          </section>
        </div>
      )}

      {/* TAB 2: SPARE PARTS CATALOG (READ-ONLY REFERENCE — NO INVENTORY TRANSACTIONS YET) */}
      {tab === 'spares' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'دليل قطع الغيار الحرجة (للعرض المرجعي فقط)' : 'Critical Spare Parts Catalog (Read-Only Reference)'}</h2>
              <p>
                {isAr
                  ? 'هذه القائمة مرجعية ثابتة من الخادم الحالي؛ لا يدعم النظام بعد حركات الصرف أو الإضافة أو إدارة المخازن الفعلية.'
                  : 'Static reference list from backend; actual stock movements (issue/receive/reorder) and warehouse management are not implemented yet.'}
              </p>
            </div>
            <DataSourceBadge type="NOT_CONFIGURED" lang={lang} customLabel={isAr ? 'عرض فقط — بدون نظام مخازن' : 'Read-Only — No Inventory Engine'} />
          </div>
          {(cmms.spare_parts || []).length === 0 ? (
            <EmptyState message={isAr ? 'لا توجد قطع غيار مسجلة.' : 'No spare parts found.'} />
          ) : (
            <div className="sf-table-wrap">
              <table className="sf-table">
                <thead>
                  <tr>
                    <th>{isAr ? 'الكود' : 'Part Code'}</th>
                    <th>{isAr ? 'الاسم' : 'Name'}</th>
                    <th>{isAr ? 'الفئة' : 'Category'}</th>
                    <th>{isAr ? 'كمية مرجعية (ثابتة)' : 'Ref. Qty (Static)'}</th>
                    <th>{isAr ? 'الحد الأدنى' : 'Min Qty'}</th>
                    <th>{isAr ? 'التكلفة المرجعية (ج.م)' : 'Ref. Cost (EGP)'}</th>
                    <th>{isAr ? 'الماكينات المتوافقة' : 'Compatible'}</th>
                  </tr>
                </thead>
                <tbody>
                  {(cmms.spare_parts || []).map((sp) => {
                    const low = sp.stock_qty <= sp.min_qty;
                    return (
                      <tr key={sp.part_code}>
                        <td><code>{sp.part_code}</code></td>
                        <td>{sp.name_ar}</td>
                        <td>{sp.category}</td>
                        <td className={low ? 'txt-err' : 'txt-ok'} dir="ltr"><b>{sp.stock_qty}</b></td>
                        <td dir="ltr">{sp.min_qty}</td>
                        <td dir="ltr">{fmt(sp.unit_cost_egp, 0)}</td>
                        <td className="mono">{(sp.compatible_machines || []).join(', ')}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {/* TAB 3: ASSET REGISTRY */}
      {tab === 'assets' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'سجل الأصول الصناعية ودورة الحياة' : 'Industrial Asset Registry & Lifecycle'}</h2>
            </div>
            <DataSourceBadge type="IN_MEMORY" lang={lang} />
          </div>
          <div className="sf-table-wrap">
            <table className="sf-table">
              <thead>
                <tr>
                  <th>{isAr ? 'كود الأصل' : 'Asset Code'}</th>
                  <th>{isAr ? 'الماكينة' : 'Machine'}</th>
                  <th>{isAr ? 'الاسم' : 'Asset Name'}</th>
                  <th>{isAr ? 'الفئة' : 'Category'}</th>
                  <th>{isAr ? 'القيمة الدفترية' : 'Value (EGP)'}</th>
                  <th>{isAr ? 'نهاية الضمان' : 'Warranty'}</th>
                  <th>{isAr ? 'الحالة' : 'Lifecycle'}</th>
                </tr>
              </thead>
              <tbody>
                {assets.map((a) => (
                  <tr key={a.asset_code}>
                    <td><code>{a.asset_code}</code></td>
                    <td><span className="sf-code-pill">{a.machine_id}</span></td>
                    <td>{isAr ? a.asset_name_ar : a.asset_name_en}</td>
                    <td>{a.category}</td>
                    <td dir="ltr">{fmt(a.acquisition_value_egp, 0)}</td>
                    <td className="mono">{a.warranty_until}</td>
                    <td>
                      <StatusBadge
                        label={a.lifecycle_stage}
                        tone={a.lifecycle_stage === 'OPERATIONAL' ? 'running' : 'idle'}
                      />
                    </td>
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
