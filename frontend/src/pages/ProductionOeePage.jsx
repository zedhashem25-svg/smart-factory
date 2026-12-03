import { useState } from 'react';
import {
  DataSourceBadge,
  EmptyState,
  KpiCard,
  NoticeBanner,
  ProvenanceBadge,
  StatusBadge,
  TabBar,
} from '../components/UiPrimitives';
import { fmt } from '../utils/format';

const TABS = [
  { id: 'orders', ar: 'أوامر الشغل وخطوط الإنتاج', en: 'Lines & Work Orders' },
  { id: 'oee', ar: 'تفكيك OEE والتوقفات (Pareto)', en: 'OEE & Downtime Pareto' },
];

export function ProductionOeePage({
  suite,
  lang,
  activeTab,
  onChangeTab,
  onOpenWorkOrderModal,
  onOpenDowntimeModal,
}) {
  const isAr = lang === 'ar';
  const machines = suite?.machines || [];
  const lines = suite?.production_lines || [];
  const oee = suite?.oee || {};
  const fin = suite?.financial_kpis || {};
  const pareto = suite?.alarms_center?.downtime_pareto || [];
  const downtimeEvents = suite?.alarms_center?.downtime_events || [];
  const shifts = suite?.shifts || [];
  const tab = TABS.some((t) => t.id === activeTab) ? activeTab : 'orders';

  const [selectedShift, setSelectedShift] = useState('');
  const [shiftDate, setShiftDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [shiftReport, setShiftReport] = useState(null);
  const [shiftLoading, setShiftLoading] = useState(false);

  const loadShiftReport = async (code, dt) => {
    setSelectedShift(code);
    if (!code) {
      setShiftReport(null);
      return;
    }
    setShiftLoading(true);
    try {
      const res = await fetch(`/api/v1/oee/report?shift_code=${encodeURIComponent(code)}&shift_date=${encodeURIComponent(dt)}`, {
        credentials: 'include',
        headers: { 'X-Requested-With': 'SmartFactory' },
      });
      if (res.ok) {
        setShiftReport(await res.json());
      }
    } finally {
      setShiftLoading(false);
    }
  };

  const activeOee = shiftReport?.plant
    ? {
        availability_pct: shiftReport.plant.availability_pct,
        performance_pct: shiftReport.plant.performance_pct,
        quality_pct: shiftReport.plant.quality_pct,
        oee_estimate: shiftReport.plant.oee_pct,
        oee_reliability: shiftReport.plant.data_reliability,
        data_provenance: shiftReport.plant.data_provenance,
        oee_breakdown: shiftReport.plant.audit_breakdown,
      }
    : oee;

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <TabBar tabs={TABS} activeTab={tab} onChange={onChangeTab} lang={lang} />

      <NoticeBanner
        tone="info"
        title={isAr ? 'محرك OEE الزمني الفعلي (PostgreSQL Time-Series — Phase 3B)' : 'Real Time-Series OEE Engine (PostgreSQL — Phase 3B)'}
        action={
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <ProvenanceBadge status={activeOee.data_provenance || activeOee.oee_reliability || 'INSUFFICIENT_DATA'} lang={lang} />
            <StatusBadge
              label={activeOee.oee_reliability || 'INSUFFICIENT_DATA'}
              tone={activeOee.oee_reliability === 'VERIFIED_TIMESERIES' ? 'running' : activeOee.oee_reliability === 'PARTIAL_DATA' ? 'idle' : 'offline'}
            />
          </div>
        }
      >
        {isAr
          ? 'تُحسب الإتاحة والأداء والجودة من التكامل الزمني الفعلي لقراءات PostgreSQL داخل نافذة الوردية (مع فصل التوقف المخطط عن غير المخطط واستبعاد فجوات البيانات المفقودة).'
          : 'Availability, Performance, and Quality are integrated from real PostgreSQL time-series intervals (separating Planned vs Unplanned downtime and excluding missing-data gaps).'}
      </NoticeBanner>

      {tab === 'orders' && (
        <>
          <div className="sf-grid-2">
            {lines.map((ln) => (
              <div key={ln.line_id} className="sf-card">
                <div className="sf-row-between">
                  <strong>{isAr ? ln.line_name_ar : ln.line_name_en}</strong>
                  <StatusBadge
                    label={ln.status === 'ACTIVE_LIVE' ? (isAr ? 'نشط' : 'ACTIVE') : (isAr ? 'غير مهيأ' : 'NOT CONFIGURED')}
                    tone={ln.status === 'ACTIVE_LIVE' ? 'running' : 'offline'}
                  />
                </div>
                <span className="txt-muted" style={{ fontSize: 12.5 }}>
                  {isAr ? 'المشرف:' : 'Supervisor:'} {ln.supervisor} ·{' '}
                  {ln.machines.length > 0 ? ln.machines.join(', ') : '—'}
                </span>
                {ln.status === 'ACTIVE_LIVE' ? (
                  <div className="sf-grid-3">
                    <div className="sf-subcard">
                      <span className="txt-muted" style={{ fontSize: 11.5 }}>OEE</span>
                      <strong>{oee.oee_estimate != null && oee.oee_reliability !== 'INSUFFICIENT_DATA' ? `${fmt(oee.oee_estimate, 1)}%` : '—'}</strong>
                    </div>
                    <div className="sf-subcard">
                      <span className="txt-muted" style={{ fontSize: 11.5 }}>{isAr ? 'الإنتاج الجيد' : 'Good Qty'}</span>
                      <strong>{fmt(fin.total_good_qty, 0)}</strong>
                    </div>
                    <div className="sf-subcard">
                      <span className="txt-muted" style={{ fontSize: 11.5 }}>{isAr ? 'التوقفات' : 'Downtime'}</span>
                      <strong className="txt-err">{fmt(fin.downtime_minutes, 0)} min</strong>
                    </div>
                  </div>
                ) : (
                  <EmptyState
                    message={
                      isAr
                        ? 'لم يتم توصيل بوابة PLC أو حساسات لهذا الخط بعد.'
                        : 'No PLC gateway or sensors configured for this line yet.'
                    }
                  />
                )}
              </div>
            ))}
          </div>

          <section className="sf-card">
            <div className="sf-card-head">
              <div>
                <h2>{isAr ? 'أوامر الشغل ومستهدفات الإنتاج' : 'Active Production Orders & Targets'}</h2>
              </div>
            </div>
            <div className="sf-table-wrap">
              <table className="sf-table">
                <thead>
                  <tr>
                    <th>{isAr ? 'الماكينة' : 'Machine'}</th>
                    <th>{isAr ? 'رقم الأمر' : 'Order Code'}</th>
                    <th>{isAr ? 'المنتج' : 'Product'}</th>
                    <th>{isAr ? 'المستهدف' : 'Target'}</th>
                    <th>{isAr ? 'الجيد' : 'Good'}</th>
                    <th>{isAr ? 'التالف' : 'Scrap'}</th>
                    <th>{isAr ? 'الإنجاز' : 'Progress'}</th>
                    <th>{isAr ? 'الدورة (فعلي/قياسي)' : 'Cycle (Act/Ideal)'}</th>
                    <th>{isAr ? 'إجراءات' : 'Actions'}</th>
                  </tr>
                </thead>
                <tbody>
                  {machines.map((m) => (
                    <tr key={m.machine_id}>
                      <td><span className="sf-code-pill">{m.machine_id}</span></td>
                      <td><code>{m.order_code}</code></td>
                      <td>{m.product_name}</td>
                      <td dir="ltr">{fmt(m.target_qty, 0)}</td>
                      <td className="txt-ok" dir="ltr"><b>{fmt(m.good_count, 0)}</b></td>
                      <td className="txt-err" dir="ltr">{fmt(m.reject_count, 0)}</td>
                      <td dir="ltr">{fmt(m.completion_pct, 1)}%</td>
                      <td dir="ltr">{fmt(m.cycle_time_ms, 0)} / {fmt(m.ideal_cycle_ms, 0)} ms</td>
                      <td>
                        <div style={{ display: 'flex', gap: 6 }}>
                          <button
                            type="button"
                            className="sf-btn sf-btn-ghost sf-btn-sm"
                            onClick={() => onOpenWorkOrderModal(m)}
                          >
                            {isAr ? 'تعديل' : 'Edit'}
                          </button>
                          <button
                            type="button"
                            className="sf-btn sf-btn-ghost sf-btn-sm"
                            onClick={() => onOpenDowntimeModal(m)}
                          >
                            {isAr ? 'توقف' : 'Stop'}
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}

      {tab === 'oee' && (
        <>
          {shifts.length > 0 && (
            <section className="sf-card">
              <div className="sf-row-between" style={{ flexWrap: 'wrap', gap: 10 }}>
                <strong>{isAr ? 'نطاق تقرير OEE حسب الوردية' : 'Shift-Scoped OEE Report Window'}</strong>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                  <select
                    className="sf-input"
                    style={{ width: 'auto', minWidth: 190 }}
                    value={selectedShift}
                    onChange={(e) => loadShiftReport(e.target.value, shiftDate)}
                  >
                    <option value="">{isAr ? 'آخر 8 ساعات (افتراضي)' : 'Last 8 Hours (Default)'}</option>
                    {shifts.map((s) => (
                      <option key={s.shift_code} value={s.shift_code}>
                        {s.shift_code} — {isAr ? s.name_ar : s.name_en} ({String(s.start_time_local).slice(0, 5)}–{String(s.end_time_local).slice(0, 5)})
                      </option>
                    ))}
                  </select>
                  <input
                    type="date"
                    className="sf-input"
                    style={{ width: 'auto' }}
                    value={shiftDate}
                    onChange={(e) => {
                      setShiftDate(e.target.value);
                      if (selectedShift) loadShiftReport(selectedShift, e.target.value);
                    }}
                  />
                  {shiftLoading && <span className="txt-muted" style={{ fontSize: 12 }}>{isAr ? 'جاري الحساب...' : 'Computing...'}</span>}
                </div>
              </div>
              {shiftReport?.shift_context && (
                <div className="txt-muted" style={{ fontSize: 12, marginTop: 8 }} dir="ltr">
                  {shiftReport.shift_context.shift_code} · TZ: {shiftReport.shift_context.timezone_name} ·{' '}
                  {shiftReport.shift_context.window_start_local} → {shiftReport.shift_context.window_end_local}
                  {shiftReport.shift_context.crosses_midnight ? ' (Crosses Midnight)' : ''} · Planned Break:{' '}
                  {fmt((shiftReport.shift_context.effective_planned_break_sec || 0) / 60, 0)} min
                </div>
              )}
            </section>
          )}

          <div className="sf-grid-4">
            <KpiCard label={isAr ? 'الإتاحة (Availability)' : 'Availability'} value={activeOee.availability_pct != null ? `${fmt(activeOee.availability_pct, 1)}%` : '—'} tone="running" />
            <KpiCard label={isAr ? 'الأداء (Performance)' : 'Performance'} value={activeOee.performance_pct != null ? `${fmt(activeOee.performance_pct, 1)}%` : '—'} tone="info" />
            <KpiCard label={isAr ? 'الجودة (Quality)' : 'Quality'} value={activeOee.quality_pct != null ? `${fmt(activeOee.quality_pct, 1)}%` : '—'} tone="running" />
            <KpiCard
              label={isAr ? 'الكفاءة الكلية (OEE)' : 'Overall OEE'}
              value={activeOee.oee_estimate != null && activeOee.oee_reliability !== 'INSUFFICIENT_DATA' ? `${fmt(activeOee.oee_estimate, 1)}%` : '—'}
              badge={<ProvenanceBadge status={activeOee.data_provenance || activeOee.oee_reliability || 'INSUFFICIENT_DATA'} lang={lang} />}
              tone="idle"
            />
          </div>

          {activeOee.oee_breakdown && (
            <section className="sf-card">
              <div className="sf-card-head">
                <div>
                  <h2>{isAr ? 'تفاصيل تدقيق معادلة OEE (Audit Breakdown)' : 'OEE Formula Audit Breakdown'}</h2>
                </div>
                <div style={{ display: 'flex', gap: 6 }}>
                  <ProvenanceBadge status={activeOee.data_provenance || 'INSUFFICIENT_DATA'} lang={lang} />
                  <StatusBadge
                    label={activeOee.oee_reliability || 'INSUFFICIENT_DATA'}
                    tone={activeOee.oee_reliability === 'VERIFIED_TIMESERIES' ? 'running' : 'idle'}
                  />
                </div>
              </div>
              <div className="sf-grid-4">
                <div className="sf-subcard">
                  <span className="txt-muted" style={{ fontSize: 11.5 }}>{isAr ? 'زمن التشغيل الفعلي (Run)' : 'Run Time'}</span>
                  <strong dir="ltr">{fmt(activeOee.oee_breakdown.run_time_sec / 60, 1)} min</strong>
                </div>
                <div className="sf-subcard">
                  <span className="txt-muted" style={{ fontSize: 11.5 }}>{isAr ? 'زمن الإنتاج المخطط' : 'Planned Prod. Time'}</span>
                  <strong dir="ltr">{fmt(activeOee.oee_breakdown.planned_production_time_sec / 60, 1)} min</strong>
                </div>
                <div className="sf-subcard">
                  <span className="txt-muted" style={{ fontSize: 11.5 }}>{isAr ? 'توقف مخطط / غير مخطط' : 'Planned / Unplanned'}</span>
                  <strong dir="ltr">
                    {fmt(activeOee.oee_breakdown.planned_downtime_sec / 60, 1)} / {fmt(activeOee.oee_breakdown.unplanned_stop_time_sec / 60, 1)} min
                  </strong>
                </div>
                <div className="sf-subcard">
                  <span className="txt-muted" style={{ fontSize: 11.5 }}>{isAr ? 'فجوة بيانات مفقودة' : 'Missing Data Gap'}</span>
                  <strong className={activeOee.oee_breakdown.missing_data_sec > 60 ? 'txt-warn' : ''} dir="ltr">
                    {fmt(activeOee.oee_breakdown.missing_data_sec / 60, 1)} min ({fmt(activeOee.oee_breakdown.sample_count, 0)} samples)
                  </strong>
                </div>
              </div>
            </section>
          )}

          <div className="sf-grid-2">
            <section className="sf-card">
              <div className="sf-card-head">
                <div>
                  <h2>{isAr ? 'تحليل باريتو لأسباب التوقف' : 'Downtime Root-Cause Pareto'}</h2>
                </div>
              </div>
              {pareto.length === 0 ? (
                <EmptyState message={isAr ? 'لا توجد توقفات مسجلة.' : 'No downtime events logged.'} />
              ) : (
                <div className="sf-stack">
                  {pareto.map((p) => (
                    <div key={p.reason_code} className="sf-subcard">
                      <div className="sf-row-between">
                        <strong>{p.reason_label_ar}</strong>
                        <span className="txt-err" dir="ltr">
                          {fmt(p.total_cost_egp, 0)} {isAr ? 'ج.م' : 'EGP'} ({fmt(p.share_pct, 1)}%)
                        </span>
                      </div>
                      <div className="sf-progress">
                        <div className="sf-progress-fill" style={{ width: `${Math.min(p.share_pct, 100)}%` }} />
                      </div>
                      <span className="txt-muted" style={{ fontSize: 12 }}>
                        {p.occurrences} {isAr ? 'مرة' : 'events'} · {fmt(p.total_minutes, 0)} {isAr ? 'دقيقة' : 'min'}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section className="sf-card">
              <div className="sf-card-head">
                <div>
                  <h2>{isAr ? 'سجل التوقفات الموثقة' : 'Logged Downtime Events'}</h2>
                </div>
              </div>
              {downtimeEvents.length === 0 ? (
                <EmptyState message={isAr ? 'لا توجد سجلات توقف.' : 'No downtime logs.'} />
              ) : (
                <div className="sf-table-wrap">
                  <table className="sf-table">
                    <thead>
                      <tr>
                        <th>{isAr ? 'الماكينة' : 'Machine'}</th>
                        <th>{isAr ? 'السبب' : 'Reason'}</th>
                        <th>{isAr ? 'المدة' : 'Min'}</th>
                        <th>{isAr ? 'التكلفة' : 'Loss (EGP)'}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {downtimeEvents.map((ev) => (
                        <tr key={ev.id}>
                          <td><span className="sf-code-pill">{ev.machine_id}</span></td>
                          <td>{ev.reason_label_ar}</td>
                          <td dir="ltr">{fmt(ev.duration_min, 0)}</td>
                          <td className="txt-err" dir="ltr">{fmt(ev.cost_loss_egp, 0)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}
