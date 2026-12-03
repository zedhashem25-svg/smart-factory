import {
  DataSourceBadge,
  NoticeBanner,
  TabBar,
} from '../components/UiPrimitives';
import { api } from '../services/api';
import { fmt } from '../utils/format';

const TABS = [
  { id: 'export', ar: 'مركز التصدير والتقارير', en: 'Reports & Export Center' },
  { id: 'roi', ar: 'حاسبة العائد الاستثماري (ROI)', en: 'Factory ROI Simulator' },
];

export function ReportsPage({
  suite,
  lang,
  activeTab,
  onChangeTab,
  roiInputs,
  roiResult,
  onChangeRoiInputs,
}) {
  const isAr = lang === 'ar';
  const fin = suite?.financial_kpis || {};
  const oee = suite?.oee || {};
  const tab = TABS.some((t) => t.id === activeTab) ? activeTab : 'export';

  const updateRoiField = (field, value) => {
    const next = { ...roiInputs, [field]: Number(value) || 0 };
    onChangeRoiInputs(next);
  };

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <TabBar tabs={TABS} activeTab={tab} onChange={onChangeTab} lang={lang} />

      {tab === 'export' && (
        <div className="sf-stack" style={{ gap: 16 }}>
          <NoticeBanner
            tone="info"
            title={isAr ? 'نطاق التقارير الحالية' : 'Current Reporting Scope'}
            action={<DataSourceBadge type="STREAM" lang={lang} />}
          >
            {isAr
              ? 'تصدير CSV الحالي يعرض لقطة الوردية الحية بترميز UTF-8 BOM متوافق مع Excel. التقارير التاريخية متعددة الورديات ومقارنات الفترات قيد التطوير للمرحلة القادمة.'
              : 'Current CSV export generates a live shift snapshot (UTF-8 BOM for Excel). Historical multi-shift date-range BI comparisons are planned for the next phase.'}
          </NoticeBanner>

          <div className="sf-grid-2">
            <section className="sf-card">
              <div className="sf-card-head">
                <div>
                  <h2>{isAr ? 'تقرير الإنتاج و OEE والطاقة (CSV / Excel)' : 'Shift Production, OEE & Energy (CSV)'}</h2>
                  <p>
                    {isAr
                      ? 'ملف CSV منسق وجاهز للفتح في Microsoft Excel أو الاستيراد في أنظمة ERP.'
                      : 'UTF-8 BOM CSV formatted for Microsoft Excel and neutral ERP staging.'}
                  </p>
                </div>
              </div>
              <div className="sf-kv-list">
                <div className="sf-kv-row"><span>{isAr ? 'OEE الكلي' : 'Plant OEE'}</span><b>{fmt(oee.oee_estimate, 1)}%</b></div>
                <div className="sf-kv-row"><span>{isAr ? 'الإنتاج الجيد' : 'Good Qty'}</span><b>{fmt(fin.total_good_qty, 0)}</b></div>
                <div className="sf-kv-row"><span>{isAr ? 'إجمالي خسائر الوردية' : 'Shift Loss'}</span><b className="txt-err">{fmt(fin.total_shift_loss_egp, 0)} EGP</b></div>
              </div>
              <a className="sf-btn sf-btn-primary" href={api.getShiftCsvUrl()} download>
                ⬇ {isAr ? 'تحميل تقرير CSV' : 'Download Shift CSV'}
              </a>
            </section>

            <section className="sf-card">
              <div className="sf-card-head">
                <div>
                  <h2>{isAr ? 'التقرير التنفيذي للطباعة (PDF)' : 'Printable Executive Summary (PDF)'}</h2>
                  <p>
                    {isAr
                      ? 'طباعة نظيفة تخفي القوائم الجانبية والأزرار تلقائيًا عبر @media print.'
                      : 'Clean print layout that automatically hides navigation chrome via @media print.'}
                  </p>
                </div>
              </div>
              <button type="button" className="sf-btn sf-btn-ghost" onClick={() => window.print()}>
                🖨 {isAr ? 'طباعة / حفظ كـ PDF' : 'Print / Save as PDF'}
              </button>
            </section>
          </div>
        </div>
      )}

      {tab === 'roi' && (
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'حاسبة العائد الاستثماري للمصنع (B2B ROI Simulator)' : 'Factory B2B ROI Simulator'}</h2>
              <p>
                {isAr
                  ? 'نموذج تقديري لحساب الوفر الشهري وفترة استرداد الاستثمار بناءً على معطيات المصنع.'
                  : 'Financial estimation model for monthly savings and payback period.'}
              </p>
            </div>
            <DataSourceBadge type="DERIVED" lang={lang} customLabel={isAr ? 'نموذج مالي تقديري' : 'Financial Model'} />
          </div>

          <div className="sf-grid-4">
            <label className="sf-field">
              <span>{isAr ? 'عدد الماكينات' : 'Machines Count'}</span>
              <input
                type="number"
                min="1"
                value={roiInputs.machines_count}
                onChange={(e) => updateRoiField('machines_count', e.target.value)}
              />
            </label>
            <label className="sf-field">
              <span>{isAr ? 'ساعات التوقف شهريًا' : 'Monthly Downtime (hr)'}</span>
              <input
                type="number"
                min="1"
                value={roiInputs.unplanned_downtime_hours_month}
                onChange={(e) => updateRoiField('unplanned_downtime_hours_month', e.target.value)}
              />
            </label>
            <label className="sf-field">
              <span>{isAr ? 'تكلفة ساعة التوقف (ج.م)' : 'Downtime Cost/hr (EGP)'}</span>
              <input
                type="number"
                min="200"
                value={roiInputs.downtime_hour_cost_egp}
                onChange={(e) => updateRoiField('downtime_hour_cost_egp', e.target.value)}
              />
            </label>
            <label className="sf-field">
              <span>{isAr ? 'قدرة الخمول المهدرة (kW)' : 'Idle Power Waste (kW)'}</span>
              <input
                type="number"
                min="0"
                value={roiInputs.idle_power_kw}
                onChange={(e) => updateRoiField('idle_power_kw', e.target.value)}
              />
            </label>
          </div>

          {roiResult && (
            <div className="sf-grid-3">
              <div className="sf-subcard">
                <span className="txt-muted" style={{ fontSize: 12 }}>{isAr ? 'الوفر الشهري المقدر' : 'Estimated Monthly Savings'}</span>
                <strong className="txt-ok" style={{ fontSize: 20 }} dir="ltr">
                  {fmt(roiResult.savings_breakdown_monthly_egp?.total_monthly_savings_egp, 0)} EGP
                </strong>
              </div>
              <div className="sf-subcard">
                <span className="txt-muted" style={{ fontSize: 12 }}>{isAr ? 'فترة الاسترداد' : 'Payback Period'}</span>
                <strong style={{ fontSize: 20 }} dir="ltr">
                  {fmt(roiResult.roi_metrics?.payback_period_months, 1)} {isAr ? 'شهر' : 'Months'}
                </strong>
              </div>
              <div className="sf-subcard">
                <span className="txt-muted" style={{ fontSize: 12 }}>{isAr ? 'صافي العائد لـ 3 سنوات' : '3-Year Net Benefit'}</span>
                <strong className="txt-ok" style={{ fontSize: 20 }} dir="ltr">
                  +{fmt(roiResult.roi_metrics?.three_year_net_benefit_egp, 0)} EGP
                </strong>
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
