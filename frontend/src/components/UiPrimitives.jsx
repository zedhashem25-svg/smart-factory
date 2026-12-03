import { DATA_PROVENANCE } from '../utils/format';

export function StatusBadge({ label, tone = 'offline' }) {
  return <span className={`sf-badge tone-${tone}`}>{label}</span>;
}

const PROVENANCE_META = {
  MEASURED: { ar: 'مقاس فعليًا (MEASURED)', en: 'MEASURED', tone: 'running' },
  DERIVED: { ar: 'مشتق حسابيًا (DERIVED)', en: 'DERIVED', tone: 'info' },
  SIMULATOR: { ar: 'بيانات محاكي (SIMULATOR)', en: 'SIMULATOR', tone: 'idle' },
  STALE: { ar: 'بيانات قديمة (STALE)', en: 'STALE', tone: 'fault' },
  INSUFFICIENT_DATA: { ar: 'بيانات غير كافية', en: 'INSUFFICIENT_DATA', tone: 'offline' },
  NOT_METERED: { ar: 'غير مقاس (NOT METERED)', en: 'NOT METERED', tone: 'offline' },
};

export function ProvenanceBadge({ status = 'INSUFFICIENT_DATA', lang = 'ar' }) {
  const key = String(status || 'INSUFFICIENT_DATA').toUpperCase();
  const meta = PROVENANCE_META[key] || PROVENANCE_META.INSUFFICIENT_DATA;
  return <span className={`sf-badge tone-${meta.tone}`}>{lang === 'ar' ? meta.ar : meta.en}</span>;
}

export function DataSourceBadge({ type = 'STREAM', lang = 'ar', customLabel }) {
  const meta = DATA_PROVENANCE[type] || DATA_PROVENANCE.STREAM;
  const text = customLabel || (lang === 'ar' ? meta.ar : meta.en);
  return <span className={`sf-badge tone-${meta.tone}`}>{text}</span>;
}

export function KpiCard({ label, value, sub, tone = 'info', badge }) {
  return (
    <div className={`sf-kpi tone-${tone}`}>
      <div className="sf-kpi-label">
        <span>{label}</span>
        {badge}
      </div>
      <div className="sf-kpi-value" dir="ltr">
        {value}
      </div>
      {sub && <div className="sf-kpi-sub">{sub}</div>}
    </div>
  );
}

export function RadialGauge({ value = null, size = 54, stroke = 5, color = '#0ea5e9' }) {
  const isMissing = value === null || value === undefined || Number.isNaN(Number(value));
  const pct = isMissing ? 0 : Math.min(Math.max(Number(value), 0), 100);
  const r = (size - stroke) / 2;
  const circ = 2 * Math.PI * r;
  const offset = circ - (pct / 100) * circ;

  return (
    <div className="sf-radial" style={{ width: size, height: size }}>
      <svg width={size} height={size}>
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="rgba(148,163,184,0.2)"
          strokeWidth={stroke}
        />
        {!isMissing && (
          <circle
            cx={size / 2}
            cy={size / 2}
            r={r}
            fill="none"
            stroke={color}
            strokeWidth={stroke}
            strokeDasharray={circ}
            strokeDashoffset={offset}
            strokeLinecap="round"
            transform={`rotate(-90 ${size / 2} ${size / 2})`}
          />
        )}
      </svg>
      <span className="sf-radial-val">{isMissing ? '—' : `${Math.round(pct)}%`}</span>
    </div>
  );
}

export function Sparkline({ data = [], color = '#10b981', height = 34, width = 135 }) {
  if (!Array.isArray(data) || data.length < 2) {
    return <span className="txt-muted">—</span>;
  }
  const min = Math.min(...data);
  const max = Math.max(...data);
  const span = max - min || 1;
  const pts = data
    .map((v, i) => {
      const x = (i / (data.length - 1)) * width;
      const y = height - 4 - ((v - min) / span) * (height - 8);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');

  return (
    <svg className="sf-sparkline" viewBox={`0 0 ${width} ${height}`} width={width} height={height}>
      <polyline
        fill="none"
        stroke={color}
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        points={pts}
      />
    </svg>
  );
}

export function EmptyState({ message }) {
  return <div className="sf-empty">{message}</div>;
}

export function NoticeBanner({ tone = 'info', title, children, action }) {
  return (
    <div className={`sf-notice ${tone}`}>
      <div>
        {title && <strong>{title}</strong>}
        <div>{children}</div>
      </div>
      {action && <div>{action}</div>}
    </div>
  );
}

export function PageHeader({ title, subtitle, actions }) {
  return (
    <div className="sf-page-header">
      <div>
        <h1>{title}</h1>
        {subtitle && <p>{subtitle}</p>}
      </div>
      {actions && <div className="sf-page-actions">{actions}</div>}
    </div>
  );
}

export function TabBar({ tabs, activeTab, onChange, lang = 'ar' }) {
  return (
    <div className="sf-tabs" role="tablist">
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          aria-selected={activeTab === tab.id}
          className={`sf-tab-btn ${activeTab === tab.id ? 'active' : ''}`}
          onClick={() => onChange(tab.id)}
        >
          {lang === 'ar' ? tab.ar : tab.en}
        </button>
      ))}
    </div>
  );
}
