import {
  DataSourceBadge,
  EmptyState,
  KpiCard,
  NoticeBanner,
  ProvenanceBadge,
  RadialGauge,
  StatusBadge,
} from '../components/UiPrimitives';
import { fmt, fmtTime, getMachineStateMeta } from '../utils/format';

export function DashboardPage({
  suite,
  lang,
  onOpenMachine,
  onNavigate,
  onOpenDowntimeModal,
}) {
  const isAr = lang === 'ar';
  const machines = suite?.machines || [];
  const oee = suite?.oee || {};
  const fin = suite?.financial_kpis || {};
  const lines = suite?.production_lines || [];
  const alarms = (suite?.alarms_center?.active_alarms || []).filter((a) => !a.acknowledged);
  const events = (suite?.alarms_center?.event_logs || []).slice(0, 6);

  return (
    <div className="sf-stack" style={{ gap: 18 }}>
      {/* Honest Data Provenance Banner */}
      <NoticeBanner
        tone="demo"
        title={isAr ? 'مصدر البيانات الحالي: بيئة اختبار محلية (Lab Simulator / MQTTS)' : 'Active Data Source: Local Lab Simulator / MQTTS'}
        action={<DataSourceBadge type="STREAM" lang={lang} />}
      >
        {isAr
          ? 'القراءات اللحظية واردة عبر Node-RED → Mosquitto TLS → PostgreSQL. في وضع المختبر الافتراضي يعمل محاكي 5 ماكينات، وبعض مؤشرات الطاقة وOEE تقديرية لحين تفعيل بوابة PLC الحقيقية.'
          : 'Telemetry streams through Node-RED → Mosquitto TLS → PostgreSQL. Default lab mode uses the 5-machine simulator; certain OEE/energy figures are derived snapshots until real PLC commissioning.'}
      </NoticeBanner>

      {/* 4 Focused Executive & Shift KPIs (Calm, High Signal, Zero Clutter) */}
      <div className="sf-grid-4">
        <KpiCard
          label={isAr ? 'كفاءة المعدات (OEE)' : 'Overall OEE'}
          value={oee.oee_estimate != null && oee.oee_reliability !== 'INSUFFICIENT_DATA' ? `${fmt(oee.oee_estimate, 1)}%` : '—'}
          tone="running"
          badge={<ProvenanceBadge status={oee.data_provenance || oee.oee_reliability || 'INSUFFICIENT_DATA'} lang={lang} />}
          sub={
            oee.oee_estimate != null
              ? `A ${fmt(oee.availability_pct, 1)}% · P ${fmt(oee.performance_pct, 1)}% · Q ${fmt(oee.quality_pct, 1)}%`
              : isAr ? 'بيانات غير كافية لحساب OEE موثوق' : 'Insufficient data for reliable OEE'
          }
        />
        <KpiCard
          label={isAr ? 'الإنتاج الفعلي / المستهدف' : 'Actual vs Target'}
          value={`${fmt(fin.overall_order_completion_pct, 1)}%`}
          tone="info"
          sub={`${fmt(fin.total_good_qty, 0)} / ${fmt(fin.total_target_qty, 0)} ${isAr ? 'قطعة جيدة' : 'good pcs'}`}
        />
        <KpiCard
          label={isAr ? 'الحمل الكهربائي والوردية' : 'Active Power & Shift'}
          value={`${fmt(oee.power_kw, 1)} kW`}
          tone="idle"
          sub={`${fmt(fin.total_energy_kwh, 1)} kWh (${fmt(fin.total_energy_cost_egp, 0)} ${isAr ? 'ج.م' : 'EGP'})`}
        />
        <KpiCard
          label={isAr ? 'التوقفات وخسائر الوردية' : 'Downtime & Shift Loss'}
          value={`${fmt(fin.total_shift_loss_egp, 0)} ${isAr ? 'ج.م' : 'EGP'}`}
          tone={fin.downtime_minutes > 0 ? 'fault' : 'running'}
          sub={`${fmt(fin.downtime_minutes, 0)} ${isAr ? 'دقيقة توقف' : 'min downtime'} · ${fmt(oee.running, 0)}/${fmt(oee.machines, 0)} ${isAr ? 'شغالة' : 'running'}`}
        />
      </div>

      {/* Machine Fleet Status Strip (Compact & Actionable — Full Details in Machines Page) */}
      <section className="sf-card">
        <div className="sf-card-head">
          <div>
            <h2>{isAr ? 'حالة الماكينات اللحظية' : 'Live Machine Fleet Status'}</h2>
            <p>
              {isAr
                ? 'انقر على أي ماكينة لفتح ملفها الهندسي والمتغيرات الحية.'
                : 'Click any machine to inspect its engineering profile and live tags.'}
            </p>
          </div>
          <button
            type="button"
            className="sf-btn sf-btn-ghost sf-btn-sm"
            onClick={() => onNavigate('machines')}
          >
            {isAr ? 'فتح خريطة الصالة ←' : 'Open Shop Floor →'}
          </button>
        </div>

        {machines.length === 0 ? (
          <EmptyState
            message={
              isAr
                ? 'لا توجد بيانات ماكينات مستلمة بعد. تحقق من اتصال Mosquitto و Node-RED.'
                : 'No machine telemetry received yet. Verify Mosquitto and Node-RED status.'
            }
          />
        ) : (
          <div className="sf-grid-auto">
            {machines.map((m) => {
              const st = getMachineStateMeta(m.state_desc);
              return (
                <div
                  key={m.machine_id}
                  className={`sf-station-node tone-${st.tone}`}
                  onClick={() => onOpenMachine(m.machine_id)}
                >
                  <div className="sf-row-between">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span className="sf-code-pill">{m.machine_id}</span>
                      <StatusBadge label={isAr ? st.ar : st.en} tone={st.tone} />
                    </div>
                    <RadialGauge value={m.machine_oee_pct} size={44} stroke={4.5} color={st.color} />
                  </div>

                  <strong style={{ fontSize: 13.5 }}>
                    {isAr ? m.profile?.machine_name_ar : m.profile?.machine_name_en}
                  </strong>

                  <div className="sf-metrics-mini" dir="ltr">
                    <div>
                      <span>{isAr ? 'القدرة' : 'Power'}</span>
                      <strong>{fmt(m.power_kw, 1)} kW</strong>
                    </div>
                    <div>
                      <span>{isAr ? 'الدورة' : 'Cycle'}</span>
                      <strong>{fmt(m.cycle_time_ms, 0)} ms</strong>
                    </div>
                  </div>

                  <div className="sf-row-between" style={{ fontSize: 12 }}>
                    <span className="txt-muted">
                      {isAr ? 'الإنجاز:' : 'Progress:'} <b dir="ltr">{fmt(m.completion_pct, 1)}%</b>
                    </span>
                    <button
                      type="button"
                      className="sf-btn sf-btn-ghost sf-btn-sm"
                      onClick={(e) => {
                        e.stopPropagation();
                        onOpenDowntimeModal(m);
                      }}
                    >
                      {isAr ? 'تسجيل توقف' : 'Log Stop'}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Two-Column Operational Intelligence: Lines & Priority Alarms */}
      <div className="sf-grid-2">
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'ملخص خطوط الإنتاج' : 'Production Lines Summary'}</h2>
            </div>
            <button
              type="button"
              className="sf-btn sf-btn-ghost sf-btn-sm"
              onClick={() => onNavigate('production')}
            >
              {isAr ? 'تفاصيل الإنتاج' : 'Production Details'}
            </button>
          </div>
          <div className="sf-stack">
            {lines.map((ln) => (
              <div key={ln.line_id} className="sf-subcard">
                <div className="sf-row-between">
                  <strong>{isAr ? ln.line_name_ar : ln.line_name_en}</strong>
                  <StatusBadge
                    label={ln.status === 'ACTIVE_LIVE' ? (isAr ? 'نشط' : 'ACTIVE') : (isAr ? 'غير مهيأ' : 'NOT CONFIGURED')}
                    tone={ln.status === 'ACTIVE_LIVE' ? 'running' : 'offline'}
                  />
                </div>
                <span className="txt-muted" style={{ fontSize: 12 }}>
                  {isAr ? 'المشرف:' : 'Supervisor:'} {ln.supervisor} ·{' '}
                  {ln.machines.length > 0 ? ln.machines.join(', ') : isAr ? 'بدون ماكينات مهيأة' : 'No machines configured'}
                </span>
                {ln.status === 'ACTIVE_LIVE' && (
                  <div className="sf-progress">
                    <div
                      className="sf-progress-fill"
                      style={{ width: `${Math.min(fin.overall_order_completion_pct || 0, 100)}%` }}
                    />
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>

        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'التنبيهات ذات الأولوية' : 'Priority Active Alarms'}</h2>
              <p>
                {isAr
                  ? 'ملخص سريع — تتم الإدارة الكاملة وتأكيد الاستلام من مركز الإنذارات.'
                  : 'Quick summary — full acknowledgment & rules live in Alarms Center.'}
              </p>
            </div>
            <button
              type="button"
              className="sf-btn sf-btn-primary sf-btn-sm"
              onClick={() => onNavigate('alarms')}
            >
              {isAr ? `مركز الإنذارات (${alarms.length})` : `Alarms Center (${alarms.length})`}
            </button>
          </div>

          {alarms.length === 0 ? (
            <EmptyState message={isAr ? 'لا توجد تنبيهات نشطة غير مؤكدة.' : 'No unacknowledged active alarms.'} />
          ) : (
            <div className="sf-stack">
              {alarms.slice(0, 3).map((a) => (
                <div
                  key={a.alert_id}
                  className={`sf-alarm-card ${a.severity === 'CRITICAL' ? 'critical' : ''}`}
                >
                  <div className="sf-row-between">
                    <strong style={{ fontSize: 13 }}>{a.title_ar}</strong>
                    <StatusBadge
                      label={a.severity}
                      tone={a.severity === 'CRITICAL' ? 'fault' : 'idle'}
                    />
                  </div>
                  <span className="txt-muted" style={{ fontSize: 12 }}>
                    {a.machine_id} · {fmt(a.impact_egp_hr, 0)} {isAr ? 'ج.م/ساعة' : 'EGP/hr'}
                  </span>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      {/* Recent Operational Events */}
      <section className="sf-card">
        <div className="sf-card-head">
          <div>
            <h2>{isAr ? 'آخر الأحداث التشغيلية' : 'Recent Operational Events'}</h2>
          </div>
          <button
            type="button"
            className="sf-btn sf-btn-ghost sf-btn-sm"
            onClick={() => onNavigate('alarms', 'events')}
          >
            {isAr ? 'عرض السجل الكامل' : 'View Full Log'}
          </button>
        </div>
        {events.length === 0 ? (
          <EmptyState message={isAr ? 'لا توجد أحداث مسجلة بعد.' : 'No operational events recorded yet.'} />
        ) : (
          <div className="sf-table-wrap">
            <table className="sf-table">
              <thead>
                <tr>
                  <th>{isAr ? 'الوقت' : 'Time'}</th>
                  <th>{isAr ? 'المستخدم' : 'Actor'}</th>
                  <th>{isAr ? 'العملية' : 'Action'}</th>
                  <th>{isAr ? 'النتيجة' : 'Outcome'}</th>
                  <th>{isAr ? 'التفاصيل' : 'Detail'}</th>
                </tr>
              </thead>
              <tbody>
                {events.map((ev, idx) => (
                  <tr key={`${ev.ts}-${idx}`}>
                    <td className="mono">{fmtTime(ev.ts)}</td>
                    <td>{ev.actor}</td>
                    <td><code>{ev.action}</code></td>
                    <td>
                      <StatusBadge
                        label={ev.outcome}
                        tone={ev.outcome?.includes('DENIED') || ev.outcome?.includes('BLOCKED') ? 'fault' : 'running'}
                      />
                    </td>
                    <td>{ev.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
