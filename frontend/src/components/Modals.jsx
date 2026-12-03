import { useEffect, useState } from 'react';

export function DowntimeModal({ machine, reasonCatalog, onClose, onSubmit, lang }) {
  const isAr = lang === 'ar';
  const [reasonCode, setReasonCode] = useState('MOLD_CHANGE');
  const [downtimeType, setDowntimeType] = useState('UNPLANNED');
  const [durationMin, setDurationMin] = useState(15);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (reasonCatalog?.length) setReasonCode(reasonCatalog[0].code);
  }, [reasonCatalog]);

  if (!machine) return null;

  const handleFormSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await onSubmit({
        machine_id: machine.machine_id,
        reason_code: reasonCode,
        downtime_type: downtimeType,
        work_order_code: machine.order_code || '',
        duration_min: Number(durationMin) || 15,
        note,
      });
      setNote('');
      onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sf-modal-backdrop" onClick={onClose}>
      <div className="sf-modal" onClick={(e) => e.stopPropagation()}>
        <h3>
          {isAr
            ? `تسجيل سبب توقف — ${machine.machine_id}`
            : `Log Downtime — ${machine.machine_id}`}
        </h3>
        <form className="sf-form" onSubmit={handleFormSubmit}>
          <div className="sf-grid-2">
            <label className="sf-field">
              <span>{isAr ? 'تصنيف التوقف' : 'Downtime Type'}</span>
              <select value={downtimeType} onChange={(e) => setDowntimeType(e.target.value)}>
                <option value="UNPLANNED">{isAr ? 'غير مخطط (Unplanned)' : 'Unplanned Downtime'}</option>
                <option value="PLANNED">{isAr ? 'مخطط (Planned)' : 'Planned Downtime'}</option>
              </select>
            </label>
            <label className="sf-field">
              <span>{isAr ? 'المدة (بالدقائق)' : 'Duration (Minutes)'}</span>
              <input
                type="number"
                min="1"
                max="720"
                value={durationMin}
                onChange={(e) => setDurationMin(e.target.value)}
              />
            </label>
          </div>
          <label className="sf-field">
            <span>{isAr ? 'سبب التوقف' : 'Downtime Reason'}</span>
            <select value={reasonCode} onChange={(e) => setReasonCode(e.target.value)}>
              {(reasonCatalog || []).map((r) => (
                <option key={r.code} value={r.code}>
                  {r.label_ar}
                </option>
              ))}
            </select>
          </label>
          <label className="sf-field">
            <span>{isAr ? 'ملاحظة المشغل' : 'Operator Note'}</span>
            <input type="text" value={note} onChange={(e) => setNote(e.target.value)} />
          </label>
          <div className="sf-row-between">
            <button type="submit" className="sf-btn sf-btn-primary" disabled={busy}>
              {busy ? '...' : isAr ? 'حفظ التوقف' : 'Save Downtime'}
            </button>
            <button type="button" className="sf-btn sf-btn-ghost" onClick={onClose}>
              {isAr ? 'إلغاء' : 'Cancel'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export function WorkOrderModal({ machine, onClose, onSubmit, lang }) {
  const isAr = lang === 'ar';
  const [form, setForm] = useState({
    order_code: '',
    product_name: '',
    target_qty: 7500,
    ideal_cycle_ms: 4000,
    unit_value_egp: 3.5,
    downtime_hour_cost_egp: 6500,
  });
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (machine) {
      setForm({
        order_code: machine.order_code || '',
        product_name: machine.product_name || '',
        target_qty: machine.target_qty || 7500,
        ideal_cycle_ms: machine.ideal_cycle_ms || 4000,
        unit_value_egp: machine.unit_value_egp || 3.5,
        downtime_hour_cost_egp: machine.downtime_hour_cost_egp || 6500,
      });
    }
  }, [machine]);

  if (!machine) return null;

  const handleFormSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await onSubmit(machine.machine_id, {
        order_code: form.order_code,
        product_name: form.product_name,
        target_qty: Number(form.target_qty) || 7000,
        ideal_cycle_ms: Number(form.ideal_cycle_ms) || 4000,
        unit_value_egp: Number(form.unit_value_egp) || 3.5,
        downtime_hour_cost_egp: Number(form.downtime_hour_cost_egp) || 6500,
      });
      onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sf-modal-backdrop" onClick={onClose}>
      <div className="sf-modal" onClick={(e) => e.stopPropagation()}>
        <h3>
          {isAr
            ? `تعديل أمر الشغل — ${machine.machine_id}`
            : `Edit Work Order — ${machine.machine_id}`}
        </h3>
        <form className="sf-form" onSubmit={handleFormSubmit}>
          <div className="sf-grid-2">
            <label className="sf-field">
              <span>{isAr ? 'رقم أمر الشغل' : 'Order Code'}</span>
              <input
                type="text"
                required
                value={form.order_code}
                onChange={(e) => setForm({ ...form, order_code: e.target.value })}
              />
            </label>
            <label className="sf-field">
              <span>{isAr ? 'الكمية المستهدفة' : 'Target Qty'}</span>
              <input
                type="number"
                min="100"
                value={form.target_qty}
                onChange={(e) => setForm({ ...form, target_qty: e.target.value })}
              />
            </label>
            <label className="sf-field">
              <span>{isAr ? 'زمن الدورة القياسي (ms)' : 'Ideal Cycle (ms)'}</span>
              <input
                type="number"
                min="500"
                value={form.ideal_cycle_ms}
                onChange={(e) => setForm({ ...form, ideal_cycle_ms: e.target.value })}
              />
            </label>
            <label className="sf-field">
              <span>{isAr ? 'تكلفة ساعة التوقف (ج.م)' : 'Downtime Cost/hr (EGP)'}</span>
              <input
                type="number"
                min="100"
                value={form.downtime_hour_cost_egp}
                onChange={(e) => setForm({ ...form, downtime_hour_cost_egp: e.target.value })}
              />
            </label>
          </div>
          <label className="sf-field">
            <span>{isAr ? 'اسم المنتج' : 'Product Name'}</span>
            <input
              type="text"
              required
              value={form.product_name}
              onChange={(e) => setForm({ ...form, product_name: e.target.value })}
            />
          </label>
          <div className="sf-row-between">
            <button type="submit" className="sf-btn sf-btn-primary" disabled={busy}>
              {busy ? '...' : isAr ? 'حفظ التعديلات' : 'Save Changes'}
            </button>
            <button type="button" className="sf-btn sf-btn-ghost" onClick={onClose}>
              {isAr ? 'إلغاء' : 'Cancel'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
