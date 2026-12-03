import { useState } from 'react';
import { NoticeBanner } from '../components/UiPrimitives';

export function LoginPage({
  initialized,
  branchId,
  lang,
  theme,
  onToggleLang,
  onToggleTheme,
  onLogin,
  onBootstrap,
}) {
  const isAr = lang === 'ar';
  const [username, setUsername] = useState('');
  const [fullName, setFullName] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    if (!initialized && password !== confirmPassword) {
      setError(isAr ? 'كلمتا المرور غير متطابقتين.' : 'Passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      if (!initialized) {
        await onBootstrap({ username, full_name: fullName, password });
      } else {
        await onLogin({ username, password });
      }
    } catch (err) {
      setError(err?.message || (isAr ? 'فشل تسجيل الدخول.' : 'Authentication failed.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={`sf-login-shell theme-${theme}`} dir={isAr ? 'rtl' : 'ltr'}>
      <div className="sf-login-card">
        <div className="sf-row-between" style={{ marginBottom: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <div className="sf-logo">SF</div>
            <div>
              <strong style={{ display: 'block', fontSize: 15 }}>SMART FACTORY</strong>
              <span className="txt-muted" style={{ fontSize: 11.5 }}>
                {isAr ? `عقدة الفرع المحلي (${branchId || 'f1'})` : `On-Premises Branch Node (${branchId || 'f1'})`}
              </span>
            </div>
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            <button type="button" className="sf-icon-btn" onClick={onToggleLang}>
              {isAr ? 'EN' : 'عربي'}
            </button>
            <button type="button" className="sf-icon-btn" onClick={onToggleTheme}>
              {theme === 'dark' ? '☀️' : '🌙'}
            </button>
          </div>
        </div>

        <h1 style={{ margin: '6px 0 4px', fontSize: 19 }}>
          {!initialized
            ? isAr
              ? 'إعداد أول حساب مسؤول للنظام'
              : 'First-Time System Admin Setup'
            : isAr
              ? 'تسجيل الدخول إلى المنصة الصناعية'
              : 'Sign In to Smart Factory'}
        </h1>
        <p className="txt-muted" style={{ margin: '0 0 14px', fontSize: 13 }}>
          {!initialized
            ? isAr
              ? 'لم يتم إنشاء أي مستخدمين بعد. أنشئ أول حساب system_admin لتأمين هذه العقدة المحلية.'
              : 'No user accounts exist yet. Create the initial system_admin account to secure this local branch node.'
            : isAr
              ? 'أدخل بيانات حسابك للوصول وفق صلاحيات دورك التشغيلي.'
              : 'Enter your credentials to access your role-authorized industrial workspace.'}
        </p>

        {error && (
          <div style={{ marginBottom: 12 }}>
            <NoticeBanner tone="err">{error}</NoticeBanner>
          </div>
        )}

        <form className="sf-form" onSubmit={handleSubmit}>
          <label className="sf-field">
            <span>{isAr ? 'اسم المستخدم' : 'Username'}</span>
            <input
              type="text"
              required
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder={isAr ? 'مثال: admin' : 'e.g. admin'}
            />
          </label>

          {!initialized && (
            <label className="sf-field">
              <span>{isAr ? 'الاسم الكامل' : 'Full Name'}</span>
              <input
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder={isAr ? 'مثال: م. أحمد — مدير النظام' : 'e.g. Plant System Administrator'}
              />
            </label>
          )}

          <label className="sf-field">
            <span>{isAr ? 'كلمة المرور' : 'Password'}</span>
            <input
              type="password"
              required
              minLength={initialized ? 1 : 8}
              autoComplete={initialized ? 'current-password' : 'new-password'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>

          {!initialized && (
            <label className="sf-field">
              <span>{isAr ? 'تأكيد كلمة المرور' : 'Confirm Password'}</span>
              <input
                type="password"
                required
                minLength={8}
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
              />
            </label>
          )}

          <button type="submit" className="sf-btn sf-btn-primary" disabled={busy}>
            {busy
              ? '...'
              : !initialized
                ? isAr
                  ? 'إنشاء حساب المسؤول والدخول'
                  : 'Create Admin & Sign In'
                : isAr
                  ? 'تسجيل الدخول'
                  : 'Sign In'}
          </button>
        </form>

        <div className="sf-login-foot">
          <span>🔒 {isAr ? 'جلسات محمية بـ HttpOnly Cookie + RBAC' : 'HttpOnly Session Auth + Deny-by-Default RBAC'}</span>
          <span>Read-Only PLC</span>
        </div>
      </div>
    </div>
  );
}
