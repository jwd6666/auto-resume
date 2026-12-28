import type { ReactNode } from 'react';
import { X } from 'lucide-react';

export const CARD = 'rounded-xl bg-surface-900/40 border border-slate-700/30 text-slate-200';
export const INPUT =
  'px-3 py-2 rounded-xl bg-surface-900/60 border border-slate-700/50 text-slate-200 text-sm focus:border-blue-500/50 focus:outline-none placeholder:text-slate-600';
export const LABEL = 'block text-xs font-medium text-slate-400 mb-1.5';

export const TIER_CLS: Record<string, string> = {
  S: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  A: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  B: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
  C: 'bg-slate-500/15 text-slate-300 border-slate-500/30',
  D: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
};

export const PIPELINE_META: Record<string, { label: string; cls: string }> = {
  new: { label: '新入库', cls: 'bg-slate-700/40 text-slate-300' },
  rejected: { label: '粗筛淘汰', cls: 'bg-slate-700/30 text-slate-400' },
  scored: { label: '已精评', cls: 'bg-indigo-500/15 text-indigo-300' },
  shortlisted: { label: '精选入围 S/A', cls: 'bg-emerald-500/15 text-emerald-300' },
  manual_review: { label: '待人工复核', cls: 'bg-amber-500/15 text-amber-300' },
  greet_sent: { label: '已打招呼', cls: 'bg-emerald-500/15 text-emerald-300' },
  contacted: { label: '已沟通/触达', cls: 'bg-teal-500/15 text-teal-300' },
  contact_unknown: { label: '触达结果未知·请核实', cls: 'bg-yellow-500/20 text-yellow-300' },
  resume_requested: { label: '已求简历', cls: 'bg-sky-500/15 text-sky-300' },
};

export const TASK_STATUS_META: Record<string, { label: string; cls: string }> = {
  idle: { label: '空闲', cls: 'text-slate-400' },
  draft: { label: '草稿（待启动）', cls: 'text-slate-400' },
  running: { label: '运行中', cls: 'text-emerald-400' },
  launching: { label: '启动中', cls: 'text-emerald-300' },
  awaiting_login: { label: '等待 BOSS 扫码登录', cls: 'text-amber-300' },
  paused: { label: '已暂停', cls: 'text-amber-300' },
  completed: { label: '已完成', cls: 'text-sky-400' },
  stopped: { label: '已停止', cls: 'text-slate-400' },
  error: { label: '异常结束', cls: 'text-rose-400' },
  breaker: { label: '风控熔断', cls: 'text-rose-300' },
};

export function TierBadge({ tier, score, stars }: { tier?: string; score?: number; stars?: number }) {
  const t = tier || '-';
  return (
    <div className="flex items-center gap-2">
      <span className={`px-2 py-0.5 rounded-md border text-xs font-bold ${TIER_CLS[t] || TIER_CLS.C}`}>{t}</span>
      {score !== undefined && score !== null && score >= 0 && (
        <span className="text-sm font-semibold text-slate-100 tabular-nums">{score}<span className="text-[10px] text-slate-500 font-normal ml-0.5">分</span></span>
      )}
      {stars ? <span className="text-[11px] text-amber-400 tracking-tight">{'★'.repeat(stars)}</span> : null}
    </div>
  );
}

export function PipelineBadge({ status, msg }: { status?: string; msg?: string }) {
  const meta = PIPELINE_META[status || ''] || { label: status || '未知', cls: 'bg-slate-700/40 text-slate-300' };
  return (
    <span title={msg || meta.label} className={`inline-block px-2 py-0.5 rounded-md text-[11px] whitespace-nowrap ${meta.cls}`}>
      {meta.label}
    </span>
  );
}

export function Toggle({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label?: string }) {
  return (
    <label className="inline-flex items-center gap-2 cursor-pointer text-xs text-slate-300 select-none">
      <button
        type="button"
        onClick={() => onChange(!checked)}
        className={`w-9 h-5 rounded-full transition-colors relative ${checked ? 'bg-blue-500' : 'bg-slate-700'}`}
      >
        <span className={`absolute top-0.5 w-4 h-4 rounded-full bg-white transition-all ${checked ? 'left-[18px]' : 'left-0.5'}`} />
      </button>
      {label && <span>{label}</span>}
    </label>
  );
}

export function ModalShell({ title, onClose, children, footer, wide = false }: {
  title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean;
}) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div
        className={`w-full ${wide ? 'max-w-4xl' : 'max-w-2xl'} max-h-[88vh] flex flex-col rounded-2xl bg-slate-900 border border-slate-700/60 shadow-2xl overflow-hidden`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-800 shrink-0">
          <h3 className="text-base font-semibold text-slate-100">{title}</h3>
          <button onClick={onClose} className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-white/5"><X size={18} /></button>
        </div>
        <div className="flex-1 overflow-y-auto scrollbar-thin p-5">{children}</div>
        {footer && <div className="px-5 py-3 border-t border-slate-800 flex justify-end gap-2 shrink-0">{footer}</div>}
      </div>
    </div>
  );
}

export const splitTags = (s: string) => s.split(/[,，、/|\n]+/).map((x) => x.trim()).filter(Boolean);

export const fmtTime = (s?: string) => {
  if (!s) return '';
  try {
    return String(s).replace('T', ' ').slice(5, 19);
  } catch {
    return String(s);
  }
};
