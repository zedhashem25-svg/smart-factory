import {
  DataSourceBadge,
  EmptyState,
  NoticeBanner,
  RadialGauge,
  Sparkline,
  StatusBadge,
  TabBar,
} from '../components/UiPrimitives';
import { fmt, getDataQualityMeta, getMachineStateMeta } from '../utils/format';

const TABS = [
  { id: 'floor', ar: 'خريطة صالة الإنتاج', en: 'Shop-Floor Topology' },
  { id: 'registry', ar: 'سجل الماكينات', en: 'Machine Registry' },
  { id: 'profile', ar: 'ملف الماكينة والمتغيرات الحية', en: 'Machine Profile & Tags' },
];

export function MachinesPage({
  suite,
  lang,
  activeTab,
  onChangeTab,
  selectedMachineId,
  onSelectMachine,
  onOpenDowntimeModal,
}) {
  const isAr = lang === 'ar';
  const machines = suite?.machines || [];
  const selected = machines.find((m) => m.machine_id === selectedMachineId) || machines[0] || null;
  const tab = TABS.some((t) => t.id === activeTab) ? activeTab : 'floor';

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <TabBar tabs={TABS} activeTab={tab} onChange={onChangeTab} lang={lang} />

      {machines.length === 0 ? (
        <EmptyState
          message={isAr ? 'لا توجد ماكينات متصلة حاليًا.' : 'No machines currently reporting.'}
        />
      ) : (
        <>
          {/* TAB 1: SHOP FLOOR TOPOLOGY */}
          {tab === 'floor' && (
            <section className="sf-card">
              <div className="sf-card-head">
                <div>
                  <h2>{isAr ? 'خريطة محطات خط الإنتاج L1' : 'Line L1 Shop-Floor Topology'}</h2>
                  <p>
                    {isAr
                      ? 'انقر على أي محطة للانتقال مباشرةً إلى ملف الماكينة والمتغيرات الحية.'
                      : 'Select any station to inspect its PLC tags, trend sparkline, and reliability metrics.'}
                  </p>
                </div>
                <DataSourceBadge type="STREAM" lang={lang} />
              </div>

              <div className="sf-grid-auto">
                {machines.map((m, idx) => {
                  const st = getMachineStateMeta(m.state_desc);
                  const dq = getDataQualityMeta(m.data_quality);
                  return (
                    <div
                      key={m.machine_id}
                      className={`sf-station-node tone-${st.tone}`}
                      onClick={() => {
                        onSelectMachine(m.machine_id);
                        onChangeTab('profile');
                      }}
                    >
                      <div className="sf-row-between">
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <span className="txt-muted mono">0{idx + 1}</span>
                          <span className="sf-code-pill">{m.machine_id}</span>
                          <StatusBadge label={isAr ? st.ar : st.en} tone={st.tone} />
                        </div>
                        <RadialGauge value={m.machine_oee_pct} size={46} stroke={4.5} color={st.color} />
                      </div>

                      <div>
                        <strong style={{ display: 'block', fontSize: 13.5 }}>
                          {isAr ? m.profile?.machine_name_ar : m.profile?.machine_name_en}
                        </strong>
                        <span className="txt-muted" style={{ fontSize: 11.5 }}>
                          {m.profile?.zone_ar} · {m.profile?.protocol}
                        </span>
                      </div>

                      <div className="sf-metrics-mini" dir="ltr">
                        <div>
                          <span>{isAr ? 'القدرة' : 'Power'}</span>
                          <strong>{fmt(m.power_kw, 1)} kW</strong>
                        </div>
                        <div>
                          <span>{isAr ? 'الحرارة' : 'Temp'}</span>
                          <strong className={m.temp_c >= 63 ? 'txt-warn' : ''}>{fmt(m.temp_c, 1)} °C</strong>
                        </div>
                        <div>
                          <span>{isAr ? 'الدورة' : 'Cycle'}</span>
                          <strong>{fmt(m.cycle_time_ms, 0)} ms</strong>
                        </div>
                        <div>
                          <span>{isAr ? 'الإنتاج الجيد' : 'Good Qty'}</span>
                          <strong>{fmt(m.good_count, 0)}</strong>
                        </div>
                      </div>

                      <div className="sf-row-between">
                        <Sparkline data={m.sparkline_power} color={st.color} width={115} height={28} />
                        <StatusBadge label={isAr ? dq.ar : dq.en} tone={dq.tone} />
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          )}

          {/* TAB 2: MACHINE REGISTRY TABLE */}
          {tab === 'registry' && (
            <section className="sf-card">
              <div className="sf-card-head">
                <div>
                  <h2>{isAr ? 'سجل الماكينات والاتصال الصناعي' : 'Industrial Machine Registry'}</h2>
                </div>
                <DataSourceBadge type="IN_MEMORY" lang={lang} />
              </div>
              <div className="sf-table-wrap">
                <table className="sf-table">
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>{isAr ? 'الماكينة' : 'Machine'}</th>
                      <th>{isAr ? 'الحالة' : 'State'}</th>
                      <th>{isAr ? 'البروتوكول' : 'Protocol'}</th>
                      <th>{isAr ? 'عنوان PLC' : 'PLC Address'}</th>
                      <th>{isAr ? 'وضع التحكم' : 'Control Mode'}</th>
                      <th>{isAr ? 'إجراء' : 'Action'}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {machines.map((m) => {
                      const st = getMachineStateMeta(m.state_desc);
                      return (
                        <tr key={m.machine_id}>
                          <td><span className="sf-code-pill">{m.machine_id}</span></td>
                          <td>{isAr ? m.profile?.machine_name_ar : m.profile?.machine_name_en}</td>
                          <td><StatusBadge label={isAr ? st.ar : st.en} tone={st.tone} /></td>
                          <td>{m.profile?.protocol}</td>
                          <td className="mono">{m.profile?.plc_address}</td>
                          <td><StatusBadge label={m.profile?.control_mode} tone="running" /></td>
                          <td>
                            <button
                              type="button"
                              className="sf-btn sf-btn-ghost sf-btn-sm"
                              onClick={() => {
                                onSelectMachine(m.machine_id);
                                onChangeTab('profile');
                              }}
                            >
                              {isAr ? 'عرض الملف' : 'Inspect'}
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {/* TAB 3: MACHINE PROFILE & LIVE TAGS */}
          {tab === 'profile' && selected && (
            <div className="sf-stack" style={{ gap: 16 }}>
              <div className="sf-row-between">
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  {machines.map((m) => (
                    <button
                      key={m.machine_id}
                      type="button"
                      className={`sf-tab-btn ${selected.machine_id === m.machine_id ? 'active' : ''}`}
                      onClick={() => onSelectMachine(m.machine_id)}
                    >
                      {m.machine_id}
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  className="sf-btn sf-btn-primary sf-btn-sm"
                  onClick={() => onOpenDowntimeModal(selected)}
                >
                  {isAr ? 'تسجيل توقف للماكينة' : 'Log Machine Downtime'}
                </button>
              </div>

              <div className="sf-grid-2">
                <section className="sf-card">
                  <div className="sf-card-head">
                    <div>
                      <h2>
                        {selected.machine_id} —{' '}
                        {isAr ? selected.profile?.machine_name_ar : selected.profile?.machine_name_en}
                      </h2>
                      <p>{selected.profile?.manufacturer} · {selected.profile?.model}</p>
                    </div>
                    <StatusBadge
                      label={selected.profile?.control_mode || 'MONITORING_ONLY'}
                      tone="running"
                    />
                  </div>

                  <div className="sf-kv-list">
                    <div className="sf-kv-row"><span>Serial Number</span><b>{selected.profile?.serial_number}</b></div>
                    <div className="sf-kv-row"><span>Machine Type</span><b>{selected.profile?.machine_type}</b></div>
                    <div className="sf-kv-row"><span>PLC Controller</span><b>{selected.profile?.plc_vendor}</b></div>
                    <div className="sf-kv-row"><span>PLC Network</span><code>{selected.profile?.plc_address}</code></div>
                    <div className="sf-kv-row"><span>Protocol</span><b>{selected.profile?.protocol}</b></div>
                    <div className="sf-kv-row"><span>MQTT Topic</span><code>{selected.profile?.mqtt_topic}</code></div>
                    <div className="sf-kv-row"><span>Interlock</span><b>{selected.profile?.interlock_status}</b></div>
                  </div>
                </section>

                <section className="sf-card">
                  <div className="sf-card-head">
                    <div>
                      <h2>{isAr ? 'المتغيرات الحية والاعتمادية' : 'Live Tags & Reliability'}</h2>
                    </div>
                    <DataSourceBadge type="DERIVED" lang={lang} customLabel={isAr ? 'MTBF/MTTR تقديري' : 'Estimated MTBF/MTTR'} />
                  </div>

                  <div className="sf-grid-3">
                    <div className="sf-subcard">
                      <span className="txt-muted" style={{ fontSize: 11.5 }}>OEE</span>
                      <strong dir="ltr">{fmt(selected.machine_oee_pct, 1)}%</strong>
                    </div>
                    <div className="sf-subcard">
                      <span className="txt-muted" style={{ fontSize: 11.5 }}>MTBF</span>
                      <strong dir="ltr">{fmt(selected.history_stats?.mtbf_hours, 1)} hr</strong>
                    </div>
                    <div className="sf-subcard">
                      <span className="txt-muted" style={{ fontSize: 11.5 }}>MTTR</span>
                      <strong dir="ltr">{fmt(selected.history_stats?.mttr_minutes, 1)} min</strong>
                    </div>
                  </div>

                  <div className="sf-grid-2">
                    {(selected.profile?.available_tags || []).map((tg) => (
                      <div key={tg.key} className="sf-subcard">
                        <span className="txt-muted" style={{ fontSize: 11.5 }}>
                          {isAr ? tg.label_ar : tg.label_en}
                        </span>
                        <strong dir="ltr">
                          {fmt(selected[tg.key], tg.key === 'total_count' ? 0 : 1)} {tg.unit}
                        </strong>
                      </div>
                    ))}
                  </div>

                  <NoticeBanner tone="info">
                    <strong>{isAr ? 'حساسات غير مهيأة في المصدر:' : 'Unconfigured Sensors:'}</strong>
                    {(selected.profile?.unconfigured_tags || []).join(' · ') || '—'}
                  </NoticeBanner>
                </section>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
