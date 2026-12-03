import { useState } from 'react';
import {
  DataSourceBadge,
  NoticeBanner,
  StatusBadge,
} from '../components/UiPrimitives';

export function ControlCenterPage({ suite, lang, onSendControlCommand }) {
  const isAr = lang === 'ar';
  const machines = suite?.machines || [];
  const control = suite?.control_center || { command_logs: [] };
  const health = suite?.health || {};

  const [form, setForm] = useState({
    machine_id: 'M-001',
    command_type: 'MES_SETPOINT_TARGET',
    target_parameter: 'IDEAL_CYCLE_TIME_MS',
    requested_value: '4000',
  });
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await onSendControlCommand(form);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <NoticeBanner
        tone="ok"
        title={isAr ? 'حد الأمان الصناعي: وضع القراءة فقط (Strict Read-Only PLC Boundary)' : 'Industrial Safety Boundary: Strict Read-Only PLC'}
        action={<StatusBadge label={control.global_interlock_mode || 'READ_ONLY'} tone="running" />}
      >
        {isAr
          ? 'لا يحتوي Backend على أي عميل كتابة إلى الـ PLC، ويتم حظر أوامر PLC_START/PLC_STOP/WRITE وتسجيلها في سجل التدقيق. أوامر MES Setpoint الحالية تُسجل في الذاكرة فقط كاختبار إشرافي.'
          : 'Backend contains zero PLC write drivers; PLC_START/PLC_STOP/WRITE requests are blocked and audited. Supervisory MES Setpoints are logged in-memory without touching PLC registers.'}
      </NoticeBanner>

      <div className="sf-grid-2">
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'اختبار قفل الأمان / معايرة إشرافية' : 'Interlock Verification / Supervisory Setpoint'}</h2>
            </div>
            <DataSourceBadge type="IN_MEMORY" lang={lang} />
          </div>

          <form className="sf-form" onSubmit={handleSubmit}>
            <label className="sf-field">
              <span>{isAr ? 'الماكينة' : 'Target Machine'}</span>
              <select
                value={form.machine_id}
                onChange={(e) => setForm({ ...form, machine_id: e.target.value })}
              >
                {machines.map((m) => (
                  <option key={m.machine_id} value={m.machine_id}>
                    {m.machine_id} ({m.profile?.control_mode})
                  </option>
                ))}
              </select>
            </label>
            <label className="sf-field">
              <span>{isAr ? 'نوع الأمر' : 'Command Type'}</span>
              <select
                value={form.command_type}
                onChange={(e) => setForm({ ...form, command_type: e.target.value })}
              >
                <option value="MES_SETPOINT_TARGET">{isAr ? 'مستهدف MES إشرافي (بدون كتابة PLC)' : 'MES Supervisory Setpoint (No PLC Write)'}</option>
                <option value="PLC_START">{isAr ? 'PLC_START (محظور بحماية Interlock)' : 'PLC_START (Blocked by Interlock)'}</option>
                <option value="PLC_STOP">{isAr ? 'PLC_STOP (محظور بحماية Interlock)' : 'PLC_STOP (Blocked by Interlock)'}</option>
                <option value="PLC_WRITE_REGISTER">{isAr ? 'كتابة مسجل Modbus/S7 (محظور)' : 'PLC_WRITE_REGISTER (Blocked)'}</option>
              </select>
            </label>
            <div className="sf-grid-2">
              <label className="sf-field">
                <span>{isAr ? 'المعامل' : 'Parameter'}</span>
                <input
                  type="text"
                  value={form.target_parameter}
                  onChange={(e) => setForm({ ...form, target_parameter: e.target.value })}
                />
              </label>
              <label className="sf-field">
                <span>{isAr ? 'القيمة' : 'Value'}</span>
                <input
                  type="text"
                  value={form.requested_value}
                  onChange={(e) => setForm({ ...form, requested_value: e.target.value })}
                />
              </label>
            </div>
            <button type="submit" className="sf-btn sf-btn-primary" disabled={busy}>
              {busy ? '...' : isAr ? 'التحقق من Interlock وتنفيذ الاختبار' : 'Verify Interlock & Log'}
            </button>
          </form>
        </section>

        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'حالة قناة الاتصال الصناعي' : 'OT Connectivity Status'}</h2>
            </div>
          </div>
          <div className="sf-kv-list">
            <div className="sf-kv-row"><span>Safety Mode</span><StatusBadge label={health.safety_mode || 'strict-read-only'} tone="running" /></div>
            <div className="sf-kv-row"><span>MQTT Broker (8883 TLS)</span><b>{health.mqtt || '—'}</b></div>
            <div className="sf-kv-row"><span>PLC Stale Watchdog</span><b>{health.plc_watchdog_timeout_sec || 15}s</b></div>
            <div className="sf-kv-row"><span>PLC Write Channel</span><StatusBadge label="DISABLED" tone="fault" /></div>
          </div>

          <div className="sf-table-wrap">
            <table className="sf-table">
              <thead>
                <tr>
                  <th>{isAr ? 'الماكينة' : 'Machine'}</th>
                  <th>{isAr ? 'الأمر' : 'Command'}</th>
                  <th>{isAr ? 'النتيجة' : 'Status'}</th>
                </tr>
              </thead>
              <tbody>
                {(control.command_logs || []).slice(0, 8).map((c) => (
                  <tr key={c.id}>
                    <td><b>{c.machine_id}</b></td>
                    <td><code>{c.command_type}</code></td>
                    <td>
                      <StatusBadge
                        label={c.status}
                        tone={c.status?.includes('BLOCKED') ? 'fault' : 'running'}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
}
