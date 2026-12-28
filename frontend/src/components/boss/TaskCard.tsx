import { useEffect, useRef, useState } from 'react';
import { Play, Pause, RotateCcw, Square, Trash2, Edit3, LogIn, Terminal, Layers, ArrowUpDown } from 'lucide-react';
import type { PlatformKey, TaskInfo, TaskStatus } from '../../api/client';
import { openTaskWS } from '../../api/client';
import { StatusBadge } from '../common/StatusBadge';
import { cityLabel } from '../../constants/cities';
import { PLATFORM_META, normalizePlatformKey, platformBadgeClass, platformMeta } from '../../constants/platforms';
import clsx from 'clsx';

interface Props {
  task: TaskInfo;
  active: boolean;
  onSelect: (id: string) => void;
  onStart: (id: string) => void;
  onPause: (id: string) => void;
  onResume: (id: string) => void;
  onStop: (id: string) => void;
  onLogin: (id: string) => void;
  onEdit: (task: TaskInfo) => void;
  onDelete: (id: string) => void;
  onStartPlatform?: (id: string, p: PlatformKey) => void;
  onStopPlatform?: (id: string, p: PlatformKey) => void;
  onLoginPlatform?: (id: string, p: PlatformKey) => void;
}

const STATUS_TEXT: Record<TaskStatus, string> = {
  idle: '待启动',
  launching: '启动中',
  awaiting_login: '待扫码登录',
  logged_in: '已登录待运行',
  running: '运行中',
  paused: '已暂停',
  stopped: '已停止',
  finished: '已完成',
  error: '异常',
};

function statusDotClass(s: TaskStatus) {
  switch (s) {
    case 'running': return 'bg-emerald-500 animate-pulse';
    case 'paused': return 'bg-amber-400';
    case 'launching':
    case 'awaiting_login': return 'bg-sky-400 animate-pulse';
    case 'finished': return 'bg-indigo-500';
    case 'error': return 'bg-rose-500';
    default: return 'bg-slate-500';
  }
}

export function TaskCard({
  task, active, onSelect, onStart, onPause, onResume, onStop, onLogin, onEdit, onDelete,
  onStartPlatform, onStopPlatform, onLoginPlatform,
}: Props) {
  const isRunning = task.status === 'running' || !!task.running;
  const isPaused = task.status === 'paused';
  const [confirmDelete, setConfirmDelete] = useState(false);

  useEffect(() => {
    if (!confirmDelete) return;
    const t = window.setTimeout(() => setConfirmDelete(false), 3000);
    return () => window.clearTimeout(t);
  }, [confirmDelete]);

  const targets = (task.platforms && task.platforms.length > 0)
    ? task.platforms.filter((t) => t.enabled !== false).map((t) => ({ p: normalizePlatformKey(t.platform), t }))
    : [{ p: normalizePlatformKey(task.platform), t: { platform: normalizePlatformKey(task.platform), enabled: true, daily_limit: task.daily_limit, sub_tasks: task.sub_tasks, resume_name: task.resume_name } }];

  const allKeywords = Array.from(new Set(
    targets.flatMap(({ t }) => (t.sub_tasks || []).map((s) => s.filter?.keyword).filter(Boolean)),
  ));
  const hasMulti = targets.length > 1;

  return (
    <div
      onClick={() => onSelect(task.id)}
      className={clsx(
        'card p-5 cursor-pointer transition-all relative group overflow-hidden',
        active
          ? 'ring-2 ring-indigo-500/60 shadow-lg shadow-indigo-500/10'
          : 'hover:border-slate-600',
      )}
    >
      {/* 顶部标题行 */}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 flex-wrap">
            <h3 className="font-semibold text-slate-100 text-base truncate">{task.name}</h3>
            <StatusBadge status={task.status} />
            {hasMulti && (
              <span className={clsx(
                'px-2 py-0.5 rounded-full text-[10px] font-medium flex items-center gap-1',
                task.exec_mode === 'serial'
                  ? 'bg-teal-500/15 text-teal-600 dark:text-teal-300'
                  : 'bg-indigo-500/15 text-indigo-600 dark:text-indigo-300',
              )}>
                {task.exec_mode === 'serial'
                  ? <><ArrowUpDown size={10} /> 顺序轮投</>
                  : <><Layers size={10} /> 多平台并行</>}
              </span>
            )}
          </div>
          {/* 平台徽标组 */}
          <div className="mt-2 flex items-center gap-1.5 flex-wrap">
            {targets.map(({ p }) => (
              <span key={p} className={clsx('px-2 py-0.5 rounded-md text-[11px] font-medium', platformBadgeClass(p))}>
                {platformMeta(p).shortLabel} · {platformMeta(p).action}
              </span>
            ))}
          </div>
        </div>

        {/* 主操作按钮组 */}
        <div className="flex items-center gap-1.5 shrink-0 flex-wrap justify-end" onClick={(e) => e.stopPropagation()}>
          {isRunning && (
            <>
              <button onClick={() => onPause(task.id)} className="pill-btn pill-amber !px-2.5 !py-1 !text-xs" title="暂停整个计划">
                <Pause size={13} /> 暂停
              </button>
              <button onClick={() => onStop(task.id)} className="pill-btn !bg-rose-600 !text-white hover:!bg-rose-500 !px-2.5 !py-1 !text-xs" title="停止整个计划">
                <Square size={13} /> 停止
              </button>
            </>
          )}
          {isPaused && (
            <>
              <button onClick={() => onResume(task.id)} className="pill-btn pill-teal !px-2.5 !py-1 !text-xs" title="继续运行">
                <Play size={13} /> 继续
              </button>
              <button onClick={() => onStop(task.id)} className="pill-btn !bg-rose-600 !text-white hover:!bg-rose-500 !px-2.5 !py-1 !text-xs" title="停止整个计划">
                <Square size={13} /> 停止
              </button>
            </>
          )}
          {!isRunning && !isPaused && (
            <button onClick={() => onStart(task.id)} className="pill-btn pill-blue !px-2.5 !py-1 !text-xs" title={hasMulti ? '启动全部勾选平台' : '启动任务'}>
              <Play size={13} /> {hasMulti ? '启动全部' : '启动'}
            </button>
          )}
          {!task.has_login && !hasMulti && (
            <button onClick={() => onLogin(task.id)} className="pill-btn pill-purple !px-2.5 !py-1 !text-xs" title="扫码登录">
              <LogIn size={13} /> 登录
            </button>
          )}
          <button
            onClick={() => onEdit(task)}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-100 hover:bg-slate-800 transition-colors"
            title="编辑计划"
          >
            <Edit3 size={14} />
          </button>
          {confirmDelete ? (
            <button
              onClick={() => onDelete(task.id)}
              className="px-2 py-1 rounded-lg bg-rose-600 text-white text-[11px] font-medium hover:bg-rose-500"
              title="再次点击确认删除"
            >
              确认删？
            </button>
          ) : (
            <button
              onClick={() => setConfirmDelete(true)}
              className="p-1.5 rounded-lg text-slate-400 hover:text-rose-400 hover:bg-rose-500/10 transition-colors"
              title="删除计划（点击后二次确认）"
            >
              <Trash2 size={14} />
            </button>
          )}
        </div>
      </div>

      {/* 各平台运行明细 */}
      <div className="mt-3.5 space-y-2" onClick={(e) => e.stopPropagation()}>
        {targets.map(({ p, t }) => {
          const meta = PLATFORM_META[p];
          const st = task.target_states?.[p];
          const tStatus: TaskStatus = st?.status || task.status;
          const sent = st ? st.sent_today : (targets.length === 1 ? task.sent_today : 0);
          const limit = t.daily_limit || task.daily_limit;
          const pct = Math.min(100, Math.round((sent / Math.max(1, limit)) * 100));
          const tRunning = tStatus === 'running';
          const tPaused = tStatus === 'paused';
          const logged = st ? st.has_login : (targets.length === 1 ? task.has_login : undefined);
          const msg = st?.last_msg || (targets.length === 1 ? task.last_msg : '');
          const cities = Array.from(new Set((t.sub_tasks || []).map((s) => cityLabel(s.filter?.city || '')))).join(' / ');
          const keywords = (t.sub_tasks || []).map((s) => s.filter?.keyword).filter(Boolean).join(' / ');

          return (
            <div key={p} className="rounded-xl bg-slate-800/40 border border-slate-800 px-3 py-2.5">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <div className="flex items-center gap-2 min-w-0">
                  <span className={clsx('px-1.5 py-0.5 rounded-md text-[10px] font-semibold shrink-0', meta.badgeClass)}>
                    {meta.shortLabel}
                  </span>
                  <span className={clsx('w-1.5 h-1.5 rounded-full shrink-0', statusDotClass(tStatus))} />
                  <span className="text-xs font-medium text-slate-200 shrink-0">{STATUS_TEXT[tStatus] || tStatus}</span>
                  {logged !== undefined && (
                    <span className={clsx('text-[10px] shrink-0', logged ? 'text-emerald-600 dark:text-emerald-300' : 'text-amber-500')}>
                      {logged ? '· 已登录' : '· 未登录'}
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-2 ml-auto">
                  <span className="text-[11px] text-slate-400 tabular-nums">
                    {meta.action} <b className="text-slate-200">{sent}</b> / {limit}
                  </span>
                  <div className="w-16 h-1.5 rounded-full bg-slate-700/60 overflow-hidden">
                    <div className="h-full bg-gradient-to-r from-indigo-500 to-sky-400 transition-all" style={{ width: `${pct}%` }} />
                  </div>
                  {tRunning ? (
                    <button
                      onClick={() => onStopPlatform ? onStopPlatform(task.id, p) : onStop(task.id)}
                      className="text-[10px] px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-500 hover:bg-rose-500/25 flex items-center gap-0.5"
                      title={`只停止 ${meta.label} 部分`}
                    >
                      <Square size={9} /> 停本平台
                    </button>
                  ) : !tPaused ? (
                    <button
                      onClick={() => onStartPlatform ? onStartPlatform(task.id, p) : onStart(task.id)}
                      className="text-[10px] px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-600 dark:text-indigo-300 hover:bg-indigo-500/25 flex items-center gap-0.5"
                      title={`只启动 ${meta.label} 部分`}
                    >
                      <Play size={9} /> 启本平台
                    </button>
                  ) : null}
                  {logged === false && (
                    <button
                      onClick={() => onLoginPlatform ? onLoginPlatform(task.id, p) : onLogin(task.id)}
                      className="text-[10px] px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-600 dark:text-purple-300 hover:bg-purple-500/25 flex items-center gap-0.5"
                      title={`打开 ${meta.label} 扫码登录窗口`}
                    >
                      <LogIn size={9} /> 登录
                    </button>
                  )}
                </div>
              </div>
              <div className="mt-1.5 text-[11px] text-slate-500 truncate" title={`${keywords}（${cities}）`}>
                <span className="text-slate-400">关键词：</span>{keywords}
                <span className="mx-1.5">·</span><span className="text-slate-400">城市：</span>{cities}
              </div>
              {(t.resume_name || p === 'boss') && (
                <div className="mt-0.5 text-[11px] text-slate-500 truncate">
                  {t.resume_name
                    ? `简历：${t.resume_name}`
                    : `简历：默认在线简历${t.greet_image ? ' + 图片简历' : ''}`}
                </div>
              )}
              {msg && (
                <div className="mt-1 text-[11px] text-slate-400 truncate" title={msg}>{msg}</div>
              )}
            </div>
          );
        })}
      </div>

      {/* 关键词总览与底部信息 */}
      <div className="mt-3 flex items-center justify-between text-xs text-slate-400">
        <span>共 {allKeywords.length} 组关键词 · 间隔 {task.interval_seconds}s</span>
        <span className="flex items-center gap-1.5">
          <Terminal size={12} /> {task.id.slice(0, 10)}
        </span>
      </div>

      {active && <InlineLogs taskId={task.id} />}
    </div>
  );
}

interface LogLine { id: number; text: string; level: string; time: string; platform?: string }

function InlineLogs({ taskId }: { taskId: string }) {
  const [logs, setLogs] = useState<LogLine[]>([]);
  const boxRef = useRef<HTMLDivElement>(null);
  const counter = useRef(0);

  useEffect(() => {
    setLogs([]);
    const ws = openTaskWS(taskId, (m) => {
      if (m.type === 'log' && m.entry) {
        const e = m.entry;
        setLogs((prev) => [...prev.slice(-150), {
          id: ++counter.current,
          text: String(e.msg || ''),
          level: String(e.level || 'INFO'),
          time: String(e.time || '').slice(11, 19),
          platform: e.platform ? String(e.platform) : undefined,
        }]);
      }
    });
    return () => { try { ws.close(); } catch { /* ignore */ } };
  }, [taskId]);

  useEffect(() => {
    if (boxRef.current) boxRef.current.scrollTop = boxRef.current.scrollHeight;
  }, [logs]);

  return (
    <div
      onClick={(e) => e.stopPropagation()}
      className="mt-3 rounded-xl bg-slate-900 dark:bg-slate-950 border border-slate-800 overflow-hidden"
    >
      <div className="px-3 py-1.5 border-b border-slate-800 text-[11px] text-slate-400 flex items-center justify-between">
        <span className="flex items-center gap-1.5"><Terminal size={11} /> 实时日志</span>
        <span className="flex items-center gap-1.5 text-emerald-400"><span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" /> 实时</span>
      </div>
      <div ref={boxRef} className="h-32 overflow-y-auto scrollbar-thin px-3 py-2 space-y-1 font-mono text-[11px]">
        {logs.length === 0 ? (
          <div className="text-slate-500 py-3 text-center">等待任务日志...</div>
        ) : logs.map((l) => (
          <div key={l.id} className="flex items-start gap-2 leading-relaxed">
            <span className="text-slate-500 shrink-0">{l.time}</span>
            {l.platform && (
              <span className={clsx('px-1 rounded text-[10px] shrink-0 font-sans', platformBadgeClass(l.platform))}>
                {platformMeta(l.platform).shortLabel}
              </span>
            )}
            <span className={clsx(
              'break-all',
              l.level === 'ERROR' ? 'text-rose-400' : l.level === 'WARNING' ? 'text-amber-300' : 'text-slate-300',
            )}>{l.text}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
