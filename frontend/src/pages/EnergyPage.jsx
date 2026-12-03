import {
  DataSourceBadge,
  KpiCard,
  NoticeBanner,
  ProvenanceBadge,
  StatusBadge,
  TabBar,
} from '../components/UiPrimitives';
import { fmt } from '../utils/format';

const TABS = [
  { id: 'overview', ar: 'استهلاك الطاقة وكثافة SEC', en: 'Consumption & SEC' },
  { id: 'three-phase', ar: 'المعاملات الكهربائية (3-Phase)', en: '3-Phase Parameters' },
  { id: 'utilities', ar: 'المرافق والمولدات والـ UPS', en: 'Utilities & Auxiliary' },
];

export function EnergyPage({ suite, lang, activeTab, onChangeTab }) {
  const isAr = lang === 'ar';
  const machines = suite?.machines || [];
  const elec = suite?.electrical_summary || {};
  const fin = suite?.financial_kpis || {};
  const tab = TABS.some((t) => t.id === activeTab) ? activeTab : 'overview';

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <TabBar tabs={TABS} activeTab={tab} onChange={onChangeTab} lang={lang} />

      <NoticeBanner
        tone="info"
        title={isAr ? 'مصدر القياسات الكهربائية والطاقة (Phase 3B)' : 'Energy & Electrical Telemetry Provenance'}
        action={<DataSourceBadge type="STREAM" lang={lang} customLabel={isAr ? 'تكامل زمني فعلي (kWh)' : 'Time-Integrated kWh'} />}
      >
        {isAr
          ? 'يُحسب استهلاك الطاقة (kWh) بالتكامل الزمني شبه المنحرف (Trapezoidal Integration) لقراءات القدرة الفعلية (kW) في PostgreSQL. عند غياب عداد ثلاثي الأطوار حقيقي، تظهر الفازات L1/L2/L3 كـ «غير مقاس (Not Metered)» دون أي قيم مصطنعة.'
          : 'Energy (kWh) is computed via trapezoidal time integration of real power_kw readings in PostgreSQL. When per-phase 3-phase meters are absent, L1/L2/L3 columns honestly display Not Metered without synthetic values.'}
      </NoticeBanner>

      <div className="sf-grid-4">
        <KpiCard
          label={isAr ? 'القدرة الفعالة الكلية' : 'Total Active Power'}
          value={`${fmt(elec.total_active_kw, 2)} kW`}
          tone="idle"
          sub={`Peak: ${fmt(elec.peak_demand_kw, 1)} kW`}
        />
        <KpiCard
          label={isAr ? 'القدرة الظاهرية / معامل القدرة' : 'Apparent Power / PF'}
          value={`${fmt(elec.total_apparent_kva, 1)} kVA`}
          tone="info"
          sub={`PF ${fmt(elec.avg_power_factor, 2)} · ${fmt(elec.total_reactive_kvar, 1)} kVAR`}
        />
        <KpiCard
          label={isAr ? 'استهلاك وتكلفة الوردية' : 'Shift Energy & Cost'}
          value={`${fmt(elec.shift_energy_kwh, 1)} kWh`}
          tone="running"
          sub={`${fmt(fin.total_energy_cost_egp, 0)} ${isAr ? 'ج.م' : 'EGP'}`}
        />
        <KpiCard
          label={isAr ? 'هدر طاقة الخمول (Idle)' : 'Idle Energy Waste'}
          value={`${fmt(fin.idle_energy_waste_egp, 1)} ${isAr ? 'ج.م' : 'EGP'}`}
          tone="fault"
          sub={`${fmt(fin.idle_energy_kwh, 1)} kWh`}
        />
      </div>

      {tab === 'overview' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'استهلاك الطاقة وكثافة الطاقة النوعية (SEC) لكل ماكينة' : 'Per-Machine Energy & Specific Energy Consumption (SEC)'}</h2>
            </div>
          </div>
          <div className="sf-table-wrap">
            <table className="sf-table">
              <thead>
                <tr>
                  <th>{isAr ? 'الماكينة' : 'Machine'}</th>
                  <th>kW</th>
                  <th>{isAr ? 'استهلاك الوردية (kWh)' : 'Shift (kWh)'}</th>
                  <th>{isAr ? 'هدر الخمول (kWh)' : 'Idle Waste (kWh)'}</th>
                  <th>{isAr ? 'التكلفة (ج.م)' : 'Cost (EGP)'}</th>
                  <th>{isAr ? 'SEC (kWh/1k pcs)' : 'SEC (kWh/1k)'}</th>
                  <th>{isAr ? 'مصدر الموثوقية' : 'Provenance'}</th>
                </tr>
              </thead>
              <tbody>
                {machines.map((m) => (
                  <tr key={m.machine_id}>
                    <td><span className="sf-code-pill">{m.machine_id}</span></td>
                    <td dir="ltr"><b>{fmt(m.power_kw, 2)}</b></td>
                    <td dir="ltr">{m.energy_kwh != null ? fmt(m.energy_kwh, 1) : '—'}</td>
                    <td className={(m.idle_kwh || 0) > 5 ? 'txt-warn' : ''} dir="ltr">{m.idle_kwh != null ? fmt(m.idle_kwh, 1) : '—'}</td>
                    <td dir="ltr">{m.energy_cost_egp != null ? fmt(m.energy_cost_egp, 0) : '—'}</td>
                    <td dir="ltr">{m.sec_kwh_per_1000 != null ? fmt(m.sec_kwh_per_1000, 2) : '—'}</td>
                    <td><ProvenanceBadge status={m.energy_provenance || m.energy_reliability || 'INSUFFICIENT_DATA'} lang={lang} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === 'three-phase' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'تفصيل الأطوار الثلاثة (L1 / L2 / L3)' : '3-Phase Electrical Metering (L1 / L2 / L3)'}</h2>
            </div>
            <DataSourceBadge type="NOT_CONFIGURED" lang={lang} customLabel={isAr ? 'يتطلب عداد 3-Phase لكل فاز' : 'Requires Per-Phase 3P Meter'} />
          </div>
          <div className="sf-table-wrap">
            <table className="sf-table">
              <thead>
                <tr>
                  <th>{isAr ? 'الماكينة' : 'Machine'}</th>
                  <th>kW / kVA / kVAR</th>
                  <th>PF</th>
                  <th>V (L1 / L2 / L3)</th>
                  <th>A (L1 / L2 / L3)</th>
                  <th>{isAr ? 'عدم الاتزان' : 'Imbalance'}</th>
                  <th>{isAr ? 'الموثوقية' : 'Reliability'}</th>
                </tr>
              </thead>
              <tbody>
                {machines.map((m) => {
                  const has3p = Boolean(m.electrical?.three_phase_metered);
                  return (
                    <tr key={m.machine_id}>
                      <td><span className="sf-code-pill">{m.machine_id}</span></td>
                      <td dir="ltr">
                        {fmt(m.electrical?.active_power_kw, 1)} / {fmt(m.electrical?.apparent_power_kva, 1)} / {fmt(m.electrical?.reactive_power_kvar, 1)}
                      </td>
                      <td dir="ltr">{fmt(m.electrical?.power_factor, 2)}</td>
                      <td dir="ltr">
                        {has3p
                          ? `${fmt(m.electrical.voltage_l1_v, 1)} / ${fmt(m.electrical.voltage_l2_v, 1)} / ${fmt(m.electrical.voltage_l3_v, 1)} V`
                          : isAr ? 'غير مقاس' : 'Not Metered'}
                      </td>
                      <td dir="ltr">
                        {has3p
                          ? `${fmt(m.electrical.current_l1_a, 1)} / ${fmt(m.electrical.current_l2_a, 1)} / ${fmt(m.electrical.current_l3_a, 1)} A`
                          : isAr ? 'غير مقاس' : 'Not Metered'}
                      </td>
                      <td dir="ltr">
                        {has3p
                          ? `${m.electrical.voltage_imbalance_pct}% / ${m.electrical.current_imbalance_pct}%`
                          : '—'}
                      </td>
                      <td>
                        <ProvenanceBadge status={has3p ? 'MEASURED' : 'NOT_METERED'} lang={lang} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === 'utilities' && (
        <div className="sf-grid-2">
          {(elec.utilities || []).map((u) => {
            const unconf = u.status === 'NOT_CONFIGURED';
            return (
              <div key={u.utility_id} className="sf-card">
                <div className="sf-row-between">
                  <strong>{isAr ? u.name_ar : u.name_en}</strong>
                  <StatusBadge label={u.status} tone={unconf ? 'offline' : 'running'} />
                </div>
                <p className="txt-muted" style={{ margin: 0, fontSize: 13 }}>{u.reading_label}</p>
                <span className="txt-muted" style={{ fontSize: 11.5 }}>
                  {isAr ? 'المصدر:' : 'Source:'} {u.source}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
