/**
 * Formatting helpers and unified industrial status & data-provenance metadata.
 */

export const MACHINE_STATES = {
  RUNNING: { ar: 'شغالة', en: 'RUNNING', tone: 'running', color: '#10b981' },
  IDLE: { ar: 'خاملة', en: 'IDLE', tone: 'idle', color: '#f59e0b' },
  FAULT: { ar: 'عطل', en: 'FAULT', tone: 'fault', color: '#ef4444' },
  DISCONNECTED: { ar: 'غير متصلة', en: 'OFFLINE', tone: 'offline', color: '#64748b' },
};

export const DATA_QUALITY = {
  LIVE_VALID: { ar: 'بث نشط', en: 'Live Stream', tone: 'running' },
  STALE_DATA: { ar: 'بيانات متأخرة', en: 'Stale', tone: 'idle' },
  OFFLINE: { ar: 'غير متصل', en: 'Offline', tone: 'offline' },
  NOT_CONFIGURED: { ar: 'غير مهيأ', en: 'Not Configured', tone: 'offline' },
};

export const DATA_PROVENANCE = {
  STREAM: {
    ar: 'بث MQTTS / محاكي Lab',
    en: 'MQTTS / Lab Simulator',
    tone: 'info',
  },
  DERIVED: {
    ar: 'قيمة مشتقة / تقديرية',
    en: 'Derived / Estimated',
    tone: 'demo',
  },
  IN_MEMORY: {
    ar: 'تخزين مؤقت بالذاكرة',
    en: 'In-Memory Only',
    tone: 'idle',
  },
  STUB: {
    ar: 'محاكاة (غير متصل فعليًا)',
    en: 'Simulated (Not Connected)',
    tone: 'demo',
  },
  NOT_CONFIGURED: {
    ar: 'غير مهيأ',
    en: 'Not Configured',
    tone: 'offline',
  },
};

export function fmt(val, digits = 0) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) {
    return '—';
  }
  return Number(val).toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function fmtTime(isoStr) {
  if (!isoStr) return '—';
  try {
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleTimeString('en-GB', { hour12: false });
  } catch {
    return String(isoStr);
  }
}

export function getMachineStateMeta(stateDesc) {
  const key = String(stateDesc || 'IDLE').toUpperCase();
  return MACHINE_STATES[key] || MACHINE_STATES.IDLE;
}

export function getDataQualityMeta(dq) {
  return DATA_QUALITY[dq] || DATA_QUALITY.NOT_CONFIGURED;
}
