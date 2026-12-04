import { useCallback, useEffect, useState } from 'react';
import {
  DataSourceBadge,
  NoticeBanner,
  StatusBadge,
  TabBar,
} from '../components/UiPrimitives';
import { api } from '../services/api';
import { fmt } from '../utils/format';

const TABS = [
  { id: 'branches', ar: 'الفروع المحلية والمواقع', en: 'On-Prem Branches' },
  { id: 'health', ar: 'صحة العقدة و Store-and-Forward', en: 'Node Health & Spool' },
  { id: 'security', ar: 'المستخدمون والصلاحيات (RBAC)', en: 'Users, RBAC & Password' },
];

export function AdminSettingsPage({ suite, currentUser, lang, activeTab, onChangeTab, onNotify }) {
  const isAr = lang === 'ar';
  const health = suite?.health || {};
  const oee = suite?.oee || {};
  const factories = suite?.factories || [];
  const tab = TABS.some((t) => t.id === activeTab) ? activeTab : 'branches';
  const canManageUsers = (currentUser?.permissions || []).includes('user:manage');

  const [users, setUsers] = useState([]);
  const [roles, setRoles] = useState(['operator', 'maintenance_tech', 'production_eng', 'plant_manager', 'system_admin']);
  const [newUser, setNewUser] = useState({
    username: '',
    full_name: '',
    role: 'operator',
    password: '',
    branch_id: currentUser?.branch_id || 'f1',
    scope: 'branch',
  });
  const [pwForm, setPwForm] = useState({ current_password: '', new_password: '' });
  const [busy, setBusy] = useState(false);
  const [runtime, setRuntime] = useState(null);

  const loadRuntime = useCallback(async () => {
    try {
      const res = await fetch('/api/v1/system/runtime', {
        credentials: 'include',
        headers: { 'X-Requested-With': 'SmartFactory' },
      });
      if (res.ok) {
        setRuntime(await res.json());
      }
    } catch {
      // handled gracefully
    }
  }, []);

  const loadUsers = useCallback(async () => {
    if (!canManageUsers) return;
    try {
      const data = await api.listUsers();
      setUsers(data.users || []);
      if (data.roles?.length) setRoles(data.roles);
    } catch {
      // handled gracefully
    }
  }, [canManageUsers]);

  useEffect(() => {
    if (tab === 'security' && canManageUsers) {
      loadUsers();
    }
    if (tab === 'health') {
      loadRuntime();
    }
  }, [tab, canManageUsers, loadUsers, loadRuntime]);

  const handleCreateUser = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api.createUser(newUser);
      onNotify(isAr ? `تم إنشاء المستخدم ${newUser.username}` : `User ${newUser.username} created`);
      setNewUser({
        username: '',
        full_name: '',
        role: 'operator',
        password: '',
        branch_id: currentUser?.branch_id || 'f1',
        scope: 'branch',
      });
      loadUsers();
    } catch (err) {
      onNotify(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleToggleActive = async (u) => {
    try {
      await api.updateUser(u.id, { is_active: !u.is_active });
      onNotify(
        isAr
          ? `تم ${u.is_active ? 'تعطيل' : 'تفعيل'} حساب ${u.username}`
          : `${u.username} ${u.is_active ? 'disabled' : 'enabled'}`
      );
      loadUsers();
    } catch (err) {
      onNotify(err.message);
    }
  };

  const handleChangePassword = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api.changePassword(pwForm);
      onNotify(isAr ? 'تم تغيير كلمة المرور وإلغاء الجلسات الأخرى بنجاح' : 'Password updated and other sessions revoked');
      setPwForm({ current_password: '', new_password: '' });
    } catch (err) {
      onNotify(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <TabBar tabs={TABS} activeTab={tab} onChange={onChangeTab} lang={lang} />

      {tab === 'branches' && (
        <div className="sf-stack" style={{ gap: 16 }}>
          <NoticeBanner
            tone="info"
            title={isAr ? 'إدارة الفروع والتبديل الفعلي غير منفذين بعد — تعمل هذه الواجهة على عقدة الفرع المحلي الحالية فقط' : 'Multi-Branch Switching Not Implemented Yet — Connected to Local Branch Node Only'}
            action={<DataSourceBadge type="NOT_CONFIGURED" lang={lang} customLabel={isAr ? 'التبديل متعدد الفروع قيد التخطيط' : 'Multi-Branch Planned'} />}
          >
            {isAr
              ? 'وفق المعمارية المعتمدة (On-Premises)، يمتلك كل فرع خادمًا محليًا مستقلاً (Branch Server) بقاعدة بياناته وNode-RED وMosquitto. تعرض هذه الواجهة حاليًا بيانات العقدة المحلية النشطة (f1) فقط، بينما سيتم تفعيل الربط والمزامنة المركزية بين الفروع في المراحل القادمة.'
              : 'Per the approved on-premises architecture, each branch operates on its own autonomous Branch Server. This UI currently serves the active local node (f1) only; central cross-branch aggregation and switching will be implemented in a future phase.'}
          </NoticeBanner>

          <div className="sf-grid-2">
            {factories.map((f) => (
              <div key={`${f.factory_id}-${f.site_id}`} className="sf-card">
                <div className="sf-row-between">
                  <strong>{isAr ? f.factory_name_ar : f.factory_name_en}</strong>
                  <StatusBadge
                    label={f.active ? (isAr ? 'العقدة المحلية النشطة' : 'LOCAL NODE ACTIVE') : (isAr ? 'غير مهيأ (مستقبلي)' : 'NOT CONFIGURED')}
                    tone={f.active ? 'running' : 'offline'}
                  />
                </div>
                <p className="txt-muted" style={{ margin: 0, fontSize: 13 }}>
                  {isAr ? f.site_name_ar : f.site_name_en}
                </p>
                <span className="txt-muted" style={{ fontSize: 12 }}>
                  {f.location_city} · {f.timezone} · Branch ID: <code>{f.factory_id}</code>
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === 'health' && (() => {
        const svcMap = runtime?.services || health.services || {};
        const pool = runtime?.db_pool || health.db_pool || {};
        const sp = runtime?.edge_spool || health.edge_spool || {};
        const overall = runtime?.runtime_status || health.runtime_status || 'UNAVAILABLE';
        const mSources = runtime?.machine_sources || [];
        const toneOf = (st) => (st === 'HEALTHY' ? 'running' : st === 'RECOVERING' || st === 'DEGRADED' ? 'idle' : 'fault');
        return (
          <div className="sf-stack" style={{ gap: 16 }}>
            <section className="sf-card">
              <div className="sf-card-head">
                <div>
                  <h2>{isAr ? 'حالة الخدمات التشغيلية و Store-and-Forward (Phase 3C)' : 'Operational Service Health & Store-and-Forward (Phase 3C)'}</h2>
                </div>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                  <StatusBadge label={overall} tone={toneOf(overall)} />
                  <button type="button" className="sf-btn sf-btn-ghost sf-btn-sm" onClick={loadRuntime}>
                    {isAr ? 'تحديث' : 'Refresh'}
                  </button>
                </div>
              </div>
              <div className="sf-kv-list">
                <div className="sf-kv-row">
                  <span>Backend API ({health.version || '—'})</span>
                  <StatusBadge label={svcMap.backend?.status || 'HEALTHY'} tone={toneOf(svcMap.backend?.status || 'HEALTHY')} />
                </div>
                <div className="sf-kv-row">
                  <span>PostgreSQL 16 Pool</span>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <span className="txt-muted" style={{ fontSize: 12 }} dir="ltr">
                      {pool.pooled ? `pool ${pool.pool_available}/${pool.pool_size} (max ${pool.max_size})` : 'direct'} · {fmt(oee.samples, 0)} rows
                    </span>
                    <StatusBadge label={svcMap.postgres?.status || 'UNAVAILABLE'} tone={toneOf(svcMap.postgres?.status)} />
                  </div>
                </div>
                <div className="sf-kv-row">
                  <span>Mosquitto MQTTS 8883</span>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <span className="txt-muted" style={{ fontSize: 12 }} dir="ltr">
                      {svcMap.mqtt?.last_rx_at ? `last rx: ${String(svcMap.mqtt.last_rx_at).slice(11, 19)}Z` : 'no rx yet'} · disconnects: {svcMap.mqtt?.disconnects || 0}
                    </span>
                    <StatusBadge label={svcMap.mqtt?.status || 'UNAVAILABLE'} tone={toneOf(svcMap.mqtt?.status)} />
                  </div>
                </div>
                <div className="sf-kv-row">
                  <span>Node-RED Edge Gateway (Auth Protected)</span>
                  <StatusBadge label={svcMap.nodered?.status || 'UNAVAILABLE'} tone={toneOf(svcMap.nodered?.status)} />
                </div>
                <div className="sf-kv-row">
                  <span>SQLite Store-and-Forward Spool</span>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <span className="txt-muted" style={{ fontSize: 12 }} dir="ltr">
                      {fmt(sp.total_pending ?? health.spool_pending ?? 0, 0)} / {fmt(sp.max_rows || 50000, 0)} ({fmt(sp.capacity_pct || 0, 1)}%)
                      {sp.oldest_pending_age_sec != null ? ` · oldest: ${fmt(sp.oldest_pending_age_sec, 0)}s` : ''}
                      {sp.dead_letter_count > 0 ? ` · dead-letter: ${sp.dead_letter_count}` : ''}
                    </span>
                    <StatusBadge label={sp.status || 'HEALTHY'} tone={toneOf(sp.status || 'HEALTHY')} />
                  </div>
                </div>
                <div className="sf-kv-row">
                  <span>{isAr ? 'آخر تفريغ ناجح لـ Spool / مهلة Watchdog' : 'Last Spool Flush / Watchdog Timeout'}</span>
                  <b dir="ltr">
                    {sp.last_flush_at ? `${String(sp.last_flush_at).slice(11, 19)}Z (+${sp.last_flush_delivered || 0})` : 'idle'} · {health.plc_watchdog_timeout_sec || 15}s
                  </b>
                </div>
              </div>
            </section>

            {mSources.length > 0 && (
              <section className="sf-card">
                <div className="sf-card-head">
                  <div>
                    <h2>{isAr ? 'حالة مصادر بيانات الماكينات (الفرع الحالي)' : 'Machine Data Source Connectivity (Local Branch)'}</h2>
                  </div>
                </div>
                <div className="sf-table-wrap">
                  <table className="sf-table">
                    <thead>
                      <tr>
                        <th>{isAr ? 'الماكينة' : 'Machine'}</th>
                        <th>{isAr ? 'المصدر' : 'Source'}</th>
                        <th>{isAr ? 'الحالة' : 'State'}</th>
                        <th>{isAr ? 'آخر استقبال (UTC)' : 'Last RX (UTC)'}</th>
                        <th>{isAr ? 'الاتصال' : 'Connectivity'}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {mSources.map((ms) => (
                        <tr key={ms.machine_id}>
                          <td><span className="sf-code-pill">{ms.machine_id}</span></td>
                          <td><code>{ms.data_source}</code></td>
                          <td>{ms.state_desc}</td>
                          <td dir="ltr">{String(ms.last_rx_at).slice(11, 19)}Z ({fmt(ms.age_sec, 0)}s)</td>
                          <td><StatusBadge label={ms.status} tone={toneOf(ms.status)} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
          </div>
        );
      })()}

      {tab === 'security' && (
        <div className="sf-stack" style={{ gap: 16 }}>
          <NoticeBanner
            tone="ok"
            title={isAr ? 'نظام المصادقة الحقيقي مفعل (Phase 3A)' : 'Database-Backed Session Authentication Active'}
          >
            {isAr
              ? `أنت مسجل الدخول حاليًا باسم ${currentUser?.username} بدور (${currentUser?.role}) على الفرع (${currentUser?.branch_id}). جميع واجهات API محمية بمبدأ Deny-by-Default.`
              : `Signed in as ${currentUser?.username} (${currentUser?.role}) on branch (${currentUser?.branch_id}). All APIs enforce Deny-by-Default RBAC.`}
          </NoticeBanner>

          <div className="sf-grid-2">
            <section className="sf-card">
              <div className="sf-card-head">
                <div>
                  <h2>{isAr ? 'تغيير كلمة المرور لحسابك' : 'Change Your Password'}</h2>
                </div>
              </div>
              <form className="sf-form" onSubmit={handleChangePassword}>
                <label className="sf-field">
                  <span>{isAr ? 'كلمة المرور الحالية' : 'Current Password'}</span>
                  <input
                    type="password"
                    required
                    value={pwForm.current_password}
                    onChange={(e) => setPwForm({ ...pwForm, current_password: e.target.value })}
                  />
                </label>
                <label className="sf-field">
                  <span>{isAr ? 'كلمة المرور الجديدة (8 أحرف على الأقل)' : 'New Password (min 8 chars)'}</span>
                  <input
                    type="password"
                    required
                    minLength={8}
                    value={pwForm.new_password}
                    onChange={(e) => setPwForm({ ...pwForm, new_password: e.target.value })}
                  />
                </label>
                <button type="submit" className="sf-btn sf-btn-primary" disabled={busy}>
                  {busy ? '...' : isAr ? 'تحديث كلمة المرور' : 'Update Password'}
                </button>
              </form>
            </section>

            {canManageUsers && (
              <section className="sf-card">
                <div className="sf-card-head">
                  <div>
                    <h2>{isAr ? 'إنشاء مستخدم جديد (مسؤول النظام)' : 'Create New User (Admin)'}</h2>
                  </div>
                </div>
                <form className="sf-form" onSubmit={handleCreateUser}>
                  <div className="sf-grid-2">
                    <label className="sf-field">
                      <span>{isAr ? 'اسم المستخدم' : 'Username'}</span>
                      <input
                        type="text"
                        required
                        value={newUser.username}
                        onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
                      />
                    </label>
                    <label className="sf-field">
                      <span>{isAr ? 'الدور (Role)' : 'Role'}</span>
                      <select
                        value={newUser.role}
                        onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}
                      >
                        {roles.map((r) => (
                          <option key={r} value={r}>{r}</option>
                        ))}
                      </select>
                    </label>
                  </div>
                  <label className="sf-field">
                    <span>{isAr ? 'الاسم الكامل' : 'Full Name'}</span>
                    <input
                      type="text"
                      required
                      value={newUser.full_name}
                      onChange={(e) => setNewUser({ ...newUser, full_name: e.target.value })}
                    />
                  </label>
                  <label className="sf-field">
                    <span>{isAr ? 'كلمة المرور المبدئية (8 أحرف على الأقل)' : 'Initial Password (min 8 chars)'}</span>
                    <input
                      type="password"
                      required
                      minLength={8}
                      value={newUser.password}
                      onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                    />
                  </label>
                  <button type="submit" className="sf-btn sf-btn-primary" disabled={busy}>
                    {busy ? '...' : isAr ? '+ إنشاء الحساب' : '+ Create Account'}
                  </button>
                </form>
              </section>
            )}
          </div>

          {canManageUsers && (
            <section className="sf-card">
              <div className="sf-card-head">
                <div>
                  <h2>{isAr ? 'حسابات المستخدمين المسجلة في PostgreSQL' : 'Registered Users (PostgreSQL)'}</h2>
                </div>
              </div>
              <div className="sf-table-wrap">
                <table className="sf-table">
                  <thead>
                    <tr>
                      <th>{isAr ? 'اسم المستخدم' : 'Username'}</th>
                      <th>{isAr ? 'الاسم' : 'Full Name'}</th>
                      <th>{isAr ? 'الدور' : 'Role'}</th>
                      <th>{isAr ? 'الفرع / النطاق' : 'Branch / Scope'}</th>
                      <th>{isAr ? 'الحالة' : 'Status'}</th>
                      <th>{isAr ? 'إجراء' : 'Action'}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {users.map((u) => (
                      <tr key={u.id}>
                        <td><code>{u.username}</code></td>
                        <td>{u.full_name}</td>
                        <td><code>{u.role}</code></td>
                        <td className="mono">{u.branch_id} ({u.scope})</td>
                        <td>
                          <StatusBadge
                            label={u.is_active ? (isAr ? 'نشط' : 'ACTIVE') : (isAr ? 'معطل' : 'DISABLED')}
                            tone={u.is_active ? 'running' : 'fault'}
                          />
                        </td>
                        <td>
                          {u.id !== currentUser?.id && (
                            <button
                              type="button"
                              className="sf-btn sf-btn-ghost sf-btn-sm"
                              onClick={() => handleToggleActive(u)}
                            >
                              {u.is_active ? (isAr ? 'تعطيل' : 'Disable') : (isAr ? 'تفعيل' : 'Enable')}
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
