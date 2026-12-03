/**
 * Unified Industrial Navigation Architecture (Phase 2)
 * Grouped into 5 logical domains — clean flat items, zero redundant sub-accordions.
 */

export const NAV_GROUPS = [
  {
    id: 'operations',
    label_ar: 'العمليات والمراقبة',
    label_en: 'Operations',
    items: [
      {
        id: 'dashboard',
        title_ar: 'لوحة القيادة الحية',
        title_en: 'Live Dashboard',
        subtitle_ar: 'نظرة تنفيذية وتشغيلية موحدة على حالة المصنع والخطوط',
        subtitle_en: 'Unified executive & shift operations overview',
        icon: '📊',
      },
      {
        id: 'machines',
        title_ar: 'الماكينات وصالة الإنتاج',
        title_en: 'Machines & Shop Floor',
        subtitle_ar: 'خريطة الخط، سجل الماكينات، المتغيرات الحية والاعتمادية',
        subtitle_en: 'Shop-floor topology, machine registry, live tags & reliability',
        icon: '⚙️',
      },
      {
        id: 'production',
        title_ar: 'الإنتاج و OEE والتوقفات',
        title_en: 'Production, OEE & Downtime',
        subtitle_ar: 'خطوط الإنتاج، أوامر الشغل، تفكيك OEE وتحليل باريتو للتوقفات',
        subtitle_en: 'Production lines, work orders, OEE breakdown & downtime Pareto',
        icon: '🏭',
      },
    ],
  },
  {
    id: 'resources',
    label_ar: 'الطاقة والصيانة',
    label_en: 'Energy & Maintenance',
    items: [
      {
        id: 'energy',
        title_ar: 'الطاقة والمرافق',
        title_en: 'Energy & Utilities',
        subtitle_ar: 'الأحمال الكهربائية، استهلاك الوردية، هدر الخمول والمرافق',
        subtitle_en: 'Power loads, shift energy, idle waste & auxiliary utilities',
        icon: '⚡',
      },
      {
        id: 'maintenance',
        title_ar: 'الصيانة والأصول (CMMS)',
        title_en: 'Maintenance & Assets',
        subtitle_ar: 'أوامر الصيانة، دليل قطع الغيار المرجعي وسجل الأصول الصناعية',
        subtitle_en: 'CMMS work orders, read-only spare parts catalog & asset lifecycle',
        icon: '🔧',
      },
    ],
  },
  {
    id: 'intelligence',
    label_ar: 'الإنذارات والتقارير',
    label_en: 'Alerts & Intelligence',
    items: [
      {
        id: 'alarms',
        title_ar: 'مركز الإنذارات والأحداث',
        title_en: 'Alarms & Events',
        subtitle_ar: 'المصدر الموحد للإنذارات النشطة، قواعد التنبيه وسجل الأحداث',
        subtitle_en: 'Single source of truth for active alarms, rules & event logs',
        icon: '🚨',
        hasAlarmBadge: true,
      },
      {
        id: 'reports',
        title_ar: 'التقارير والتصدير و ROI',
        title_en: 'Reports, Export & ROI',
        subtitle_ar: 'تصدير تقارير الوردية والطباعة وحاسبة العائد الاستثماري',
        subtitle_en: 'Shift CSV export, printable report & factory ROI simulator',
        icon: '📈',
      },
      {
        id: 'ai',
        title_ar: 'المساعد التحليلي',
        title_en: 'Advisory Analytics',
        subtitle_ar: 'تحليل استشاري قائم على القواعد لقراءات الوردية (قراءة فقط)',
        subtitle_en: 'Rule-based operational Q&A & anomaly hints (advisory only)',
        icon: '🤖',
      },
    ],
  },
  {
    id: 'ot_erp',
    label_ar: 'التحكم والتكامل',
    label_en: 'OT & Integrations',
    items: [
      {
        id: 'control',
        title_ar: 'حدود الأمان OT والتحكم',
        title_en: 'OT Safety & Control',
        subtitle_ar: 'قفل القراءة فقط للـ PLC، حالة MQTT/Node-RED وسجل الأوامر',
        subtitle_en: 'Read-only PLC interlocks, MQTT/Node-RED status & command log',
        icon: '🎛️',
      },
      {
        id: 'integrations',
        title_ar: 'التكاملات وأنظمة ERP',
        title_en: 'ERP Integrations',
        subtitle_ar: 'طبقة تكامل محايدة تدعم Odoo و ERPNext و REST والأنظمة الأخرى',
        subtitle_en: 'ERP-neutral integration layer (Odoo, ERPNext, REST & more)',
        icon: '🔗',
      },
    ],
  },
  {
    id: 'administration',
    label_ar: 'إدارة الفرع والنظام',
    label_en: 'Administration',
    items: [
      {
        id: 'admin',
        title_ar: 'الإدارة والفروع والأمان',
        title_en: 'Branch & System Admin',
        subtitle_ar: 'هيكل الفروع المحلية، مصفوفة الصلاحيات وطابور Store-and-Forward',
        subtitle_en: 'On-prem branch hierarchy, RBAC matrix & store-and-forward health',
        icon: '🛡️',
      },
    ],
  },
];

export const ALL_NAV_ITEMS = NAV_GROUPS.flatMap((g) => g.items);

export function findNavItem(pageId) {
  return ALL_NAV_ITEMS.find((item) => item.id === pageId) || ALL_NAV_ITEMS[0];
}
