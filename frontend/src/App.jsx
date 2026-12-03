import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { DowntimeModal, WorkOrderModal } from './components/Modals';
import { Sidebar } from './components/Sidebar';
import { Topbar } from './components/Topbar';
import { EmptyState, NoticeBanner, PageHeader } from './components/UiPrimitives';
import { ALL_NAV_ITEMS, findNavItem } from './config/navigation';
import { AdminSettingsPage } from './pages/AdminSettingsPage';
import { AiAssistantPage } from './pages/AiAssistantPage';
import { AlarmsPage } from './pages/AlarmsPage';
import { ControlCenterPage } from './pages/ControlCenterPage';
import { DashboardPage } from './pages/DashboardPage';
import { EnergyPage } from './pages/EnergyPage';
import { IntegrationsPage } from './pages/IntegrationsPage';
import { LoginPage } from './pages/LoginPage';
import { MachinesPage } from './pages/MachinesPage';
import { MaintenanceAssetsPage } from './pages/MaintenanceAssetsPage';
import { ProductionOeePage } from './pages/ProductionOeePage';
import { ReportsPage } from './pages/ReportsPage';
import { ApiError, api, getWsUrl } from './services/api';

const VALID_PAGES = new Set(ALL_NAV_ITEMS.map((i) => i.id));

function parseHashRoute() {
  const raw = (window.location.hash || '').replace(/^#\/?/, '');
  const [pathPart, queryPart] = raw.split('?');
  const page = VALID_PAGES.has(pathPart) ? pathPart : 'dashboard';
  const params = new URLSearchParams(queryPart || '');
  return {
    page,
    tab: params.get('tab') || '',
    machine: params.get('m') || '',
  };
}

export default function App() {
  const initialRoute = useMemo(() => parseHashRoute(), []);

  // Navigation & shell preferences
  const [activePage, setActivePage] = useState(initialRoute.page);
  const [activeTab, setActiveTab] = useState(initialRoute.tab);
  const [selectedMachineId, setSelectedMachineId] = useState(initialRoute.machine || 'M-001');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [lang, setLang] = useState('ar');
  const [theme, setTheme] = useState('dark');
  const [clockNow, setClockNow] = useState(() => new Date());

  // Auth session state (Phase 3A)
  const [authChecking, setAuthChecking] = useState(true);
  const [authInitialized, setAuthInitialized] = useState(true);
  const [authBranchId, setAuthBranchId] = useState('f1');
  const [currentUser, setCurrentUser] = useState(null);

  // Live backend state
  const [suite, setSuite] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [wsConnected, setWsConnected] = useState(false);
  const [toast, setToast] = useState('');

  // Shared modals
  const [downtimeModalMachine, setDowntimeModalMachine] = useState(null);
  const [workOrderModalMachine, setWorkOrderModalMachine] = useState(null);

  // ROI Simulator state (Reports page)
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

  const lastFetchRef = useRef(0);
  const toastTimerRef = useRef(null);
  const isAr = lang === 'ar';

  const notify = useCallback((msg) => {
    setToast(msg);
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    toastTimerRef.current = setTimeout(() => setToast(''), 4000);
  }, []);

  const navigate = useCallback((pageId, tab = '', machineId = '') => {
    const safePage = VALID_PAGES.has(pageId) ? pageId : 'dashboard';
    setActivePage(safePage);
    setActiveTab(tab);
    if (machineId) setSelectedMachineId(machineId);

    const qs = new URLSearchParams();
    if (tab) qs.set('tab', tab);
    if (machineId) qs.set('m', machineId);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    window.location.hash = `#/${safePage}${suffix}`;
  }, []);

  // Sync document language & RTL/LTR direction for native inputs and scrollbars
  useEffect(() => {
    document.documentElement.lang = lang;
    document.documentElement.dir = isAr ? 'rtl' : 'ltr';
  }, [lang, isAr]);

  // Sync browser Back/Forward hash changes
  useEffect(() => {
    const onHashChange = () => {
      const next = parseHashRoute();
      setActivePage(next.page);
      setActiveTab(next.tab);
      if (next.machine) setSelectedMachineId(next.machine);
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  // Check authentication status & active session on load
  const checkAuthSession = useCallback(async () => {
    setAuthChecking(true);
    try {
      const status = await api.getAuthStatus();
      setAuthInitialized(Boolean(status?.initialized));
      if (status?.branch_id) setAuthBranchId(status.branch_id);
      if (status?.initialized) {
        try {
          const me = await api.getMe();
          setCurrentUser(me?.user || null);
        } catch {
          setCurrentUser(null);
        }
      } else {
        setCurrentUser(null);
      }
    } catch {
      setCurrentUser(null);
    } finally {
      setAuthChecking(false);
    }
  }, []);

  useEffect(() => {
    checkAuthSession();
  }, [checkAuthSession]);

  const handleLogin = async (payload) => {
    const res = await api.login(payload);
    setCurrentUser(res.user);
    setAuthInitialized(true);
  };

  const handleBootstrap = async (payload) => {
    const res = await api.bootstrapAdmin(payload);
    setCurrentUser(res.user);
    setAuthInitialized(true);
  };

  const handleLogout = async () => {
    try {
      await api.logout();
    } catch {
      // clear local state even if session already expired
    }
    setCurrentUser(null);
    setSuite(null);
    setWsConnected(false);
  };

  const fetchSuite = useCallback(async ({ force = false } = {}) => {
    if (!currentUser) return;
    const now = Date.now();
    // Throttle rapid WS bursts to at most 1 request every 2.5s unless forced
    if (!force && now - lastFetchRef.current < 2500) return;
    lastFetchRef.current = now;
    try {
      const data = await api.getEnterpriseSuite();
      setSuite(data);
      setLoadError('');
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setCurrentUser(null);
        setSuite(null);
        return;
      }
      setLoadError(err?.message || 'Failed to reach backend API');
    } finally {
      setLoading(false);
    }
  }, [currentUser]);

  const fetchRoi = useCallback(async (inputs) => {
    if (!currentUser) return;
    try {
      const result = await api.calculateRoi(inputs);
      setRoiResult(result);
    } catch {
      // ROI errors are non-blocking
    }
  }, [currentUser]);

  // Visibility-aware polling + clock (active only when authenticated)
  useEffect(() => {
    const clk = setInterval(() => setClockNow(new Date()), 1000);
    if (!currentUser) return () => clearInterval(clk);
    fetchSuite({ force: true });
    fetchRoi(roiInputs);
    const poll = setInterval(() => {
      if (!document.hidden) fetchSuite();
    }, 5000);
    return () => {
      clearInterval(poll);
      clearInterval(clk);
    };
  }, [currentUser, fetchSuite, fetchRoi]);

  // Throttled WebSocket connection (authenticated via HttpOnly session cookie)
  useEffect(() => {
    if (!currentUser) return undefined;
    let socket;
    try {
      socket = new WebSocket(getWsUrl());
      socket.onopen = () => setWsConnected(true);
      socket.onclose = () => setWsConnected(false);
      socket.onerror = () => setWsConnected(false);
      socket.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === 'telemetry' && !document.hidden) {
            fetchSuite();
          }
        } catch {
          // ignore malformed frames
        }
      };
    } catch {
      setWsConnected(false);
    }
    return () => {
      if (socket) socket.close();
    };
  }, [currentUser, fetchSuite]);

  // Action handlers
  const handleAckAlert = async (alertId) => {
    try {
      await api.acknowledgeAlert(alertId);
      notify(isAr ? 'تم تأكيد استلام الإنذار' : 'Alarm acknowledged');
      fetchSuite({ force: true });
    } catch (err) {
      notify(err.message);
    }
  };

  const handleLogDowntime = async (payload) => {
    try {
      await api.annotateDowntime(payload);
      notify(isAr ? `تم تسجيل التوقف للماكينة ${payload.machine_id}` : `Downtime logged for ${payload.machine_id}`);
      fetchSuite({ force: true });
    } catch (err) {
      notify(err.message);
    }
  };

  const handleUpdateWorkOrder = async (machineId, payload) => {
    try {
      await api.updateWorkOrder(machineId, payload);
      notify(isAr ? `تم تحديث أمر الشغل للماكينة ${machineId}` : `Work order updated for ${machineId}`);
      fetchSuite({ force: true });
    } catch (err) {
      notify(err.message);
    }
  };

  const handleCreateCmms = async (payload) => {
    try {
      await api.createCmmsOrder(payload);
      notify(isAr ? 'تم إنشاء أمر صيانة جديد في CMMS' : 'CMMS work order created');
      fetchSuite({ force: true });
    } catch (err) {
      notify(err.message);
    }
  };

  const handleUpdateCmmsStatus = async (orderId, status) => {
    try {
      await api.updateCmmsStatus(orderId, status);
      notify(isAr ? `تم تحديث حالة الأمر إلى ${status}` : `CMMS order updated to ${status}`);
      fetchSuite({ force: true });
    } catch (err) {
      notify(err.message);
    }
  };

  const handleSendControlCommand = async (payload) => {
    try {
      const res = await api.sendControlCommand(payload);
      notify(`${res.command.status}: ${res.command.interlock_check}`);
      fetchSuite({ force: true });
    } catch (err) {
      notify(err.message);
    }
  };

  const handleRegisterErp = async (payload) => {
    try {
      await api.registerErpConnector(payload);
      notify(isAr ? `تم حفظ موصل ${payload.erp_type}` : `${payload.erp_type} connector saved`);
      fetchSuite({ force: true });
    } catch (err) {
      notify(err.message);
    }
  };

  const handleTriggerErpSync = async (connId) => {
    try {
      const res = await api.triggerErpSync(connId);
      notify(`${res.sync_log.status}: ${res.sync_log.detail}`);
      fetchSuite({ force: true });
    } catch (err) {
      notify(err.message);
    }
  };

  const handleAskAi = async (question) => {
    try {
      return await api.askAiAssistant(question);
    } catch (err) {
      notify(err.message);
      return null;
    }
  };

  const handleChangeRoiInputs = (next) => {
    setRoiInputs(next);
    fetchRoi(next);
  };

  const machines = suite?.machines || [];
  const activeBranch = useMemo(
    () => (suite?.factories || []).find((f) => f.active) || (suite?.factories || [])[0] || null,
    [suite]
  );
  const activeAlarms = suite?.alarms_center?.active_alarms || [];
  const unackedCount = useMemo(() => activeAlarms.filter((a) => !a.acknowledged).length, [activeAlarms]);
  const plcLiveCount = useMemo(() => machines.filter((m) => m.data_quality === 'LIVE_VALID').length, [machines]);
  const currentNav = findNavItem(activePage);

  if (authChecking) {
    return (
      <div className={`sf-login-shell theme-${theme}`} dir={isAr ? 'rtl' : 'ltr'}>
        <EmptyState message={isAr ? 'جاري التحقق من جلسة المستخدم...' : 'Verifying active session...'} />
      </div>
    );
  }

  if (!currentUser) {
    return (
      <LoginPage
        initialized={authInitialized}
        branchId={authBranchId}
        lang={lang}
        theme={theme}
        onToggleLang={() => setLang(isAr ? 'en' : 'ar')}
        onToggleTheme={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
        onLogin={handleLogin}
        onBootstrap={handleBootstrap}
      />
    );
  }

  return (
    <div
      className={`sf-shell theme-${theme} ${sidebarCollapsed ? 'is-collapsed' : ''}`}
      dir={isAr ? 'rtl' : 'ltr'}
    >
      {toast && <div className="sf-toast">{toast}</div>}
      {mobileMenuOpen && (
        <div
          className="sf-mobile-backdrop"
          onClick={() => setMobileMenuOpen(false)}
          aria-hidden="true"
        />
      )}

      <Sidebar
        activePage={activePage}
        onSelectPage={(pageId) => navigate(pageId)}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        unackedAlarmsCount={unackedCount}
        lang={lang}
      />

      <div className="sf-main">
        <Topbar
          activeBranch={activeBranch}
          onOpenBranchesAdmin={() => navigate('admin', 'branches')}
          currentUser={currentUser}
          onLogout={handleLogout}
          health={suite?.health}
          wsConnected={wsConnected}
          plcLiveCount={plcLiveCount}
          totalMachines={machines.length}
          clockNow={clockNow}
          lang={lang}
          onToggleLang={() => setLang(isAr ? 'en' : 'ar')}
          theme={theme}
          onToggleTheme={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
          onOpenMobileMenu={() => setMobileMenuOpen((o) => !o)}
        />

        <main className="sf-content">
          <PageHeader
            title={isAr ? currentNav.title_ar : currentNav.title_en}
            subtitle={isAr ? currentNav.subtitle_ar : currentNav.subtitle_en}
          />

          {loadError && (
            <NoticeBanner
              tone="err"
              title={isAr ? 'تعذر الاتصال بالخادم الخلفي (Backend API)' : 'Backend API Connection Error'}
              action={
                <button
                  type="button"
                  className="sf-btn sf-btn-ghost sf-btn-sm"
                  onClick={() => fetchSuite({ force: true })}
                >
                  {isAr ? 'إعادة المحاولة' : 'Retry'}
                </button>
              }
            >
              {loadError}
            </NoticeBanner>
          )}

          {loading && !suite ? (
            <EmptyState message={isAr ? 'جاري تحميل بيانات عقدة المصنع...' : 'Loading factory node data...'} />
          ) : (
            <>
              {activePage === 'dashboard' && (
                <DashboardPage
                  suite={suite}
                  lang={lang}
                  onOpenMachine={(mId) => navigate('machines', 'profile', mId)}
                  onNavigate={navigate}
                  onOpenDowntimeModal={setDowntimeModalMachine}
                />
              )}

              {activePage === 'machines' && (
                <MachinesPage
                  suite={suite}
                  lang={lang}
                  activeTab={activeTab}
                  onChangeTab={(t) => navigate('machines', t, selectedMachineId)}
                  selectedMachineId={selectedMachineId}
                  onSelectMachine={(mId) => {
                    setSelectedMachineId(mId);
                    navigate('machines', activeTab || 'profile', mId);
                  }}
                  onOpenDowntimeModal={setDowntimeModalMachine}
                />
              )}

              {activePage === 'production' && (
                <ProductionOeePage
                  suite={suite}
                  lang={lang}
                  activeTab={activeTab}
                  onChangeTab={(t) => navigate('production', t)}
                  onOpenWorkOrderModal={setWorkOrderModalMachine}
                  onOpenDowntimeModal={setDowntimeModalMachine}
                />
              )}

              {activePage === 'energy' && (
                <EnergyPage
                  suite={suite}
                  lang={lang}
                  activeTab={activeTab}
                  onChangeTab={(t) => navigate('energy', t)}
                />
              )}

              {activePage === 'maintenance' && (
                <MaintenanceAssetsPage
                  suite={suite}
                  lang={lang}
                  activeTab={activeTab}
                  onChangeTab={(t) => navigate('maintenance', t)}
                  onCreateCmms={handleCreateCmms}
                  onUpdateCmmsStatus={handleUpdateCmmsStatus}
                />
              )}

              {activePage === 'alarms' && (
                <AlarmsPage
                  suite={suite}
                  lang={lang}
                  activeTab={activeTab}
                  onChangeTab={(t) => navigate('alarms', t)}
                  onAckAlert={handleAckAlert}
                />
              )}

              {activePage === 'reports' && (
                <ReportsPage
                  suite={suite}
                  lang={lang}
                  activeTab={activeTab}
                  onChangeTab={(t) => navigate('reports', t)}
                  roiInputs={roiInputs}
                  roiResult={roiResult}
                  onChangeRoiInputs={handleChangeRoiInputs}
                />
              )}

              {activePage === 'ai' && (
                <AiAssistantPage
                  suite={suite}
                  lang={lang}
                  onAskAi={handleAskAi}
                  onNavigate={navigate}
                />
              )}

              {activePage === 'control' && (
                <ControlCenterPage
                  suite={suite}
                  lang={lang}
                  onSendControlCommand={handleSendControlCommand}
                />
              )}

              {activePage === 'integrations' && (
                <IntegrationsPage
                  suite={suite}
                  lang={lang}
                  activeTab={activeTab}
                  onChangeTab={(t) => navigate('integrations', t)}
                  onRegisterErp={handleRegisterErp}
                  onTriggerSync={handleTriggerErpSync}
                />
              )}

              {activePage === 'admin' && (
                <AdminSettingsPage
                  suite={suite}
                  currentUser={currentUser}
                  lang={lang}
                  activeTab={activeTab}
                  onChangeTab={(t) => navigate('admin', t)}
                  onNotify={notify}
                />
              )}
            </>
          )}
        </main>
      </div>

      <DowntimeModal
        machine={downtimeModalMachine}
        reasonCatalog={suite?.alarms_center?.reason_catalog}
        onClose={() => setDowntimeModalMachine(null)}
        onSubmit={handleLogDowntime}
        lang={lang}
      />

      <WorkOrderModal
        machine={workOrderModalMachine}
        onClose={() => setWorkOrderModalMachine(null)}
        onSubmit={handleUpdateWorkOrder}
        lang={lang}
      />
    </div>
  );
}
