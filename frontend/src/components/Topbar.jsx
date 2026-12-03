export function Topbar({
  activeBranch,
  onOpenBranchesAdmin,
  currentUser,
  onLogout,
  health,
  wsConnected,
  plcLiveCount,
  totalMachines,
  clockNow,
  lang,
  onToggleLang,
  theme,
  onToggleTheme,
  onOpenMobileMenu,
}) {
  const isAr = lang === 'ar';
  const dbOk = health?.database === 'up';
  const mqttOk = health?.mqtt === 'connected';

  const branchLabel = activeBranch
    ? isAr
      ? activeBranch.factory_name_ar
      : activeBranch.factory_name_en
    : isAr
      ? 'عقدة الفرع المحلي (f1)'
      : 'Local Branch Node (f1)';

  return (
    <header className="sf-topbar">
      <div className="sf-topbar-left">
        <button
          type="button"
          className="sf-mobile-menu-btn"
          onClick={onOpenMobileMenu}
          aria-label="Menu"
        >
          ☰
        </button>

        {/* Static read-only indicator — no fake multi-branch switching */}
        <button
          type="button"
          className="sf-branch-indicator"
          onClick={onOpenBranchesAdmin}
          title={
            isAr
              ? 'هذا الفرع يعمل كعقدة محلية مستقلة — التبديل بين الفروع المتعددة قيد التطوير للمراحل القادمة'
              : 'Running on local autonomous branch node — multi-branch switching is planned for a future phase'
          }
        >
          <span className="sf-branch-dot" />
          <span className="sf-branch-name">{branchLabel}</span>
          <span className="sf-branch-tag">
            {isAr ? 'عقدة محلية' : 'Local Node'}
          </span>
        </button>
      </div>

      <div className="sf-topbar-center">
        <span className={`sf-status-chip ${dbOk ? 'ok' : 'err'}`} title="PostgreSQL & FastAPI">
          <span className="dot" />
          <span>{isAr ? 'النظام' : 'API/DB'}</span>
        </span>
        <span className={`sf-status-chip ${mqttOk ? 'ok' : 'warn'}`} title="Mosquitto MQTTS 8883">
          <span className="dot" />
          <span dir="ltr">MQTTS</span>
        </span>
        <span className={`sf-status-chip ${wsConnected ? 'ok' : 'warn'}`} title="Live WebSocket">
          <span className="dot" />
          <span dir="ltr">
            {plcLiveCount}/{totalMachines || 0} {wsConnected ? 'WS' : 'Poll'}
          </span>
        </span>
      </div>

      <div className="sf-topbar-right">
        <div className="sf-clock" dir="ltr">
          <strong>{clockNow.toLocaleTimeString('en-GB', { hour12: false })}</strong>
          <span>{clockNow.toLocaleDateString('en-GB')}</span>
        </div>

        <button type="button" className="sf-icon-btn" onClick={onToggleLang}>
          {isAr ? 'EN' : 'عربي'}
        </button>
        <button type="button" className="sf-icon-btn" onClick={onToggleTheme}>
          {theme === 'dark' ? '☀️' : '🌙'}
        </button>

        {currentUser && (
          <div className="sf-user-chip">
            <div style={{ lineHeight: 1.2 }}>
              <strong style={{ display: 'block', fontSize: 12 }}>{currentUser.username}</strong>
              <span className="txt-muted" style={{ fontSize: 10.5 }}>{currentUser.role}</span>
            </div>
            <button type="button" className="sf-icon-btn" onClick={onLogout} title={isAr ? 'تسجيل الخروج' : 'Sign Out'}>
              {isAr ? 'خروج' : 'Logout'}
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
