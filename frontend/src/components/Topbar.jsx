export function Topbar({
  factories,
  selectedFactory,
  onSelectFactory,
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

        <div className="sf-branch-select">
          <label htmlFor="branch-select">{isAr ? 'الفرع:' : 'Branch:'}</label>
          <select
            id="branch-select"
            value={selectedFactory}
            onChange={(e) => onSelectFactory(e.target.value)}
          >
            {(factories || []).map((f) => (
              <option key={f.factory_id} value={f.factory_id}>
                {isAr ? f.factory_name_ar : f.factory_name_en}
              </option>
            ))}
          </select>
        </div>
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
      </div>
    </header>
  );
}
