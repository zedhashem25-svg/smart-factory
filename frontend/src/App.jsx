import { useCallback, useEffect, useMemo, useState } from 'react';

const API = import.meta.env.VITE_API_URL || '';
const WS =
  import.meta.env.VITE_WS_URL ||
  `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}/ws`;

const NAV_ARCHITECTURE = [
  {
    id: 'm01',
    code: '01',
    title_ar: '01 – لوحة القيادة الصناعية الحية',
    title_en: '01 – Live Industrial Dashboard',
    icon: '📊',
    subs: [
      { id: 'overview', ar: 'نظرة عامة على المصنع', en: 'Factory Overview' },
      { id: 'floor-map', ar: 'خريطة صالة الإنتاج التفاعلية', en: 'Factory Floor Map' },
      { id: 'live-prod', ar: 'الأداء اللحظي للإنتاج و OEE', en: 'Production Performance' },
      { id: 'energy-ov', ar: 'ملخص الطاقة والأحمال', en: 'Energy Overview' },
      { id: 'active-alm', ar: 'الإنذارات النشطة', en: 'Active Alarms' },
    ],
  },
  {
    id: 'm02',
    code: '02',
    title_ar: '02 – الإنتاج والعمليات (MES)',
    title_en: '02 – Production & Operations',
    icon: '🏭',
    subs: [
      { id: 'lines', ar: 'خطوط الإنتاج', en: 'Production Lines' },
      { id: 'orders', ar: 'أوامر الشغل ومستهدفات الإنتاج', en: 'Production Orders & Targets' },
      { id: 'downtime', ar: 'تحليل التوقفات و OEE', en: 'Downtime Analysis & OEE' },
    ],
  },
  {
    id: 'm03',
    code: '03',
    title_ar: '03 – الماكينات والمعدات الصناعية',
    title_en: '03 – Machines & Equipment',
    icon: '⚙️',
    subs: [
      { id: 'registry', ar: 'سجل الماكينات', en: 'Machines Registry' },
      { id: 'profile', ar: 'ملف الماكينة والمراقبة الحية', en: 'Machine Profiles & Live Tags' },
      { id: 'mtbf', ar: 'الأداء والاعتمادية (MTBF/MTTR)', en: 'Performance & History' },
    ],
  },
  {
    id: 'm04',
    code: '04',
    title_ar: '04 – مركز التحكم الصناعي',
    title_en: '04 – Industrial Control Center',
    icon: '🎛️',
    subs: [
      { id: 'ctrl-ov', ar: 'حالة التحكم وحمايات الـ Interlock', en: 'Control & Safety Interlocks' },
      { id: 'plc-mqtt', ar: 'اتصالات PLC و Node-RED و MQTT', en: 'PLC, Node-RED & MQTT Status' },
      { id: 'cmd-hist', ar: 'أوامر المعايرة وسجل التدقيق', en: 'Commands & Control Logs' },
    ],
  },
  {
    id: 'm05',
    code: '05',
    title_ar: '05 – الطاقة والمرافق الكهربائية',
    title_en: '05 – Energy & Utilities',
    icon: '⚡',
    subs: [
      { id: 'elec-3ph', ar: 'المراقبة الكهربائية ثلاثية الأطوار', en: '3-Phase Electrical Monitoring' },
      { id: 'nrg-cost', ar: 'استهلاك وتكلفة الطاقة وكثافة SEC', en: 'Power Consumption & Efficiency' },
      { id: 'utilities', ar: 'المولدات والـ UPS والمحولات', en: 'Generators, UPS & Transformers' },
    ],
  },
  {
    id: 'm06',
    code: '06',
    title_ar: '06 – الصيانة والأصول (CMMS)',
    title_en: '06 – Maintenance & Assets',
    icon: '🔧',
    subs: [
      { id: 'cmms-wo', ar: 'أوامر شغل الصيانة الوقائية والعلاجية', en: 'CMMS Work Orders & PM' },
      { id: 'spares', ar: 'مخزون قطع الغيار الحرجة', en: 'Spare Parts Inventory' },
      { id: 'assets', ar: 'سجل الأصول الصناعية ودورة الحياة', en: 'Asset Registry & Lifecycle' },
    ],
  },
  {
    id: 'm07',
    code: '07',
    title_ar: '07 – الإنذارات والأحداث',
    title_en: '07 – Alarms & Events',
    icon: '🚨',
    subs: [
      { id: 'alm-active', ar: 'الإنذارات النشطة وسجل الأحداث', en: 'Active Alarms & Event Logs' },
      { id: 'alm-rules', ar: 'قواعد وحدود الإنذار القياسية', en: 'Alarm Rules & Thresholds' },
    ],
  },
  {
    id: 'm08',
    code: '08',
    title_ar: '08 – التحليلات والتقارير (BI)',
    title_en: '08 – Analytics & Reports',
    icon: '📈',
    subs: [
      { id: 'bi-comp', ar: 'تحليلات الأداء والتكلفة والمقارنات', en: 'Production, OEE & Cost Analytics' },
      { id: 'roi-sim', ar: 'حاسبة العائد الاستثماري للمصنع (ROI)', en: 'B2B Factory ROI Simulator' },
      { id: 'export-ctr', ar: 'مركز التصدير (Excel / CSV / PDF)', en: 'Export Center' },
    ],
  },
  {
    id: 'm09',
    code: '09',
    title_ar: '09 – المساعد الصناعي الذكي (AI)',
    title_en: '09 – AI Industrial Assistant',
    icon: '🤖',
    subs: [
      { id: 'ai-qa', ar: 'محلل المصنع الذكي والأسئلة الفورية', en: 'AI Analyst & Live Q&A' },
      { id: 'ai-anom', ar: 'اكتشاف الشذوذ والصيانة التنبؤية', en: 'Anomaly Detection & Predictive PM' },
    ],
  },
  {
    id: 'm10',
    code: '10',
    title_ar: '10 – التكاملات وأنظمة الـ ERP',
    title_en: '10 – Universal ERP Integrations',
    icon: '🔗',
    subs: [
      { id: 'erp-hub', ar: 'موصلات Odoo / SAP / Dynamics / ERPNext', en: 'Universal ERP Connectors' },
      { id: 'erp-logs', ar: 'خرائط الحقول وسجل المزامنة', en: 'Field Mapping & Sync Logs' },
    ],
  },
  {
    id: 'm11',
    code: '11',
    title_ar: '11 – الإدارة والإعدادات والأمان',
    title_en: '11 – Administration & Settings',
    icon: '🛡️',
    subs: [
      { id: 'multi-plant', ar: 'إدارة المصانع والمواقع المتعددة', en: 'Multi-Factory & Sites' },
      { id: 'rbac-audit', ar: 'المستخدمون والصلاحيات وسجل التدقيق', en: 'Users, RBAC & Audit Logs' },
      { id: 'backup-cfg', ar: 'النسخ الاحتياطي وطابور Store & Forward', en: 'Backup & Store-and-Forward' },
    ],
  },
];

const STATE_META = {
  RUNNING: { ar: 'شغالة (إنتاج)', en: 'RUNNING', cls: 'running', color: '#10b981' },
  IDLE: { ar: 'خاملة (سحب طاقة)', en: 'IDLE', cls: 'idle', color: '#f59e0b' },
  FAULT: { ar: 'عطل طارئ', en: 'FAULT', cls: 'fault', color: '#ef4444' },
  DISCONNECTED: { ar: 'غير متصلة (Offline)', en: 'OFFLINE', cls: 'offline', color: '#64748b' },
};

const DATA_QUALITY_META = {
  LIVE_VALID: { ar: 'بيانات حية موثقة', en: 'Live Verified', cls: 'dq-live' },
  STALE_DATA: { ar: 'بيانات متأخرة (Stale)', en: 'Stale Data', cls: 'dq-stale' },
  OFFLINE: { ar: 'غير متصل (Offline)', en: 'Offline', cls: 'dq-offline' },
  NOT_CONFIGURED: { ar: 'غير مهيأ (Not Configured)', en: 'Not Configured', cls: 'dq-unconf' },
};

function fmt(val, digits = 0) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'No Data';
  return Number(val).toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function RadialGauge({ value = 0, size = 56, stroke = 5.5, color = '#0ea5e9' }) {
  const pct = Math.min(Math.max(Number(value) || 0, 0), 100);
  const r = (size - stroke) / 2;
  const circ = 2 * Math.PI * r;
  const offset = circ - (pct / 100) * circ;
  return (
    <div className="radial-gauge" style={{ width: size, height: size }}>
      <svg width={size} height={size}>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgba(148,163,184,0.18)" strokeWidth={stroke} />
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
      </svg>
      <span className="radial-val">{Math.round(pct)}%</span>
    </div>
  );
}

function Sparkline({ data = [], color = '#10b981', height = 36 }) {
  if (!data || data.length < 2) return <span className="no-data-tag">No Trend Data</span>;
  const min = Math.min(...data);
  const max = Math.max(...data);
  const span = max - min || 1;
  const width = 145;
  const pts = data
    .map((v, i) => {
      const x = (i / (data.length - 1)) * width;
      const y = height - 4 - ((v - min) / span) * (height - 9);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  return (
    <svg className="sparkline" viewBox={`0 0 ${width} ${height}`} width={width} height={height}>
      <polyline fill="none" stroke={color} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" points={pts} />
    </svg>
  );
}

export default function App() {
  // Navigation, Theme, Language, Factory/Site Selectors
  const [activeModule, setActiveModule] = useState('m01');
  const [activeSub, setActiveSub] = useState('overview');
  const [expandedGroup, setExpandedGroup] = useState('m01');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [lang, setLang] = useState('ar');
  const [theme, setTheme] = useState('dark');
  const [selectedFactory, setSelectedFactory] = useState('f1');
  const [selectedSite, setSelectedSite] = useState('s1');
  const [selectedMachineId, setSelectedMachineId] = useState('M-001');
  const [clockNow, setClockNow] = useState(new Date());

  // Live Enterprise Data State
  const [suite, setSuite] = useState(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [lastPulse, setLastPulse] = useState(null);
  const [toast, setToast] = useState('');

  // Modals & Interactive Forms
  const [dtModalMachine, setDtModalMachine] = useState(null);
  const [dtReason, setDtReason] = useState('MOLD_CHANGE');
  const [dtMinutes, setDtMinutes] = useState(15);
  const [dtNote, setDtNote] = useState('');

  const [woModalMachine, setWoModalMachine] = useState(null);
  const [woForm, setWoForm] = useState({
    order_code: '',
    product_name: '',
    target_qty: 7500,
    ideal_cycle_ms: 4000,
    unit_value_egp: 3.8,
    downtime_hour_cost_egp: 6500,
  });

  // CMMS Form
  const [cmmsForm, setCmmsForm] = useState({
    machine_id: 'M-002',
    maintenance_type: 'PREVENTIVE',
    priority: 'HIGH',
    title_ar: '',
    assigned_tech: 'م. طارق حسن',
    estimated_cost_egp: 1500,
    spare_parts: 'SP-HYD-22',
  });

  // Control Center Command Form
  const [ctrlForm, setCtrlForm] = useState({
    machine_id: 'M-001',
    command_type: 'MES_SETPOINT_TARGET',
    target_parameter: 'IDEAL_CYCLE_TIME_MS',
    requested_value: '4000',
  });

  // Universal ERP Form
  const [erpForm, setErpForm] = useState({
    erp_type: 'Odoo',
    display_name: 'Odoo 18 Manufacturing MRP',
    protocol_type: 'JSON-RPC / REST API',
    endpoint_url: 'https://odoo.plant.local/jsonrpc',
    auth_mode: 'OAuth2 Bearer Token',
    sync_schedule: 'Every 15 Minutes',
  });

  // AI Assistant State
  const [aiQuestion, setAiQuestion] = useState('');
  const [aiChat, setAiChat] = useState([]);
  const [aiBusy, setAiBusy] = useState(false);

  // ROI Simulator State
  const [roiInputs, setRoiInputs] = useState({
    machines_count: 10,
    unplanned_downtime_hours_month: 35,
    downtime_hour_cost_egp: 6500,
    idle_power_kw: 30,
    idle_hours_month: 40,
    electricity_tariff_egp: 2.65,
    engineers_count: 3,
    engineer_monthly_salary_egp: 10000,
  });
  const [roiResult, setRoiResult] = useState(null);

  const isAr = lang === 'ar';
  const t = useCallback((arText, enText) => (lang === 'ar' ? arText : enText), [lang]);

  const notify = useCallback((msg) => {
    setToast(msg);
    setTimeout(() => setToast(''), 4200);
  }, []);

  const fetchSuite = useCallback(async () => {
    try {
      const res = await fetch(`${API}/api/v1/enterprise/suite`);
      if (res.ok) {
        const json = await res.json();
        setSuite(json);
      }
    } catch {
      setWsConnected(false);
    }
  }, []);

  const fetchRoi = useCallback(async (inputs) => {
    try {
      const res = await fetch(`${API}/api/v1/roi/calculate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(inputs),
      });
      if (res.ok) setRoiResult(await res.json());
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    fetchSuite();
    fetchRoi(roiInputs);
    const poll = setInterval(fetchSuite, 4000);
    const clk = setInterval(() => setClockNow(new Date()), 1000);
    return () => {
      clearInterval(poll);
      clearInterval(clk);
    };
  }, [fetchSuite]);

  useEffect(() => {
    const socket = new WebSocket(WS);
    socket.onopen = () => setWsConnected(true);
    socket.onclose = () => setWsConnected(false);
    socket.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'telemetry') {
          setLastPulse(new Date());
          fetchSuite();
        }
      } catch {
        // ignore
      }
    };
    return () => socket.close();
  }, [fetchSuite]);

  const machines = suite?.machines || [];
  const oee = suite?.oee || {};
  const fin = suite?.financial_kpis || {};
  const health = suite?.health || {};
  const elec = suite?.electrical_summary || {};
  const cmms = suite?.cmms || { work_orders: [], spare_parts: [], summary: {} };
  const assets = suite?.assets || [];
  const alarmsCenter = suite?.alarms_center || { active_alarms: [], alarm_rules: [], downtime_pareto: [], downtime_events: [], event_logs: [] };
  const controlCenter = suite?.control_center || { command_logs: [] };
  const integrations = suite?.integrations || { erp_connectors: [], sync_logs: [] };
  const aiData = suite?.ai_assistant || { anomalies: [], recommendations: [] };

  const activeAlarms = alarmsCenter.active_alarms || [];
  const unackedAlarms = useMemo(() => activeAlarms.filter((a) => !a.acknowledged), [activeAlarms]);
  const selectedMachine = useMemo(
    () => machines.find((m) => m.machine_id === selectedMachineId) || machines[0] || null,
    [machines, selectedMachineId]
  );

  const currentNav = NAV_ARCHITECTURE.find((m) => m.id === activeModule) || NAV_ARCHITECTURE[0];

  const handleSelectModule = (modId, subId) => {
    setActiveModule(modId);
    setExpandedGroup(modId);
    const targetMod = NAV_ARCHITECTURE.find((m) => m.id === modId);
    setActiveSub(subId || targetMod?.subs?.[0]?.id || 'overview');
  };

  const openMachineProfile = (machineId) => {
    setSelectedMachineId(machineId);
    handleSelectModule('m03', 'profile');
  };

  const handleAckAlert = async (alertId) => {
    await fetch(`${API}/api/v1/alerts/${encodeURIComponent(alertId)}/ack`, { method: 'POST' });
    notify(t('تم تأكيد استلام الإنذار وتوثيقه', 'Alarm acknowledged and logged'));
    fetchSuite();
  };

  const handleDowntimeSubmit = async (e) => {
    e.preventDefault();
    if (!dtModalMachine) return;
    const res = await fetch(`${API}/api/v1/downtime/annotate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-API-Key': 'sf-operator-lab-key' },
      body: JSON.stringify({
        machine_id: dtModalMachine.machine_id,
        reason_code: dtReason,
        duration_min: Number(dtMinutes) || 15,
        note: dtNote,
      }),
    });
    if (res.ok) {
      notify(t(`تم توثيق التوقف للماكينة ${dtModalMachine.machine_id}`, `Downtime logged for ${dtModalMachine.machine_id}`));
      setDtModalMachine(null);
      setDtNote('');
      fetchSuite();
    }
  };

  const handleWorkOrderSubmit = async (e) => {
    e.preventDefault();
    if (!woModalMachine) return;
    const res = await fetch(`${API}/api/v1/work-orders/${encodeURIComponent(woModalMachine.machine_id)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', 'X-API-Key': 'sf-eng-lab-key' },
      body: JSON.stringify({
        order_code: woForm.order_code,
        product_name: woForm.product_name,
        target_qty: Number(woForm.target_qty) || 7000,
        ideal_cycle_ms: Number(woForm.ideal_cycle_ms) || 4000,
        unit_value_egp: Number(woForm.unit_value_egp) || 3.5,
        downtime_hour_cost_egp: Number(woForm.downtime_hour_cost_egp) || 6500,
      }),
    });
    if (res.ok) {
      notify(t(`تم تحديث أمر الشغل للماكينة ${woModalMachine.machine_id}`, `Work order updated for ${woModalMachine.machine_id}`));
      setWoModalMachine(null);
      fetchSuite();
    }
  };

  const handleCreateCmms = async (e) => {
    e.preventDefault();
    if (!cmmsForm.title_ar.trim()) return;
    const res = await fetch(`${API}/api/v1/cmms/work-orders`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-API-Key': 'sf-maint-lab-key' },
      body: JSON.stringify({
        ...cmmsForm,
        estimated_cost_egp: Number(cmmsForm.estimated_cost_egp) || 1200,
      }),
    });
    if (res.ok) {
      notify(t('تم إنشاء أمر شغل الصيانة في نظام CMMS', 'CMMS maintenance work order created'));
      setCmmsForm({ ...cmmsForm, title_ar: '' });
      fetchSuite();
    }
  };

  const handleCmmsStatus = async (id, status) => {
    const res = await fetch(`${API}/api/v1/cmms/work-orders/${id}/status`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', 'X-API-Key': 'sf-maint-lab-key' },
      body: JSON.stringify({ status }),
    });
    if (res.ok) {
      notify(t(`تم تحديث حالة أمر الصيانة إلى ${status}`, `CMMS order updated to ${status}`));
      fetchSuite();
    }
  };

  const handleControlCommand = async (e) => {
    e.preventDefault();
    const res = await fetch(`${API}/api/v1/control/command`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-API-Key': 'sf-eng-lab-key' },
      body: JSON.stringify(ctrlForm),
    });
    if (res.ok) {
      const body = await res.json();
      notify(`${body.command.status}: ${body.command.interlock_check}`);
      fetchSuite();
    }
  };

  const handleRegisterErp = async (e) => {
    e.preventDefault();
    const res = await fetch(`${API}/api/v1/integrations/erp`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-API-Key': 'sf-eng-lab-key' },
      body: JSON.stringify(erpForm),
    });
    if (res.ok) {
      notify(t(`تم حفظ وتفعيل موصل ${erpForm.erp_type} بنجاح`, `${erpForm.erp_type} connector configured`));
      fetchSuite();
    }
  };

  const handleTriggerErpSync = async (connId) => {
    const res = await fetch(`${API}/api/v1/integrations/erp/${encodeURIComponent(connId)}/sync`, {
      method: 'POST',
      headers: { 'X-API-Key': 'sf-eng-lab-key' },
    });
    if (res.ok) {
      const body = await res.json();
      notify(`${body.sync_log.status}: ${body.sync_log.detail}`);
      fetchSuite();
    }
  };

  const handleAskAi = async (qText) => {
    const query = (qText || aiQuestion).trim();
    if (!query) return;
    setAiBusy(true);
    try {
      const res = await fetch(`${API}/api/v1/ai/ask`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: query }),
      });
      if (res.ok) {
        const ans = await res.json();
        setAiChat((prev) => [ans, ...prev]);
        setAiQuestion('');
      }
    } finally {
      setAiBusy(false);
    }
  };

  const mqttOk = health.mqtt === 'connected';
  const dbOk = health.database === 'up';
  const plcLiveCount = machines.filter((m) => m.data_quality === 'LIVE_VALID').length;

  return (
    <div
      className={`enterprise-shell theme-${theme} ${sidebarCollapsed ? 'sidebar-collapsed' : ''}`}
      dir={isAr ? 'rtl' : 'ltr'}
    >
      {toast && <div className="toast- banner-toast">{toast}</div>}

      {/* ======================= 1. FIXED SIDEBAR NAVIGATION ======================= */}
      <aside className="ent-sidebar">
        <div className="sb-brand">
          <div className="sb-logo">SF</div>
          {!sidebarCollapsed && (
            <div className="sb-brand-meta">
              <strong>MINJ INDUSTRIAL SUITE</strong>
              <small>{t('منصة المصانع الذكية v2.0', 'Smart Factory Platform v2.0')}</small>
            </div>
          )}
          <button
            type="button"
            className="sb-collapse-btn"
            onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
            title={t('طي / توسيع القائمة', 'Collapse / Expand Sidebar')}
          >
            {sidebarCollapsed ? '⇔' : '⇤'}
          </button>
        </div>

        <div className="sb-scroll">
          {NAV_ARCHITECTURE.map((mod) => {
            const isCurrent = activeModule === mod.id;
            const isExpanded = expandedGroup === mod.id;
            const alarmBadge = mod.id === 'm07' || mod.id === 'm01' ? unackedAlarms.length : 0;
            return (
              <div key={mod.id} className={`sb-group ${isCurrent ? 'is-current' : ''}`}>
                <button
                  type="button"
                  className={`sb-item ${isCurrent ? 'active' : ''}`}
                  onClick={() => {
                    if (activeModule === mod.id) {
                      setExpandedGroup(isExpanded ? '' : mod.id);
                    } else {
                      handleSelectModule(mod.id, mod.subs[0]?.id);
                    }
                  }}
                >
                  <span className="sb-icon">{mod.icon}</span>
                  {!sidebarCollapsed && (
                    <>
                      <span className="sb-title">{isAr ? mod.title_ar : mod.title_en}</span>
                      {alarmBadge > 0 && <span className="sb-badge">{alarmBadge}</span>}
                      <span className="sb-chevron">{isExpanded ? '▾' : '▸'}</span>
                    </>
                  )}
                </button>

                {!sidebarCollapsed && isExpanded && (
                  <div className="sb-sublist">
                    {mod.subs.map((sub) => (
                      <button
                        key={sub.id}
                        type="button"
                        className={`sb-subitem ${isCurrent && activeSub === sub.id ? 'sub-active' : ''}`}
                        onClick={() => handleSelectModule(mod.id, sub.id)}
                      >
                        {isAr ? sub.ar : sub.en}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {!sidebarCollapsed && (
          <div className="sb-footer">
            <div className="sb-safety-tag">
              <span>🔒 {t('حماية OT:', 'OT Safety:')}</span>
              <b>Strict Read-Only PLC</b>
            </div>
            <small>PostgreSQL + VictoriaMetrics + MQTTS 8883</small>
          </div>
        )}
      </aside>

      {/* ======================= 2. TOP HEADER & 3. MAIN CONTENT AREA ======================= */}
      <div className="ent-main-col">
        {/* TOP HEADER (Clean Single-Row Enterprise Bar) */}
        <header className="ent-topbar">
          <div className="tb-selectors">
            <div className="tb-select-group">
              <label>{t('المصنع:', 'Factory:')}</label>
              <select value={selectedFactory} onChange={(e) => setSelectedFactory(e.target.value)}>
                {(suite?.factories || []).map((f) => (
                  <option key={f.factory_id} value={f.factory_id}>
                    {isAr ? f.factory_name_ar : f.factory_name_en}
                  </option>
                ))}
              </select>
            </div>

            <div className="tb-select-group">
              <label>{t('الموقع:', 'Site:')}</label>
              <select value={selectedSite} onChange={(e) => setSelectedSite(e.target.value)}>
                {(suite?.factories || [])
                  .filter((f) => f.factory_id === selectedFactory)
                  .map((s) => (
                    <option key={s.site_id} value={s.site_id}>
                      {isAr ? s.site_name_ar : s.site_name_en}
                    </option>
                  ))}
              </select>
            </div>
          </div>

          <div className="tb-status-Cluster">
            <div className={`status-chip ${dbOk ? 'ok' : 'err'}`} title="PostgreSQL & FastAPI Backend">
              <span className="dot" />
              <span>{t('النظام', 'System')}</span>
              <b dir="ltr">{dbOk ? 'ONLINE' : 'DEGRADED'}</b>
            </div>

            <div className={`status-chip ${mqttOk ? 'ok' : 'err'}`} title="Eclipse Mosquitto TLS Port 8883">
              <span className="dot" />
              <span dir="ltr">MQTT TLS</span>
              <b dir="ltr">{mqttOk ? '8883 OK' : 'OFFLINE'}</b>
            </div>

            <div
              className={`status-chip ${plcLiveCount > 0 ? 'ok' : 'warn'}`}
              title="Node-RED S7 & Modbus PLC Acquisition"
            >
              <span className="dot" />
              <span dir="ltr">PLC</span>
              <b dir="ltr">
                {plcLiveCount}/{machines.length || 5} LIVE
              </b>
            </div>

            <button
              type="button"
              className={`alarm-counter-btn ${unackedAlarms.length > 0 ? 'has-alarms' : ''}`}
              onClick={() => handleSelectModule('m07', 'alm-active')}
            >
              <span>🚨 {t('الإنذارات', 'Alarms')}</span>
              <b dir="ltr">{fmt(unackedAlarms.length, 0)}</b>
            </button>
          </div>

          <div className="tb-controls">
            <div className="tb-clock" dir="ltr">
              <strong>{clockNow.toLocaleTimeString('en-GB')}</strong>
              <small>{clockNow.toLocaleDateString('en-GB')}</small>
            </div>

            <button
              type="button"
              className="icon-toggle-btn"
              onClick={() => setLang(isAr ? 'en' : 'ar')}
              title="Switch Language (AR / EN)"
            >
              {isAr ? 'EN' : 'عربي'}
            </button>

            <button
              type="button"
              className="icon-toggle-btn"
              onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
              title="Toggle Dark / Light Theme"
            >
              {theme === 'dark' ? '☀️ Light' : '🌙 Dark'}
            </button>

            <div className="user-pill" dir="ltr">
              <span className="user-avatar">AD</span>
              <div>
                <strong>admin-01</strong>
                <small>Admin</small>
              </div>
            </div>
          </div>
        </header>

        {/* Independent Module Breadcrumb & Action Bar */}
        <div className="module-Subheader">
          <div>
            <span className="mod-code-tag">MODULE {currentNav.code}</span>
            <h1>{isAr ? currentNav.title_ar : currentNav.title_en}</h1>
          </div>
          <div className="mod-sub-pills">
            {currentNav.subs.map((s) => (
              <button
                key={s.id}
                type="button"
                className={`sub-tab-pill ${activeSub === s.id ? 'active' : ''}`}
                onClick={() => setActiveSub(s.id)}
              >
                {isAr ? s.ar : s.en}
              </button>
            ))}
          </div>
        </div>

        {/* Non-configured factory notice if f2 is selected */}
        {selectedFactory !== 'f1' && (
          <div className="unconfigured-banner">
            ⚠️{' '}
            {t(
              'المصنع المختار (f2 - العاشر من رمضان) مسجل في الهيكل المتعدد ولكنه في حالة «غير مهيأ / Not Configured» ولم يتم ربط بوابات PLC به بعد. البيانات الحية التالية واردة من مصنع السادس من أكتوبر (f1).',
              'Selected factory (f2) is registered in Multi-Factory hierarchy but is currently Not Configured with live PLC gateways. Showing live telemetry from Plant f1.'
            )}
          </div>
        )}

        {/* ======================= 3. INDEPENDENT MAIN CONTENT AREA ======================= */}
        <main className="ent-content-area">
          {/* ================================================================================
              MODULE 01: LIVE INDUSTRIAL DASHBOARD (Appears ONLY when activeModule === 'm01')
             ================================================================================ */}
          {activeModule === 'm01' && (
            <div className="module-page">
              {/* Factory Overview KPIs */}
              <div className="kpi-grid-6">
                <div className="ent-kpi cyan">
                  <span>{t('إجمالي الماكينات / الشغالة', 'Total / Running Machines')}</span>
                  <strong dir="ltr">
                    {fmt(oee.running, 0)} / {fmt(oee.machines, 0)}
                  </strong>
                  <div className="kpi-pills-row">
                    <span className="mini-tag ok">{t('شغالة', 'Run')}: {fmt(oee.running, 0)}</span>
                    <span className="mini-tag warn">{t('خاملة', 'Idle')}: {fmt(oee.idle, 0)}</span>
                    <span className="mini-tag err">{t('عطل', 'Fault')}: {fmt(oee.faults, 0)}</span>
                  </div>
                </div>

                <div className="ent-kpi green">
                  <span>{t('كفاءة المعدات الشاملة (OEE)', 'Overall OEE (A×P×Q)')}</span>
                  <strong dir="ltr">{fmt(oee.oee_estimate, 1)}%</strong>
                  <div className="kpi-pills-row" dir="ltr">
                    <span className="mini-tag">A: {fmt(oee.availability_pct, 0)}%</span>
                    <span className="mini-tag">P: {fmt(oee.performance_pct, 0)}%</span>
                    <span className="mini-tag">Q: {fmt(oee.quality_pct, 1)}%</span>
                  </div>
                </div>

                <div className="ent-kpi blue">
                  <span>{t('الإنتاج الفعلي مقابل المستهدف', 'Actual vs Target Production')}</span>
                  <strong dir="ltr">{fmt(fin.overall_order_completion_pct, 1)}%</strong>
                  <small>
                    <b dir="ltr">{fmt(fin.total_good_qty, 0)} / {fmt(fin.total_target_qty, 0)}</b> {t('قطعة جيدة', 'good pcs')}
                  </small>
                </div>

                <div className="ent-kpi amber">
                  <span>{t('الحمل الكهربائي والاستهلاك', 'Current Power & Energy')}</span>
                  <strong dir="ltr">{fmt(oee.power_kw, 1)} kW</strong>
                  <small>
                    <b dir="ltr">{fmt(fin.total_energy_kwh, 1)} kWh</b> ({fmt(fin.total_energy_cost_egp, 0)} {t('ج.م', 'EGP')})
                  </small>
                </div>

                <div className="ent-kpi crimson">
                  <span>{t('خسائر التوقف والبطء بالوردية', 'Shift Downtime & Speed Loss')}</span>
                  <strong>
                    <span dir="ltr">{fmt(fin.total_shift_loss_egp, 0)}</span> {t('ج.م', 'EGP')}
                  </strong>
                  <small>
                    {t('فاقد البطء:', 'Speed loss:')} <b dir="ltr">{fmt(fin.speed_loss_parts, 0)}</b> {t('قطعة', 'pcs')}
                  </small>
                </div>

                <div className="ent-kpi purple">
                  <span>{t('الإنذارات النشطة وقراءات القاعدة', 'Active Alarms & DB Samples')}</span>
                  <strong>
                    <span dir="ltr">{fmt(unackedAlarms.length, 0)}</span> {t('إنذار نشط', 'Active Alarms')}
                  </strong>
                  <small>
                    PostgreSQL: <b dir="ltr">{fmt(oee.samples, 0)}</b> {t('قراءة حية', 'live rows')}
                  </small>
                </div>
              </div>

              {/* Interactive Factory Floor Map Section (Clean HTML/CSS Grid Topology — Zero SVG Overlap) */}
              {(activeSub === 'floor-map' || activeSub === 'overview') && (
                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>
                        🗺️ {t('خريطة صالة الإنتاج التفاعلية — خط الإنتاج الرئيسي L1', 'Interactive Factory Floor Map — Main Production Line L1')}
                      </h2>
                      <p>
                        {t(
                          'تخطيط هندسي حي لماكينات الخط L1؛ انقر على أي محطة لفتح ملف الماكينة الكامل (Machine Profile) وتفاصيل الـ PLC.',
                          'Live physical layout of Line L1 stations; click any station to open its full Machine Profile and PLC tags.'
                        )}
                      </p>
                    </div>
                    <span className="dq-badge dq-live" dir="ltr">
                      {wsConnected ? '● WebSocket Real-Time' : '● Polling Sync'}
                    </span>
                  </div>

                  <div className="floor-topology-wrapper">
                    <div className="floor-zone-bar">
                      <span>🏭 {t('صالة الإنتاج الرئيسية — خط التشكيل والحقن والتعبئة L1 (شبكة OT معزولة MQTTS 8883)', 'MAIN SHOP FLOOR — LINE L1 (ISOLATED OT NETWORK MQTTS 8883)')}</span>
                      <span dir="ltr">Modbus TCP FC03 &amp; Siemens S7 DB100 Read-Only</span>
                    </div>

                    <div className="floor-stations-grid">
                      {machines.map((m, idx) => {
                        const st = STATE_META[m.state_desc] || STATE_META.IDLE;
                        const hasAlarm = m.state_desc === 'FAULT' || m.temp_c >= 63.0 || m.slowdown_pct >= 10;
                        return (
                          <div
                            key={m.machine_id}
                            className={`floor-station-node ${st.cls}`}
                            onClick={() => openMachineProfile(m.machine_id)}
                          >
                            <div className="fsn-top">
                              <span className="fsn-step">0{idx + 1}</span>
                              <strong className="fsn-id" dir="ltr">{m.machine_id}</strong>
                              <span className={`st-badge ${st.cls}`}>{isAr ? st.ar : st.en}</span>
                              {hasAlarm && <span className="fsn-alarm-icon" title="Active Alert">🚨</span>}
                            </div>

                            <div className="fsn-title">
                              {isAr ? m.profile?.machine_name_ar : m.profile?.machine_name_en}
                            </div>
                            <div className="fsn-zone">{m.profile?.zone_ar}</div>

                            <div className="fsn-metrics" dir="ltr">
                              <div>
                                <span>⚡ Power</span>
                                <b>{fmt(m.power_kw, 1)} kW</b>
                              </div>
                              <div>
                                <span>🌡 Temp</span>
                                <b className={m.temp_c >= 63 ? 'txt-warn' : ''}>{fmt(m.temp_c, 1)} °C</b>
                              </div>
                              <div>
                                <span>⏱ Cycle</span>
                                <b>{fmt(m.cycle_time_ms, 0)} ms</b>
                              </div>
                              <div>
                                <span>📊 OEE</span>
                                <b className="txt-ok">{fmt(m.machine_oee_pct, 1)}%</b>
                              </div>
                            </div>

                            <div className="fsn-footer">
                              <span>{t('الإنتاج الجيد:', 'Good Qty:')} <b dir="ltr">{fmt(m.good_count, 0)}</b></span>
                              <span className="fsn-open-link">{t('ملف الماكينة ↗', 'Open Profile ↗')}</span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </section>
              )}

              {/* Live Machine Monitoring Grid */}
              <section className="ent-card">
                <div className="card-header">
                  <div>
                    <h2>{t('المراقبة اللحظية للماكينات وجودة البيانات', 'Live Machine Monitoring & Data Quality')}</h2>
                    <p>
                      {t(
                        'جميع القراءات مسحوبة مباشرة من Node-RED → Mosquitto TLS → PostgreSQL بدون أي بيانات وهمية.',
                        'All telemetry streamed live from Node-RED → Mosquitto TLS → PostgreSQL.'
                      )}
                    </p>
                  </div>
                </div>

                <div className="machines-cards-grid">
                  {machines.map((m) => {
                    const st = STATE_META[m.state_desc] || STATE_META.IDLE;
                    const dq = DATA_QUALITY_META[m.data_quality] || DATA_QUALITY_META.LIVE_VALID;
                    const isOffline = m.data_quality === 'OFFLINE';
                    return (
                      <article key={m.machine_id} className={`ent-machine-card ${st.cls}`}>
                        <div className="emc-head">
                          <div>
                            <div className="emc-tags">
                              <span className="code-badge">{m.machine_id}</span>
                              <span className={`st-badge ${st.cls}`}>{isAr ? st.ar : st.en}</span>
                              <span className={`dq-badge ${dq.cls}`}>{isAr ? dq.ar : dq.en}</span>
                            </div>
                            <h3>{isAr ? m.profile?.machine_name_ar : m.profile?.machine_name_en}</h3>
                            <small className="proto-sub">{m.profile?.protocol}</small>
                          </div>
                          <RadialGauge value={m.machine_oee_pct} color={st.color} />
                        </div>

                        <div className="emc-wo-bar">
                          <div className="emc-wo-top">
                            <span>
                              <b dir="ltr">{m.order_code}</b> — {m.product_name}
                            </span>
                            <strong dir="ltr">{fmt(m.completion_pct, 1)}%</strong>
                          </div>
                          <div className="p-bar">
                            <div className="p-fill" style={{ width: `${Math.min(m.completion_pct, 100)}%` }} />
                          </div>
                          <div className="emc-wo-foot">
                            <span>
                              {t('الجيد:', 'Good:')} <b dir="ltr">{fmt(m.good_count, 0)} / {fmt(m.target_qty, 0)}</b>
                            </span>
                            <span>
                              {t('التالف:', 'Scrap:')} <b className="txt-danger" dir="ltr">{fmt(m.reject_count, 0)}</b>
                            </span>
                            <span>
                              {t('المتبقي:', 'ETA:')} <b dir="ltr">~{fmt(m.eta_minutes, 0)} min</b>
                            </span>
                          </div>
                        </div>

                        <div className="emc-metrics-4">
                          <div className="m-cell">
                            <span>{t('زمن الدورة', 'Cycle Time')}</span>
                            <strong dir="ltr">{isOffline ? 'Offline' : `${fmt(m.cycle_time_ms, 0)} ms`}</strong>
                            <small dir="ltr">
                              {m.slowdown_pct > 5 ? `⚠ +${m.slowdown_pct}% (Ideal ${m.ideal_cycle_ms} ms)` : `Ideal: ${m.ideal_cycle_ms} ms`}
                            </small>
                          </div>
                          <div className="m-cell">
                            <span>{t('القدرة الفعالة', 'Active Power')}</span>
                            <strong dir="ltr">{isOffline ? 'Offline' : `${fmt(m.power_kw, 2)} kW`}</strong>
                            <small dir="ltr">{isOffline ? 'No Data' : `${fmt(m.current_a, 1)} A · ${fmt(m.voltage_v, 0)} V`}</small>
                          </div>
                          <div className="m-cell">
                            <span>{t('درجة الحرارة', 'Temperature')}</span>
                            <strong className={m.temp_c >= 63 ? 'txt-warn' : ''} dir="ltr">
                              {isOffline ? 'Offline' : `${fmt(m.temp_c, 1)} °C`}
                            </strong>
                            <small dir="ltr">Max: {fmt(m.history_stats?.max_temp_c, 1)} °C</small>
                          </div>
                          <div className="m-cell">
                            <span>{t('الضغط (Pressure)', 'Pressure')}</span>
                            <strong className="txt-muted" dir="ltr">Not Configured</strong>
                            <small>{t('حساس غير مهيأ', 'No Sensor')}</small>
                          </div>
                        </div>

                        <div className="emc-foot">
                          <div className="emc-spark-col">
                            <small>
                              {t('اتجاه القدرة (kW)', 'Power Trend')} · {t('منذ', 'Age:')} {m.data_age_sec}s
                            </small>
                            <Sparkline data={m.sparkline_power} color={st.color} />
                          </div>
                          <div className="emc-actions">
                            <button type="button" className="btn-ghost" onClick={() => openMachineProfile(m.machine_id)}>
                              {t('ملف الماكينة', 'Profile')}
                            </button>
                            <button
                              type="button"
                              className="btn-primary-sm"
                              onClick={() => setDtModalMachine(m)}
                            >
                              {t('تسجيل توقف', 'Log Stop')}
                            </button>
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
              </section>
            </div>
          )}

          {/* ================================================================================
              MODULE 02: PRODUCTION & OPERATIONS (MES)
             ================================================================================ */}
          {activeModule === 'm02' && (
            <div className="module-page">
              <section className="ent-card">
                <div className="card-header">
                  <div>
                    <h2>{t('خطوط الإنتاج وحالة التشغيل (Production Lines Monitoring)', 'Production Lines Monitoring')}</h2>
                    <p>{t('متابعة خطوط الإنتاج النشطة وغير المهيأة في المصنع.', 'Active and unconfigured production lines across the plant.')}</p>
                  </div>
                </div>
                <div className="grid-2col">
                  {(suite?.production_lines || []).map((ln) => (
                    <div key={ln.line_id} className="sub-card">
                      <div className="row-between">
                        <strong>{isAr ? ln.line_name_ar : ln.line_name_en}</strong>
                        <span className={`dq-badge ${ln.status === 'ACTIVE_LIVE' ? 'dq-live' : 'dq-unconf'}`}>
                          {ln.status}
                        </span>
                      </div>
                      <p className="muted-p">
                        {t('المشرف:', 'Supervisor:')} {ln.supervisor} · {t('الماكينات:', 'Machines:')}{' '}
                        {ln.machines.length > 0 ? ln.machines.join(', ') : 'Not Configured'}
                      </p>
                      {ln.status === 'ACTIVE_LIVE' ? (
                        <div className="kpi-grid-3">
                          <div className="mini-stat">
                            <span>OEE الخط</span>
                            <strong>{fmt(oee.oee_estimate, 1, lang)}%</strong>
                          </div>
                          <div className="mini-stat">
                            <span>الإنتاج الفعلي / المستهدف</span>
                            <strong>
                              {fmt(fin.total_good_qty, 0, lang)} / {fmt(fin.total_target_qty, 0, lang)}
                            </strong>
                          </div>
                          <div className="mini-stat">
                            <span>التوقفات المسجلة</span>
                            <strong className="txt-danger">{fmt(fin.downtime_minutes, 0, lang)} min</strong>
                          </div>
                        </div>
                      ) : (
                        <div className="unconf-box">
                          {t('هذا الخط لم يتم ربط حساسات أو PLC به بعد (Not Configured).', 'No PLC or sensors configured for this line yet.')}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </section>

              <section className="ent-card">
                <div className="card-header">
                  <div>
                    <h2>{t('إدارة أوامر الشغل ومستهدفات الإنتاج (Production Orders & Targets)', 'Production Orders & Targets')}</h2>
                    <p>{t('ربط الإنتاج اللحظي بأوامر الشغل وحساب الوقت المتبقي (ETA) وفاقد السرعة.', 'Live work order execution, ETA, and cycle speed loss.')}</p>
                  </div>
                </div>
                <div className="table-scroll">
                  <table className="ent-table">
                    <thead>
                      <tr>
                        <th>{t('الماكينة', 'Machine')}</th>
                        <th>{t('رقم أمر الشغل', 'Order Code')}</th>
                        <th>{t('المنتج', 'Product')}</th>
                        <th>{t('المستهدف', 'Target')}</th>
                        <th>{t('الإنتاج الجيد', 'Actual Good')}</th>
                        <th>{t('التالف', 'Scrap')}</th>
                        <th>{t('نسبة الإنجاز', 'Achievement')}</th>
                        <th>{t('زمن الدورة (فعلي/قياسي)', 'Cycle (Act/Ideal)')}</th>
                        <th>{t('فاقد البطء', 'Speed Loss')}</th>
                        <th>{t('إجراء', 'Action')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {machines.map((m) => (
                        <tr key={m.machine_id}>
                          <td>
                            <span className="code-badge">{m.machine_id}</span>
                          </td>
                          <td>
                            <code>{m.order_code}</code>
                          </td>
                          <td>{m.product_name}</td>
                          <td>{fmt(m.target_qty, 0, lang)}</td>
                          <td className="txt-ok">
                            <b>{fmt(m.good_count, 0, lang)}</b>
                          </td>
                          <td className="txt-danger">{fmt(m.reject_count, 0, lang)}</td>
                          <td>{fmt(m.completion_pct, 1, lang)}%</td>
                          <td>
                            {fmt(m.cycle_time_ms, 0, lang)} / {fmt(m.ideal_cycle_ms, 0, lang)} ms
                          </td>
                          <td className={m.lost_parts_speed > 0 ? 'txt-warn' : ''}>
                            {fmt(m.lost_parts_speed, 0, lang)} pcs ({fmt(m.speed_loss_egp, 0, lang)} EGP)
                          </td>
                          <td>
                            <button
                              type="button"
                              className="btn-ghost"
                              onClick={() => {
                                setWoModalMachine(m);
                                setWoForm({
                                  order_code: m.order_code,
                                  product_name: m.product_name,
                                  target_qty: m.target_qty,
                                  ideal_cycle_ms: m.ideal_cycle_ms,
                                  unit_value_egp: m.unit_value_egp,
                                  downtime_hour_cost_egp: m.downtime_hour_cost_egp,
                                });
                              }}
                            >
                              ⚙ {t('تعديل الأمر', 'Edit Target')}
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          )}

          {/* ================================================================================
              MODULE 03: MACHINES & INDUSTRIAL EQUIPMENT
             ================================================================================ */}
          {activeModule === 'm03' && (
            <div className="module-page">
              <div className="machine-selector-bar">
                <span>{t('اختر الماكينة لعرض ملفها الكامل (Machine Profile):', 'Select Machine Profile:')}</span>
                {machines.map((m) => (
                  <button
                    key={m.machine_id}
                    type="button"
                    className={`sub-tab-pill ${selectedMachine?.machine_id === m.machine_id ? 'active' : ''}`}
                    onClick={() => setSelectedMachineId(m.machine_id)}
                  >
                    {m.machine_id} — {isAr ? m.profile?.machine_name_ar.slice(0, 20) : m.profile?.machine_name_en.slice(0, 20)}
                  </button>
                ))}
              </div>

              {selectedMachine && (
                <div className="grid-2col">
                  <section className="ent-card">
                    <div className="card-header">
                      <div>
                        <h2>
                          {selectedMachine.machine_id}:{' '}
                          {isAr ? selectedMachine.profile?.machine_name_ar : selectedMachine.profile?.machine_name_en}
                        </h2>
                        <p>{selectedMachine.profile?.manufacturer} · {selectedMachine.profile?.model}</p>
                      </div>
                      <span className={`dq-badge ${DATA_QUALITY_META[selectedMachine.data_quality]?.cls}`}>
                        {selectedMachine.data_quality}
                      </span>
                    </div>

                    <div className="kv-list">
                      <div><span>Machine ID:</span><b>{selectedMachine.machine_id}</b></div>
                      <div><span>Serial Number:</span><b>{selectedMachine.profile?.serial_number}</b></div>
                      <div><span>Machine Type:</span><b>{selectedMachine.profile?.machine_type}</b></div>
                      <div><span>Installation Date:</span><b>{selectedMachine.profile?.installation_date}</b></div>
                      <div><span>PLC Controller:</span><b>{selectedMachine.profile?.plc_vendor}</b></div>
                      <div><span>PLC Network Address:</span><code>{selectedMachine.profile?.plc_address}</code></div>
                      <div><span>Industrial Protocol:</span><b>{selectedMachine.profile?.protocol}</b></div>
                      <div><span>MQTT Topic:</span><code>{selectedMachine.profile?.mqtt_topic}</code></div>
                      <div><span>Node-RED Mapping:</span><code>{selectedMachine.profile?.nodered_mapping}</code></div>
                      <div><span>Control Mode:</span><b className="txt-ok">{selectedMachine.profile?.control_mode}</b></div>
                    </div>
                  </section>

                  <section className="ent-card">
                    <div className="card-header">
                      <div>
                        <h2>{t('المتغيرات الحية والأداء والاعتمادية (Live Tags & MTBF/MTTR)', 'Live Tags & MTBF/MTTR Performance')}</h2>
                        <p>{t('المتغيرات المتاحة فعلياً من الـ PLC والمتغيرات غير المهيأة.', 'Configured PLC tags vs unconfigured sensors.')}</p>
                      </div>
                    </div>

                    <div className="kpi-grid-3">
                      <div className="mini-stat">
                        <span>OEE ({selectedMachine.machine_id})</span>
                        <strong>{fmt(selectedMachine.machine_oee_pct, 1, lang)}%</strong>
                      </div>
                      <div className="mini-stat">
                        <span>MTBF (متوسط الزمن بين الأعطال)</span>
                        <strong>{fmt(selectedMachine.history_stats?.mtbf_hours, 1, lang)} hr</strong>
                      </div>
                      <div className="mini-stat">
                        <span>MTTR (متوسط زمن الإصلاح)</span>
                        <strong>{fmt(selectedMachine.history_stats?.mttr_minutes, 1, lang)} min</strong>
                      </div>
                    </div>

                    <h4 className="sec-h4">{t('المتغيرات المتصلة فعلياً (Configured Live Tags)', 'Configured Live Tags')}</h4>
                    <div className="tags-grid">
                      {(selectedMachine.profile?.available_tags || []).map((tg) => (
                        <div key={tg.key} className="tag-pill">
                          <span>{isAr ? tg.label_ar : tg.label_en}</span>
                          <strong>
                            {fmt(selectedMachine[tg.key], tg.key === 'total_count' ? 0 : 1, lang)} {tg.unit}
                          </strong>
                        </div>
                      ))}
                    </div>

                    <h4 className="sec-h4">{t('متغيرات غير مهيأة في المصدر (Not Configured Tags)', 'Unconfigured Tags')}</h4>
                    <div className="unconf-tags">
                      {(selectedMachine.profile?.unconfigured_tags || []).map((ut) => (
                        <span key={ut} className="dq-badge dq-unconf">
                          {ut}
                        </span>
                      ))}
                    </div>

                    <p className="formula-footnote">{selectedMachine.history_stats?.formula_note}</p>
                  </section>
                </div>
              )}
            </div>
          )}

          {/* ================================================================================
              MODULE 04: INDUSTRIAL CONTROL CENTER
             ================================================================================ */}
          {activeModule === 'm04' && (
            <div className="module-page">
              <div className="safety-interlock-banner">
                <div>
                  <strong>🛡️ {t('حالة الأمان الصناعي والـ Interlock: MONITORING ONLY (Strict Read-Only PLC Boundary)', 'Industrial Safety & PLC Interlock Status: MONITORING ONLY (Strict Read-Only)')}</strong>
                  <p>
                    {t(
                      'جميع الماكينات المربوطة حالياً (M-001..M-005) محمية بقفل أمان صلب وبرمجي يمنع إرسال أي أوامر تشغيل/إيقاف (FC05/FC06/S7-Write) إلى الـ PLC. يُسمح فقط بمعايرة المستهدفات الإشرافية (MES Setpoints) مع تسجيل كامل في سجل التدقيق.',
                      'All connected machines (M-001..M-005) enforce hard read-only PLC interlocks (FC03/S7-DB100-RO). Direct PLC actuation commands are blocked and logged; only supervisory MES setpoints are permitted.'
                    )}
                  </p>
                </div>
              </div>

              <div className="grid-2col">
                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('إرسال أمر معايرة إشرافي أو اختبار حماية الـ Interlock', 'Supervisory Setpoint & Interlock Verification')}</h2>
                      <p>{t('يتم فحص الصلاحيات (RBAC) وحمايات الـ PLC قبل قبول أي أمر.', 'RBAC permissions and PLC interlocks are verified before execution.')}</p>
                    </div>
                  </div>
                  <form className="ent-form" onSubmit={handleControlCommand}>
                    <label>
                      <span>{t('الماكينة المستهدفة', 'Target Machine')}</span>
                      <select
                        value={ctrlForm.machine_id}
                        onChange={(e) => setCtrlForm({ ...ctrlForm, machine_id: e.target.value })}
                      >
                        {machines.map((m) => (
                          <option key={m.machine_id} value={m.machine_id}>
                            {m.machine_id} — {m.profile?.control_mode}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      <span>{t('نوع الأمر (Command Type)', 'Command Type')}</span>
                      <select
                        value={ctrlForm.command_type}
                        onChange={(e) => setCtrlForm({ ...ctrlForm, command_type: e.target.value })}
                      >
                        <option value="MES_SETPOINT_TARGET">
                          {t('معايرة مستهدف MES إشرافي (مسموح — بدون كتابة PLC)', 'Approved MES Supervisory Setpoint (Allowed)')}
                        </option>
                        <option value="PLC_START">
                          {t('تشغيل الماكينة عن بُعد PLC_START (محظور بحماية Interlock)', 'Remote PLC Start (Blocked by Safety Interlock)')}
                        </option>
                        <option value="PLC_STOP">
                          {t('إيقاف الماكينة عن بُعد PLC_STOP (محظور بحماية Interlock)', 'Remote PLC Stop (Blocked by Safety Interlock)')}
                        </option>
                        <option value="PLC_WRITE_REGISTER">
                          {t('كتابة مسجل Modbus FC06 / S7 Write (محظور)', 'Direct Register Write FC06/S7 (Blocked)')}
                        </option>
                      </select>
                    </label>
                    <label>
                      <span>{t('المعامل (Parameter)', 'Target Parameter')}</span>
                      <input
                        type="text"
                        value={ctrlForm.target_parameter}
                        onChange={(e) => setCtrlForm({ ...ctrlForm, target_parameter: e.target.value })}
                      />
                    </label>
                    <label>
                      <span>{t('القيمة المطلوبة', 'Requested Value')}</span>
                      <input
                        type="text"
                        value={ctrlForm.requested_value}
                        onChange={(e) => setCtrlForm({ ...ctrlForm, requested_value: e.target.value })}
                      />
                    </label>
                    <button type="submit" className="btn-primary">
                      {t('تحقق من الـ Interlock وتنفيذ / توثيق الأمر', 'Verify Interlock & Execute Command')}
                    </button>
                  </form>
                </section>

                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('سجل أوامر التحكم وفحص الحمايات (Command & Interlock Audit Log)', 'Control Command & Interlock Audit Log')}</h2>
                    </div>
                  </div>
                  <div className="table-scroll">
                    <table className="ent-table">
                      <thead>
                        <tr>
                          <th>{t('الماكينة', 'Machine')}</th>
                          <th>{t('الأمر', 'Command')}</th>
                          <th>{t('القيمة', 'Value')}</th>
                          <th>{t('الحالة', 'Status')}</th>
                          <th>{t('نتيجة فحص الأمان', 'Interlock Verification')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(controlCenter.command_logs || []).map((c) => (
                          <tr key={c.id}>
                            <td><b>{c.machine_id}</b></td>
                            <td><code>{c.command_type}</code></td>
                            <td>{c.requested_value}</td>
                            <td>
                              <span className={`dq-badge ${c.status.includes('BLOCKED') ? 'dq-offline' : 'dq-live'}`}>
                                {c.status}
                              </span>
                            </td>
                            <td>{c.interlock_check}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              </div>
            </div>
          )}

          {/* ================================================================================
              MODULE 05: ENERGY & UTILITIES
             ================================================================================ */}
          {activeModule === 'm05' && (
            <div className="module-page">
              <div className="kpi-grid-6">
                <div className="ent-kpi amber">
                  <span>{t('القدرة الفعالة الكلية (Active Power)', 'Total Active Power')}</span>
                  <strong>{fmt(elec.total_active_kw, 2, lang)} kW</strong>
                  <small>Peak Demand: {fmt(elec.peak_demand_kw, 1, lang)} kW</small>
                </div>
                <div className="ent-kpi cyan">
                  <span>{t('القدرة الظاهرية (Apparent Power)', 'Apparent Power')}</span>
                  <strong>{fmt(elec.total_apparent_kva, 2, lang)} kVA</strong>
                  <small>Reactive: {fmt(elec.total_reactive_kvar, 2, lang)} kVAR</small>
                </div>
                <div className="ent-kpi green">
                  <span>{t('معامل القدرة والتردد', 'Power Factor & Frequency')}</span>
                  <strong>PF {fmt(elec.avg_power_factor, 2, lang)}</strong>
                  <small>{fmt(elec.grid_frequency_hz, 1, lang)} Hz · 385V 3-Phase</small>
                </div>
                <div className="ent-kpi blue">
                  <span>{t('استهلاك الوردية الفعلي', 'Shift Energy Consumption')}</span>
                  <strong>{fmt(elec.shift_energy_kwh, 1, lang)} kWh</strong>
                  <small>{fmt(fin.total_energy_cost_egp, 0, lang)} EGP</small>
                </div>
                <div className="ent-kpi purple">
                  <span>{t('التقدير اليومي والشهري', 'Daily & Monthly Forecast')}</span>
                  <strong>{fmt(elec.daily_energy_kwh_est, 0, lang)} kWh/d</strong>
                  <small>Month: {fmt(elec.monthly_energy_kwh_est, 0, lang)} kWh</small>
                </div>
                <div className="ent-kpi crimson">
                  <span>{t('هدر طاقة الخمول (Idle Waste)', 'Idle Energy Waste')}</span>
                  <strong>{fmt(fin.idle_energy_waste_egp, 1, lang)} EGP</strong>
                  <small>{fmt(fin.idle_energy_kwh, 1, lang)} kWh wasted</small>
                </div>
              </div>

              <section className="ent-card">
                <div className="card-header">
                  <div>
                    <h2>{t('المراقبة الكهربائية ثلاثية الأطوار للماكينات (3-Phase Electrical Parameters)', '3-Phase Machine Electrical Monitoring')}</h2>
                  </div>
                </div>
                <div className="table-scroll">
                  <table className="ent-table">
                    <thead>
                      <tr>
                        <th>{t('الماكينة', 'Machine')}</th>
                        <th>kW</th>
                        <th>kVA</th>
                        <th>kVAR</th>
                        <th>PF</th>
                        <th>V (L1 / L2 / L3)</th>
                        <th>A (L1 / L2 / L3)</th>
                        <th>{t('عدم اتزان الجهد/التيار', 'V/I Imbalance')}</th>
                        <th>{t('استهلاك الوردية', 'Shift kWh')}</th>
                        <th>{t('كثافة الطاقة SEC', 'SEC kWh/1k')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {machines.map((m) => (
                        <tr key={m.machine_id}>
                          <td><span className="code-badge">{m.machine_id}</span></td>
                          <td><b>{fmt(m.electrical?.active_power_kw, 2, lang)}</b></td>
                          <td>{fmt(m.electrical?.apparent_power_kva, 2, lang)}</td>
                          <td>{fmt(m.electrical?.reactive_power_kvar, 2, lang)}</td>
                          <td>{fmt(m.electrical?.power_factor, 2, lang)}</td>
                          <td>
                            {fmt(m.electrical?.voltage_l1_v, 1, 'en')} / {fmt(m.electrical?.voltage_l2_v, 1, 'en')} /{' '}
                            {fmt(m.electrical?.voltage_l3_v, 1, 'en')} V
                          </td>
                          <td>
                            {fmt(m.electrical?.current_l1_a, 1, 'en')} / {fmt(m.electrical?.current_l2_a, 1, 'en')} /{' '}
                            {fmt(m.electrical?.current_l3_a, 1, 'en')} A
                          </td>
                          <td>
                            {m.electrical?.voltage_imbalance_pct}% / {m.electrical?.current_imbalance_pct}%
                          </td>
                          <td>{fmt(m.energy_kwh, 1, lang)} kWh ({fmt(m.energy_cost_egp, 0, lang)} EGP)</td>
                          <td>{fmt(m.sec_kwh_per_1000, 1, lang)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>

              <section className="ent-card">
                <div className="card-header">
                  <div>
                    <h2>{t('مراقبة المرافق الصناعية (Generators, UPS, Transformers & Utilities)', 'Industrial Utilities Monitoring')}</h2>
                    <p>{t('عرض حالة المرافق المتصلة، وتوضيح المرافق غير المهيأة بشفافية هندسية.', 'Connected utilities vs unconfigured auxiliary systems.')}</p>
                  </div>
                </div>
                <div className="grid-2col">
                  {(elec.utilities || []).map((u) => (
                    <div key={u.utility_id} className="sub-card">
                      <div className="row-between">
                        <strong>{isAr ? u.name_ar : u.name_en}</strong>
                        <span className={`dq-badge ${u.status === 'NOT_CONFIGURED' ? 'dq-unconf' : 'dq-live'}`}>
                          {u.status}
                        </span>
                      </div>
                      <p className="muted-p">{u.reading_label}</p>
                      <small>{t('المصدر:', 'Source:')} {u.source}</small>
                    </div>
                  ))}
                </div>
              </section>
            </div>
          )}

          {/* ================================================================================
              MODULE 06: MAINTENANCE & ASSETS (CMMS)
             ================================================================================ */}
          {activeModule === 'm06' && (
            <div className="module-page">
              <div className="grid-2col">
                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('أوامر شغل الصيانة الوقائية والعلاجية (CMMS Work Orders)', 'CMMS Maintenance Work Orders')}</h2>
                    </div>
                  </div>
                  <div className="table-scroll">
                    <table className="ent-table">
                      <thead>
                        <tr>
                          <th>{t('رقم الأمر', 'WO #')}</th>
                          <th>{t('الماكينة', 'Machine')}</th>
                          <th>{t('النوع', 'Type')}</th>
                          <th>{t('الوصف', 'Description')}</th>
                          <th>{t('الفني', 'Technician')}</th>
                          <th>{t('التكلفة', 'Cost')}</th>
                          <th>{t('الحالة', 'Status')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(cmms.work_orders || []).map((w) => (
                          <tr key={w.id}>
                            <td><code>{w.wo_number}</code></td>
                            <td><b>{w.machine_id}</b></td>
                            <td>{w.maintenance_type}</td>
                            <td>{isAr ? w.title_ar : w.title_en}</td>
                            <td>{w.assigned_tech}</td>
                            <td>{fmt(w.estimated_cost_egp, 0, lang)} EGP</td>
                            <td>
                              {w.status === 'COMPLETED' ? (
                                <span className="dq-badge dq-live">COMPLETED</span>
                              ) : (
                                <button
                                  type="button"
                                  className="btn-primary-sm"
                                  onClick={() => handleCmmsStatus(w.id, 'COMPLETED')}
                                >
                                  ✓ {t('إغلاق الأمر', 'Complete')}
                                </button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>

                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('إنشاء أمر صيانة جديد (Create CMMS Work Order)', 'Create CMMS Work Order')}</h2>
                    </div>
                  </div>
                  <form className="ent-form" onSubmit={handleCreateCmms}>
                    <div className="form-row-2">
                      <label>
                        <span>{t('الماكينة', 'Machine')}</span>
                        <select
                          value={cmmsForm.machine_id}
                          onChange={(e) => setCmmsForm({ ...cmmsForm, machine_id: e.target.value })}
                        >
                          {machines.map((m) => (
                            <option key={m.machine_id} value={m.machine_id}>
                              {m.machine_id}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label>
                        <span>{t('نوع الصيانة', 'Maintenance Type')}</span>
                        <select
                          value={cmmsForm.maintenance_type}
                          onChange={(e) => setCmmsForm({ ...cmmsForm, maintenance_type: e.target.value })}
                        >
                          <option value="PREVENTIVE">Preventive (وقائية)</option>
                          <option value="CORRECTIVE">Corrective (علاجية)</option>
                          <option value="PREDICTIVE">Predictive (تنبؤية)</option>
                          <option value="EMERGENCY">Emergency (طارئة)</option>
                        </select>
                      </label>
                    </div>
                    <label>
                      <span>{t('عنوان ومهمة الصيانة', 'Maintenance Task Title')}</span>
                      <input
                        type="text"
                        required
                        placeholder={t('مثال: فحص بلوف الهيدروليك وتغيير فلتر الزيت...', 'e.g., Inspect hydraulic valves...')}
                        value={cmmsForm.title_ar}
                        onChange={(e) => setCmmsForm({ ...cmmsForm, title_ar: e.target.value })}
                      />
                    </label>
                    <div className="form-row-2">
                      <label>
                        <span>{t('المهندس / الفني المكلف', 'Assigned Technician')}</span>
                        <input
                          type="text"
                          value={cmmsForm.assigned_tech}
                          onChange={(e) => setCmmsForm({ ...cmmsForm, assigned_tech: e.target.value })}
                        />
                      </label>
                      <label>
                        <span>{t('التكلفة التقديرية (ج.م)', 'Estimated Cost EGP')}</span>
                        <input
                          type="number"
                          value={cmmsForm.estimated_cost_egp}
                          onChange={(e) => setCmmsForm({ ...cmmsForm, estimated_cost_egp: e.target.value })}
                        />
                      </label>
                    </div>
                    <button type="submit" className="btn-primary">
                      + {t('إصدار أمر شغل الصيانة', 'Issue CMMS Work Order')}
                    </button>
                  </form>
                </section>
              </div>

              <section className="ent-card">
                <div className="card-header">
                  <div>
                    <h2>{t('سجل الأصول الصناعية وقطع الغيار (Asset Registry & Spare Parts)', 'Industrial Asset Registry & Spare Parts')}</h2>
                  </div>
                </div>
                <div className="table-scroll">
                  <table className="ent-table">
                    <thead>
                      <tr>
                        <th>{t('كود الأصل', 'Asset Code')}</th>
                        <th>{t('الماكينة', 'Machine')}</th>
                        <th>{t('اسم الأصل الصناعي', 'Asset Name')}</th>
                        <th>{t('الفئة', 'Category')}</th>
                        <th>{t('تاريخ الاستحواذ', 'Acquired')}</th>
                        <th>{t('القيمة الدفترية', 'Asset Value')}</th>
                        <th>{t('نهاية الضمان', 'Warranty Until')}</th>
                        <th>{t('المرحلة', 'Lifecycle')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {assets.map((a) => (
                        <tr key={a.asset_code}>
                          <td><code>{a.asset_code}</code></td>
                          <td><b>{a.machine_id}</b></td>
                          <td>{isAr ? a.asset_name_ar : a.asset_name_en}</td>
                          <td>{a.category}</td>
                          <td>{a.acquisition_date}</td>
                          <td>{fmt(a.acquisition_value_egp, 0, lang)} EGP</td>
                          <td>{a.warranty_until}</td>
                          <td><span className="dq-badge dq-live">{a.lifecycle_stage}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          )}

          {/* ================================================================================
              MODULE 07: ALARMS & EVENTS
             ================================================================================ */}
          {activeModule === 'm07' && (
            <div className="module-page">
              <div className="grid-2col">
                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('الإنذارات النشطة (Active Industrial Alarms)', 'Active Industrial Alarms')}</h2>
                    </div>
                  </div>
                  {activeAlarms.length === 0 ? (
                    <div className="unconf-box">{t('لا توجد إنذارات نشطة حالياً.', 'No active alarms.')}</div>
                  ) : (
                    <div className="stack-list">
                      {activeAlarms.map((a) => (
                        <div key={a.alert_id} className={`alarm-item ${a.severity.toLowerCase()}`}>
                          <div className="row-between">
                            <strong>{a.title_ar}</strong>
                            <span className="txt-warn">{fmt(a.impact_egp_hr, 0, lang)} EGP/hr</span>
                          </div>
                          <p className="muted-p">{a.detail_ar}</p>
                          <div className="row-between">
                            <small>{a.category} · {a.machine_id}</small>
                            {a.acknowledged ? (
                              <span className="txt-ok">✓ Acknowledged</span>
                            ) : (
                              <button type="button" className="btn-primary-sm" onClick={() => handleAckAlert(a.alert_id)}>
                                {t('تأكيد الاستلام', 'Acknowledge')}
                              </button>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </section>

                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('قواعد وحدود الإنذارات (Configured Alarm Rules)', 'Configured Alarm Rules')}</h2>
                    </div>
                  </div>
                  <div className="table-scroll">
                    <table className="ent-table">
                      <thead>
                        <tr>
                          <th>Rule ID</th>
                          <th>{t('المتغير', 'Metric')}</th>
                          <th>{t('الشرط', 'Condition')}</th>
                          <th>{t('الخطورة', 'Severity')}</th>
                          <th>{t('الوصف', 'Title')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(alarmsCenter.alarm_rules || []).map((r) => (
                          <tr key={r.rule_id}>
                            <td><code>{r.rule_id}</code></td>
                            <td>{r.metric_key}</td>
                            <td><code>{r.operator} {r.threshold}</code></td>
                            <td><span className="dq-badge dq-live">{r.severity}</span></td>
                            <td>{isAr ? r.title_ar : r.title_en}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              </div>
            </div>
          )}

          {/* ================================================================================
              MODULE 08: ANALYTICS, B2B ROI & EXPORT CENTER
             ================================================================================ */}
          {activeModule === 'm08' && (
            <div className="module-page">
              <div className="grid-2col">
                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('حاسبة الجدوى والعائد الاستثماري للمصنع (B2B ROI Simulator)', 'Interactive Factory ROI Simulator')}</h2>
                    </div>
                  </div>
                  <div className="form-row-2">
                    <label>
                      <span>{t('عدد الماكينات', 'Machines Count')}</span>
                      <input
                        type="number"
                        value={roiInputs.machines_count}
                        onChange={(e) => {
                          const next = { ...roiInputs, machines_count: Number(e.target.value) || 1 };
                          setRoiInputs(next);
                          fetchRoi(next);
                        }}
                      />
                    </label>
                    <label>
                      <span>{t('ساعات التوقف شهرياً', 'Monthly Downtime Hours')}</span>
                      <input
                        type="number"
                        value={roiInputs.unplanned_downtime_hours_month}
                        onChange={(e) => {
                          const next = { ...roiInputs, unplanned_downtime_hours_month: Number(e.target.value) || 1 };
                          setRoiInputs(next);
                          fetchRoi(next);
                        }}
                      />
                    </label>
                    <label>
                      <span>{t('تكلفة ساعة التوقف (EGP)', 'Downtime Hour Cost EGP')}</span>
                      <input
                        type="number"
                        value={roiInputs.downtime_hour_cost_egp}
                        onChange={(e) => {
                          const next = { ...roiInputs, downtime_hour_cost_egp: Number(e.target.value) || 1000 };
                          setRoiInputs(next);
                          fetchRoi(next);
                        }}
                      />
                    </label>
                    <label>
                      <span>{t('قدرة الخمول المهدرة (kW)', 'Idle Power Waste kW')}</span>
                      <input
                        type="number"
                        value={roiInputs.idle_power_kw}
                        onChange={(e) => {
                          const next = { ...roiInputs, idle_power_kw: Number(e.target.value) || 0 };
                          setRoiInputs(next);
                          fetchRoi(next);
                        }}
                      />
                    </label>
                  </div>
                  {roiResult && (
                    <div className="roi-out-box">
                      <div className="kpi-grid-3">
                        <div className="mini-stat">
                          <span>{t('الوفر الشهري للمصنع', 'Monthly Savings')}</span>
                          <strong className="txt-ok">
                            {fmt(roiResult.savings_breakdown_monthly_egp?.total_monthly_savings_egp, 0, lang)} EGP
                          </strong>
                        </div>
                        <div className="mini-stat">
                          <span>{t('فترة استرداد التكلفة', 'Payback Period')}</span>
                          <strong>{fmt(roiResult.roi_metrics?.payback_period_months, 1, lang)} Months</strong>
                        </div>
                        <div className="mini-stat">
                          <span>{t('صافي ربح 3 سنوات', '3-Year Net Benefit')}</span>
                          <strong className="txt-ok">
                            +{fmt(roiResult.roi_metrics?.three_year_net_benefit_egp, 0, lang)} EGP
                          </strong>
                        </div>
                      </div>
                    </div>
                  )}
                </section>

                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('مركز التصدير والتقارير (BI Export Center)', 'BI Reports & Export Center')}</h2>
                      <p>{t('تصدير البيانات الحية بصيغ CSV / Excel / PDF.', 'Export live shift & machine analytics in CSV, Excel, and PDF.')}</p>
                    </div>
                  </div>
                  <div className="stack-list">
                    <div className="sub-card row-between">
                      <div>
                        <strong>{t('تقرير الإنتاج والـ OEE وتكلفة الطاقة للوردية (Excel CSV)', 'Shift Production, OEE & Energy Report (CSV/Excel)')}</strong>
                        <p className="muted-p">{t('يدعم العربية UTF-8 BOM وجاهز للترحيل إلى أنظمة ERP.', 'UTF-8 BOM encoded for Excel and ERP staging.')}</p>
                      </div>
                      <a className="btn-primary" href={`${API}/api/v1/reports/shift.csv`} download>
                        ⬇ Download CSV
                      </a>
                    </div>
                    <div className="sub-card row-between">
                      <div>
                        <strong>{t('التقرير التنفيذي المطبوع للإدارة (PDF Print Report)', 'Executive Management Printable Report (PDF)')}</strong>
                        <p className="muted-p">{t('طباعة مباشرة لمؤشرات الأداء والخسائر المالية.', 'Direct PDF print layout of plant KPIs.')}</p>
                      </div>
                      <button type="button" className="btn-ghost" onClick={() => window.print()}>
                        🖨 Print PDF
                      </button>
                    </div>
                  </div>
                </section>
              </div>
            </div>
          )}

          {/* ================================================================================
              MODULE 09: AI INDUSTRIAL ASSISTANT
             ================================================================================ */}
          {activeModule === 'm09' && (
            <div className="module-page">
              <div className="grid-2col">
                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>🤖 {t('المساعد الصناعي الذكي (Real-Telemetry AI Analyst)', 'AI Industrial Assistant (Real-Telemetry Driven)')}</h2>
                      <p>
                        {t(
                          'يحلل قراءات PostgreSQL و MQTTS الفعلية للإجابة على أسئلة الإنتاج والطاقة والأعطال (قراءة واستشارة فقط — لا ينفذ أوامر تحكم).',
                          'Analyzes live PostgreSQL & MQTTS telemetry to answer operational questions (advisory only — zero automatic PLC control).'
                        )}
                      </p>
                    </div>
                  </div>

                  <div className="quick-q-pills">
                    {[
                      'لماذا انخفض الإنتاج و OEE اليوم؟',
                      'ما أكثر ماكينة تسبب توقفاً وخسارة مالية؟',
                      'هل يوجد استهلاك كهربائي غير طبيعي أو هدر خمول؟',
                      'ما الماكينات المتوقع احتياجها للصيانة الوقائية؟',
                      'ما أكثر ماكينة كفاءة في خط الإنتاج؟',
                    ].map((q) => (
                      <button key={q} type="button" className="sub-tab-pill" onClick={() => handleAskAi(q)}>
                        💬 {q}
                      </button>
                    ))}
                  </div>

                  <div className="ai-input-row">
                    <input
                      type="text"
                      placeholder={t('اسأل المساعد الذكي عن أي ماكينة أو استهلاك طاقة أو سبب توقف...', 'Ask AI about production, OEE, energy waste, or maintenance...')}
                      value={aiQuestion}
                      onChange={(e) => setAiQuestion(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && handleAskAi()}
                    />
                    <button type="button" className="btn-primary" disabled={aiBusy} onClick={() => handleAskAi()}>
                      {aiBusy ? '...' : t('تحليل وإجابة', 'Analyze')}
                    </button>
                  </div>

                  <div className="stack-list">
                    {aiChat.map((c, idx) => (
                      <div key={idx} className="sub-card ai-ans-card">
                        <strong>❓ {c.question}</strong>
                        <p>{c.answer_ar}</p>
                        <small>
                          📊 {t('المصدر:', 'Source:')} {c.data_source} · 🔒 {c.safety_notice}
                        </small>
                      </div>
                    ))}
                  </div>
                </section>

                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('اكتشاف الشذوذ والتوصيات الخاضعة لموافقة المهندس', 'Anomaly Detection & Human-Approved Recommendations')}</h2>
                    </div>
                  </div>
                  <div className="stack-list">
                    {(aiData.anomalies || []).map((an, i) => (
                      <div key={i} className="sub-card">
                        <div className="row-between">
                          <strong>{an.machine_id} — {an.type}</strong>
                          <span className="dq-badge dq-stale">{an.severity}</span>
                        </div>
                        <p>{an.finding_ar}</p>
                        <small className="txt-warn">{an.financial_impact_ar} ({an.source})</small>
                      </div>
                    ))}
                    {(aiData.recommendations || []).map((rec) => (
                      <div key={rec.id} className="sub-card">
                        <strong>💡 {rec.title_ar}</strong>
                        <p className="muted-p">{rec.action_ar}</p>
                        <div className="row-between">
                          <small className="txt-ok">
                            {t('الوفر المتوقع بالوردية:', 'Est. Shift Saving:')} +{fmt(rec.estimated_saving_egp_shift, 0, lang)} EGP
                          </small>
                          <button
                            type="button"
                            className="btn-primary-sm"
                            onClick={() => {
                              handleSelectModule('m06', 'cmms-wo');
                              notify(t('تم توجيه التوصية إلى وحدة أوامر شغل الصيانة لاعتمادها', 'Forwarded to CMMS for engineer approval'));
                            }}
                          >
                            {t('تحويل لأمر صيانة معتمد', 'Approve to CMMS')}
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              </div>
            </div>
          )}

          {/* ================================================================================
              MODULE 10: UNIVERSAL ERP INTEGRATIONS LAYER
             ================================================================================ */}
          {activeModule === 'm10' && (
            <div className="module-page">
              <div className="safety-interlock-banner">
                <div>
                  <strong>🔗 {t('طبقة التكامل العالمية المستقلة (Universal ERP Integration Layer — Standalone Edge Resilient)', 'Universal ERP Integration Layer — 100% Standalone Edge Autonomy')}</strong>
                  <p>
                    {t(
                      'تدعم المنصة التكامل المعياري مع Odoo و ERPNext و SAP و Oracle و Microsoft Dynamics 365/AX و Infor و Sage و REST Webhooks. انقطاع اتصال أي نظام ERP لا يؤثر إطلاقاً على جمع البيانات من الـ PLC أو عمل المنصة.',
                      'Supports standardized connectors for Odoo, ERPNext, SAP, Oracle, Microsoft Dynamics, Infor, Sage, and REST Webhooks. ERP downtime never interrupts PLC telemetry or local operations.'
                    )}
                  </p>
                </div>
              </div>

              <section className="ent-card">
                <div className="card-header">
                  <div>
                    <h2>{t('موصلات أنظمة الـ ERP والتكاملات الصناعية (Configured & Available Connectors)', 'Universal ERP & Industrial Connectors')}</h2>
                  </div>
                </div>
                <div className="machines-cards-grid">
                  {(integrations.erp_connectors || []).map((conn) => (
                    <div key={conn.conn_id} className="sub-card">
                      <div className="row-between">
                        <strong>{conn.display_name}</strong>
                        <span
                          className={`dq-badge ${
                            conn.status.includes('ACTIVE') || conn.status.includes('READY')
                              ? 'dq-live'
                              : 'dq-unconf'
                          }`}
                        >
                          {conn.status}
                        </span>
                      </div>
                      <p className="muted-p">
                        <b>{conn.erp_type}</b> · {conn.protocol_type}
                      </p>
                      <code className="block-code">{conn.endpoint_url}</code>
                      <p className="muted-p">
                        {t('الكيانات المدعومة:', 'Entities:')} {(conn.supported_entities || []).join(', ')}
                      </p>
                      <small className="block-small">{conn.last_sync_result}</small>
                      <div className="row-between" style={{ marginTop: '10px' }}>
                        <small>{conn.sync_schedule}</small>
                        <button
                          type="button"
                          className="btn-primary-sm"
                          onClick={() => handleTriggerErpSync(conn.conn_id)}
                        >
                          🔄 {t('مزامنة يدوية / اختبار', 'Manual Sync')}
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              <div className="grid-2col">
                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('إضافة أو تهيئة موصل ERP جديد (Add / Configure ERP Connection)', 'Add / Configure ERP Connector')}</h2>
                    </div>
                  </div>
                  <form className="ent-form" onSubmit={handleRegisterErp}>
                    <div className="form-row-2">
                      <label>
                        <span>{t('نوع نظام الـ ERP', 'ERP System Type')}</span>
                        <select
                          value={erpForm.erp_type}
                          onChange={(e) =>
                            setErpForm({
                              ...erpForm,
                              erp_type: e.target.value,
                              display_name: `${e.target.value} Production Connector`,
                            })
                          }
                        >
                          <option value="Odoo">Odoo ERP</option>
                          <option value="ERPNext">Frappe ERPNext</option>
                          <option value="SAP">SAP S/4HANA / B1</option>
                          <option value="Oracle">Oracle Fusion / EBS</option>
                          <option value="Microsoft Dynamics">Microsoft Dynamics 365 / AX</option>
                          <option value="Infor">Infor CloudSuite</option>
                          <option value="Sage">Sage X3</option>
                          <option value="Custom REST Webhook">Custom REST API / Webhook</option>
                        </select>
                      </label>
                      <label>
                        <span>{t('اسم الاتصال', 'Connection Name')}</span>
                        <input
                          type="text"
                          value={erpForm.display_name}
                          onChange={(e) => setErpForm({ ...erpForm, display_name: e.target.value })}
                        />
                      </label>
                    </div>
                    <label>
                      <span>Endpoint URL</span>
                      <input
                        type="text"
                        value={erpForm.endpoint_url}
                        onChange={(e) => setErpForm({ ...erpForm, endpoint_url: e.target.value })}
                      />
                    </label>
                    <div className="form-row-2">
                      <label>
                        <span>Authentication Mode</span>
                        <input
                          type="text"
                          value={erpForm.auth_mode}
                          onChange={(e) => setErpForm({ ...erpForm, auth_mode: e.target.value })}
                        />
                      </label>
                      <label>
                        <span>Sync Schedule</span>
                        <input
                          type="text"
                          value={erpForm.sync_schedule}
                          onChange={(e) => setErpForm({ ...erpForm, sync_schedule: e.target.value })}
                        />
                      </label>
                    </div>
                    <button type="submit" className="btn-primary">
                      + {t('حفظ وتفعيل موصل الـ ERP', 'Save & Enable ERP Connector')}
                    </button>
                  </form>
                </section>

                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('سجل عمليات المزامنة والتكامل (Integration Sync Logs)', 'Integration Sync Logs')}</h2>
                    </div>
                  </div>
                  <div className="table-scroll">
                    <table className="ent-table">
                      <thead>
                        <tr>
                          <th>ERP</th>
                          <th>{t('الاتجاه', 'Direction')}</th>
                          <th>{t('السجلات', 'Records')}</th>
                          <th>{t('الحالة', 'Status')}</th>
                          <th>{t('التفاصيل', 'Details')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(integrations.sync_logs || []).map((l) => (
                          <tr key={l.id}>
                            <td><b>{l.erp_type}</b></td>
                            <td><code>{l.direction}</code></td>
                            <td>{l.records_count}</td>
                            <td><span className="dq-badge dq-live">{l.status}</span></td>
                            <td>{l.detail}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              </div>
            </div>
          )}

          {/* ================================================================================
              MODULE 11: ADMINISTRATION, MULTI-FACTORY, RBAC & AUDIT LOGS
             ================================================================================ */}
          {activeModule === 'm11' && (
            <div className="module-page">
              <div className="grid-2col">
                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('إدارة المصانع والمواقع المتعددة (Multi-Factory & Sites Hierarchy)', 'Multi-Factory & Sites Hierarchy')}</h2>
                    </div>
                  </div>
                  <div className="stack-list">
                    {(suite?.factories || []).map((f) => (
                      <div key={`${f.factory_id}-${f.site_id}`} className="sub-card">
                        <div className="row-between">
                          <strong>{isAr ? f.factory_name_ar : f.factory_name_en}</strong>
                          <span className={`dq-badge ${f.active ? 'dq-live' : 'dq-unconf'}`}>
                            {f.data_status}
                          </span>
                        </div>
                        <p className="muted-p">{isAr ? f.site_name_ar : f.site_name_en}</p>
                        <small>{f.location_city} · Timezone: {f.timezone}</small>
                      </div>
                    ))}
                  </div>
                </section>

                <section className="ent-card">
                  <div className="card-header">
                    <div>
                      <h2>{t('النسخ الاحتياطي وطابور عدم فقدان البيانات (Store-and-Forward & Backup)', 'Store-and-Forward Spool & Backup Status')}</h2>
                    </div>
                  </div>
                  <div className="kv-list">
                    <div><span>Backend API Version:</span><b>{health.version}</b></div>
                    <div><span>PostgreSQL 16 Database:</span><b className="txt-ok">{health.database} ({fmt(oee.samples, 0, lang)} rows)</b></div>
                    <div><span>Mosquitto MQTTS 8883:</span><b className="txt-ok">{health.mqtt} (TLSv1.3)</b></div>
                    <div><span>SQLite Store-and-Forward Spool:</span><b>Pending: {health.spool_pending || 0} messages</b></div>
                    <div><span>PLC Watchdog Timeout:</span><b>{health.plc_watchdog_timeout_sec || 15} seconds</b></div>
                    <div><span>Configured RBAC Roles:</span><b>{(health.rbac_roles || []).join(', ')}</b></div>
                  </div>
                </section>
              </div>

              <section className="ent-card">
                <div className="card-header">
                  <div>
                    <h2>{t('سجل التدقيق الأمني والعمليات الحساسة (Immutable Security Audit Trail)', 'Security & Operations Audit Logs')}</h2>
                  </div>
                </div>
                <div className="table-scroll">
                  <table className="ent-table">
                    <thead>
                      <tr>
                        <th>{t('التوقيت', 'Timestamp')}</th>
                        <th>{t('المستخدم', 'Actor')}</th>
                        <th>{t('الدور', 'Role')}</th>
                        <th>{t('العملية', 'Action')}</th>
                        <th>{t('المورد', 'Resource')}</th>
                        <th>{t('النتيجة', 'Outcome')}</th>
                        <th>{t('التفاصيل', 'Detail')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(alarmsCenter.event_logs || []).map((log, i) => (
                        <tr key={i}>
                          <td><small>{log.ts}</small></td>
                          <td><b>{log.actor}</b></td>
                          <td><code>{log.role}</code></td>
                          <td><code>{log.action}</code></td>
                          <td>{log.resource}</td>
                          <td>
                            <span className={`dq-badge ${log.outcome.includes('DENIED') || log.outcome.includes('BLOCKED') ? 'dq-offline' : 'dq-live'}`}>
                              {log.outcome}
                            </span>
                          </td>
                          <td>{log.detail}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          )}
        </main>
      </div>

      {/* MODAL 1: DOWNTIME LOGGING */}
      {dtModalMachine && (
        <div className="modal-backdrop" onClick={() => setDtModalMachine(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3>📝 {t(`تسجيل سبب توقف — ${dtModalMachine.machine_id}`, `Log Downtime — ${dtModalMachine.machine_id}`)}</h3>
            <form className="ent-form" onSubmit={handleDowntimeSubmit}>
              <label>
                <span>{t('سبب التوقف', 'Downtime Reason')}</span>
                <select value={dtReason} onChange={(e) => setDtReason(e.target.value)}>
                  {(alarmsCenter.reason_catalog || []).map((r) => (
                    <option key={r.code} value={r.code}>
                      {r.label_ar}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span>{t('المدة بالدقائق', 'Duration (Minutes)')}</span>
                <input type="number" min="1" max="480" value={dtMinutes} onChange={(e) => setDtMinutes(e.target.value)} />
              </label>
              <label>
                <span>{t('ملاحظة', 'Operator Note')}</span>
                <input type="text" value={dtNote} onChange={(e) => setDtNote(e.target.value)} />
              </label>
              <div className="row-between">
                <button type="submit" className="btn-primary">{t('حفظ وتوثيق التكلفة', 'Save Downtime')}</button>
                <button type="button" className="btn-ghost" onClick={() => setDtModalMachine(null)}>{t('إلغاء', 'Cancel')}</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL 2: WORK ORDER CALIBRATION */}
      {woModalMachine && (
        <div className="modal-backdrop" onClick={() => setWoModalMachine(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3>⚙ {t(`تعديل أمر الشغل — ${woModalMachine.machine_id}`, `Edit Work Order — ${woModalMachine.machine_id}`)}</h3>
            <form className="ent-form" onSubmit={handleWorkOrderSubmit}>
              <div className="form-row-2">
                <label>
                  <span>Order Code</span>
                  <input type="text" value={woForm.order_code} onChange={(e) => setWoForm({ ...woForm, order_code: e.target.value })} />
                </label>
                <label>
                  <span>Target Qty</span>
                  <input type="number" value={woForm.target_qty} onChange={(e) => setWoForm({ ...woForm, target_qty: e.target.value })} />
                </label>
                <label>
                  <span>Ideal Cycle (ms)</span>
                  <input type="number" value={woForm.ideal_cycle_ms} onChange={(e) => setWoForm({ ...woForm, ideal_cycle_ms: e.target.value })} />
                </label>
                <label>
                  <span>Downtime Hour Cost (EGP)</span>
                  <input type="number" value={woForm.downtime_hour_cost_egp} onChange={(e) => setWoForm({ ...woForm, downtime_hour_cost_egp: e.target.value })} />
                </label>
              </div>
              <label>
                <span>Product Name</span>
                <input type="text" value={woForm.product_name} onChange={(e) => setWoForm({ ...woForm, product_name: e.target.value })} />
              </label>
              <div className="row-between">
                <button type="submit" className="btn-primary">{t('حفظ التعديلات', 'Save Changes')}</button>
                <button type="button" className="btn-ghost" onClick={() => setWoModalMachine(null)}>{t('إلغاء', 'Cancel')}</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
