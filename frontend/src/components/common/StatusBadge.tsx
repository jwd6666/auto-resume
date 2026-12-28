import clsx from 'clsx';
import type { TaskStatus } from '../../api/client';

const MAP: Record<TaskStatus, { label: string; cls: string; dot: string }> = {
  idle: { label: '未登录', cls: 'bg-slate-500/15 text-slate-500 dark:text-slate-300', dot: 'bg-slate-400' },
  launching: { label: '启动中', cls: 'bg-amber-500/15 text-amber-600 dark:text-amber-300', dot: 'bg-amber-500 animate-pulse' },
  awaiting_login: { label: '待登录', cls: 'bg-blue-500/15 text-blue-600 dark:text-blue-300', dot: 'bg-blue-500 animate-pulse' },
  logged_in: { label: '已登录', cls: 'bg-cyan-500/15 text-cyan-600 dark:text-cyan-300', dot: 'bg-cyan-500' },
  running: { label: '运行中', cls: 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-300', dot: 'bg-emerald-500 animate-pulse' },
  paused: { label: '已暂停', cls: 'bg-orange-500/15 text-orange-600 dark:text-orange-300', dot: 'bg-orange-500' },
  stopped: { label: '已停止', cls: 'bg-slate-500/15 text-slate-500 dark:text-slate-300', dot: 'bg-slate-400' },
  finished: { label: '已完成', cls: 'bg-indigo-500/15 text-indigo-600 dark:text-indigo-300', dot: 'bg-indigo-500' },
  error: { label: '出错', cls: 'bg-red-500/15 text-red-600 dark:text-red-300', dot: 'bg-red-500' },
};

export function StatusBadge({ status }: { status: TaskStatus }) {
  const m = MAP[status] ?? MAP.idle;
  return (
    <span className={clsx('inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium shrink-0', m.cls)}>
      <span className={clsx('w-1.5 h-1.5 rounded-full', m.dot)} />
      {m.label}
    </span>
  );
}
