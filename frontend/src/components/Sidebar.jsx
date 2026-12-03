import { NAV_GROUPS } from '../config/navigation';

export function Sidebar({
  activePage,
  onSelectPage,
  collapsed,
  onToggleCollapse,
  mobileOpen,
  onCloseMobile,
  unackedAlarmsCount,
  lang,
}) {
  const isAr = lang === 'ar';

  return (
    <aside className={`sf-sidebar ${mobileOpen ? 'mobile-open' : ''}`}>
      <div className="sf-brand">
        <div className="sf-logo">SF</div>
        {!collapsed && (
          <div className="sf-brand-text">
            <strong>SMART FACTORY</strong>
            <small>{isAr ? 'عقدة إدارة الفرع المحلي' : 'On-Prem Branch Node'}</small>
          </div>
        )}
        <button
          type="button"
          className="sf-collapse-btn"
          onClick={onToggleCollapse}
          title={isAr ? 'طي / توسيع القائمة' : 'Collapse / Expand'}
        >
          {collapsed ? '⇔' : '⇤'}
        </button>
      </div>

      <nav className="sf-nav" aria-label={isAr ? 'التنقل الرئيسي' : 'Primary Navigation'}>
        {NAV_GROUPS.map((group) => (
          <div key={group.id}>
            {!collapsed && (
              <div className="sf-nav-group-label">{isAr ? group.label_ar : group.label_en}</div>
            )}
            <div className="sf-nav-list">
              {group.items.map((item) => {
                const isActive = activePage === item.id;
                const showBadge = item.hasAlarmBadge && unackedAlarmsCount > 0;
                return (
                  <button
                    key={item.id}
                    type="button"
                    className={`sf-nav-item ${isActive ? 'active' : ''}`}
                    title={isAr ? item.title_ar : item.title_en}
                    onClick={() => {
                      onSelectPage(item.id);
                      onCloseMobile();
                    }}
                  >
                    <span className="sf-nav-icon">{item.icon}</span>
                    {!collapsed && (
                      <>
                        <span className="sf-nav-title">
                          {isAr ? item.title_ar : item.title_en}
                        </span>
                        {showBadge && <span className="sf-nav-badge">{unackedAlarmsCount}</span>}
                      </>
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {!collapsed && (
        <div className="sf-sidebar-footer">
          <div className="sf-ot-pill">
            <span>🔒 {isAr ? 'حماية PLC' : 'PLC Boundary'}</span>
            <span>Read-Only</span>
          </div>
        </div>
      )}
    </aside>
  );
}
