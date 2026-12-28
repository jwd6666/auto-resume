/** 参考 get_jobs PageHeader：圆角毛玻璃横幅 + 彩色方块图标 + 胶囊操作按钮 */
import type { ReactNode } from 'react';

type AccentKey = 'teal' | 'blue' | 'indigo' | 'purple' | 'orange' | 'amber' | 'pink' | 'sky' | 'cyan' | 'emerald';

const ACCENT_BOX: Record<AccentKey, string> = {
  teal: 'bg-teal-500 shadow-teal-500/25',
  blue: 'bg-blue-500 shadow-blue-500/25',
  indigo: 'bg-indigo-500 shadow-indigo-500/25',
  purple: 'bg-purple-500 shadow-purple-500/25',
  orange: 'bg-orange-500 shadow-orange-500/25',
  amber: 'bg-amber-500 shadow-amber-500/25',
  pink: 'bg-pink-500 shadow-pink-500/25',
  sky: 'bg-sky-500 shadow-sky-500/25',
  cyan: 'bg-cyan-500 shadow-cyan-500/25',
  emerald: 'bg-emerald-500 shadow-emerald-500/25',
};

interface PageHeaderProps {
  icon: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  note?: ReactNode;
  accent?: AccentKey;
  actions?: ReactNode;
  className?: string;
}

export function PageHeader({
  icon,
  title,
  subtitle,
  note,
  accent = 'teal',
  actions,
  className = '',
}: PageHeaderProps) {
  return (
    <div
      className={`rounded-2xl p-5 mb-4 shrink-0 bg-white/80 dark:bg-blacksection/60 backdrop-blur-sm border border-stroke dark:border-white/5 shadow-solid-3 ${className}`}
    >
      <div className="flex items-center justify-between flex-wrap gap-4">
        <div className="flex items-center gap-4 min-w-0">
          <div className={`p-3.5 rounded-xl text-white shadow-lg shrink-0 flex items-center justify-center ${ACCENT_BOX[accent]}`}>
            {icon}
          </div>
          <div className="min-w-0">
            <h1 className="text-xl font-bold tracking-tight text-slate-100">{title}</h1>
            {subtitle && <p className="text-sm text-slate-500 mt-0.5">{subtitle}</p>}
            {note && <p className="text-[11px] text-amber-600 dark:text-amber-400/80 mt-1">{note}</p>}
          </div>
        </div>
        {actions && <div className="flex items-center gap-2.5 flex-wrap shrink-0">{actions}</div>}
      </div>
    </div>
  );
}
