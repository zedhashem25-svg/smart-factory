import { useState } from 'react';
import {
  DataSourceBadge,
  EmptyState,
  NoticeBanner,
  StatusBadge,
} from '../components/UiPrimitives';
import { fmt } from '../utils/format';

const QUICK_PROMPTS = [
  'لماذا انخفض الإنتاج و OEE اليوم؟',
  'ما أكثر ماكينة تسبب توقفًا وخسارة مالية؟',
  'هل يوجد استهلاك كهربائي غير طبيعي أو هدر خمول؟',
  'ما الماكينات المتوقع احتياجها للصيانة الوقائية؟',
  'ما أكثر ماكينة كفاءة في خط الإنتاج؟',
];

export function AiAssistantPage({ suite, lang, onAskAi, onNavigate }) {
  const isAr = lang === 'ar';
  const aiData = suite?.ai_assistant || { anomalies: [], recommendations: [] };
  const [question, setQuestion] = useState('');
  const [chat, setChat] = useState([]);
  const [busy, setBusy] = useState(false);

  const handleAsk = async (qOverride) => {
    const q = (qOverride || question).trim();
    if (!q) return;
    setBusy(true);
    try {
      const answer = await onAskAi(q);
      if (answer) {
        setChat((prev) => [answer, ...prev]);
        setQuestion('');
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sf-stack" style={{ gap: 16 }}>
      <NoticeBanner
        tone="demo"
        title={isAr ? 'طبيعة المحرك التحليلي الحالي' : 'Advisory Engine Scope'}
        action={<DataSourceBadge type="DERIVED" lang={lang} customLabel={isAr ? 'قواعد حتمية (Rule-Based)' : 'Rule-Based'} />}
      >
        {isAr
          ? 'يعتمد المساعد حاليًا على قواعد تحليلية حتمية فوق قراءات الوردية الحالية (وليس نموذج تعلم آلي/LLM بعد). وهو استشاري بالكامل ولا يرسل أي أوامر تحكم إلى الـ PLC.'
          : 'Currently powered by deterministic rule-based analysis over live shift state (not an ML/LLM model yet). Strictly advisory — zero PLC actuation.'}
      </NoticeBanner>

      <div className="sf-grid-2">
        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'الاستعلام التحليلي السريع' : 'Operational Q&A'}</h2>
            </div>
          </div>

          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {QUICK_PROMPTS.map((q) => (
              <button
                key={q}
                type="button"
                className="sf-tab-btn"
                onClick={() => handleAsk(q)}
                disabled={busy}
              >
                {q}
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', gap: 8 }}>
            <input
              type="text"
              style={{
                flex: 1,
                background: 'var(--bg-surface-2)',
                color: 'var(--text-primary)',
                border: '1px solid var(--border-strong)',
                borderRadius: 6,
                padding: '8px 10px',
              }}
              placeholder={isAr ? 'اسأل عن OEE أو التوقفات أو الطاقة أو الصيانة...' : 'Ask about OEE, downtime, energy, or maintenance...'}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleAsk()}
            />
            <button type="button" className="sf-btn sf-btn-primary" disabled={busy} onClick={() => handleAsk()}>
              {busy ? '...' : isAr ? 'تحليل' : 'Analyze'}
            </button>
          </div>

          {chat.length === 0 ? (
            <EmptyState message={isAr ? 'اختر سؤالًا سريعًا أو اكتب استفسارك.' : 'Select a quick prompt or type a question.'} />
          ) : (
            <div className="sf-stack">
              {chat.map((item, idx) => (
                <div key={idx} className="sf-subcard">
                  <strong>{item.question}</strong>
                  <p style={{ margin: 0, fontSize: 13 }}>{item.answer_ar}</p>
                  <span className="txt-muted" style={{ fontSize: 11.5 }}>
                    {item.data_source} · {item.safety_notice}
                  </span>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="sf-card">
          <div className="sf-card-head">
            <div>
              <h2>{isAr ? 'الملاحظات والتوصيات الاستشارية' : 'Detected Anomalies & Recommendations'}</h2>
            </div>
          </div>

          <div className="sf-stack">
            {(aiData.anomalies || []).map((an, idx) => (
              <div key={idx} className="sf-subcard">
                <div className="sf-row-between">
                  <strong>{an.machine_id} — {an.type}</strong>
                  <StatusBadge label={an.severity} tone="idle" />
                </div>
                <p style={{ margin: 0, fontSize: 12.5 }}>{an.finding_ar}</p>
                <span className="txt-warn" style={{ fontSize: 12 }}>{an.financial_impact_ar}</span>
              </div>
            ))}

            {(aiData.recommendations || []).map((rec) => (
              <div key={rec.id} className="sf-subcard">
                <strong>{rec.title_ar}</strong>
                <p className="txt-muted" style={{ margin: 0, fontSize: 12.5 }}>{rec.action_ar}</p>
                <div className="sf-row-between">
                  <span className="txt-ok" style={{ fontSize: 12 }}>
                    {isAr ? 'الوفر المقدر:' : 'Est. Saving:'} +{fmt(rec.estimated_saving_egp_shift, 0)} EGP
                  </span>
                  <button
                    type="button"
                    className="sf-btn sf-btn-ghost sf-btn-sm"
                    onClick={() => onNavigate('maintenance', 'orders')}
                  >
                    {isAr ? 'الانتقال إلى CMMS' : 'Go to CMMS'}
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
