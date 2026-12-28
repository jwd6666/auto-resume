import { Eye, Play, Pause, Square, Edit2, Trash2, RefreshCw, LogIn, Plus } from 'lucide-react';
import clsx from 'clsx';
import type { TaskInfo } from '../../api/client';
import { cityLabel } from '../../constants/cities';
import { StatusBadge } from '../common/StatusBadge';

interface Props {
  tasks: TaskInfo[];
  selectedId?: string | null;
  onSelect: (id: string) => void;
  onViewAll: () => void;
  onCreateTask: () => void;
  onStart: (id: string) => void;
  onPause: (id: string) => void;
  onResume: (id: string) => void;
  onStop: (id: string) => void;
  onLogin: (id: string) => void;
  onEdit: (id: string) => void;
  onDelete: (id: string) => void;
  onRefreshLogin: (id: string) => void;
}

export function DashboardTasks({
  tasks, selectedId, onSelect, onViewAll, onCreateTask,
  onStart, onPause, onResume, onStop, onLogin, onEdit, onDelete, onRefreshLogin,
}: Props) {
  const displayTasks = tasks.slice(0, 4);

  return (
    <div className="card p-5 flex flex-col h-full animate-slide-up" style={{ animationDelay: '120ms' }}>
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-indigo-500 text-white flex items-center justify-center shadow-sm">
            <Eye size={16} />
          </div>
          <div>
            <h3 className="text-sm font-semibold text-slate-100">自动招呼任务</h3>
            <p className="text-[11px] text-slate-500">最近任务运行状态</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={onCreateTask} className="pill-btn pill-blue !py-1.5 !px-3 !text-xs">
            <Plus size={12} /> 新建任务
          </button>
          <button onClick={onViewAll} className="text-xs text-indigo-500 hover:text-indigo-400 font-medium px-1">
            查看全部 →
          </button>
        </div>
      </div>

      <div className="flex-1 space-y-2.5 overflow-y-auto scrollbar-thin pr-1">
        {displayTasks.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-10 text-center">
            <div className="w-12 h-12 rounded-2xl bg-slate-800/60 flex items-center justify-center mb-3">
              <Eye size={20} className="text-slate-500" />
            </div>
            <p className="text-xs text-slate-400">暂无任务</p>
            <p className="text-[11px] text-slate-500 mt-1">点击右上角「新建任务」快速创建</p>
          </div>
        ) : (
          displayTasks.map((t) => {
            const loggingIn = t.status === 'launching' || t.status === 'awaiting_login';
            const running = t.status === 'running';
            const paused = t.status === 'paused';
            const idle = !loggingIn && !running && !paused;
            const isSelected = t.id === selectedId;

            return (
              <div
                key={t.id}
                onClick={() => onSelect(t.id)}
                className={clsx(
                  'group p-3 rounded-xl border cursor-pointer transition-all',
                  isSelected
                    ? 'border-indigo-500/60 bg-indigo-500/10 shadow-sm'
                    : 'border-slate-800 bg-slate-950/40 hover:bg-surface-700/60 hover:border-slate-700'
                )}
              >
                <div className="flex items-center gap-2.5">
                  <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-indigo-500 to-cyan-500 flex items-center justify-center text-white text-xs font-bold shrink-0 shadow-sm">
                    {t.name.charAt(0).toUpperCase()}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium text-slate-200 truncate">{t.name}</span>
                      <StatusBadge status={t.status} />
                    </div>
                    <div className="text-[11px] text-slate-500 truncate mt-0.5">
                      {t.filter?.keyword || '(无关键词)'} · {cityLabel(t.filter?.city)}
                    </div>
                  </div>
                  <div className="text-right shrink-0 text-xs font-semibold text-slate-400 tabular-nums">
                    {t.sent_today}/{t.daily_limit}
                  </div>
                </div>

                {/* 操作按钮区 */}
                <div className="mt-2.5 flex items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
                  {idle && !t.has_login && (
                    <>
                      <button
                        onClick={() => onLogin(t.id)}
                        className="px-2.5 py-1 text-xs rounded-lg bg-cyan-500 text-white hover:bg-cyan-600 flex items-center gap-1 font-medium"
                        title="仅登录账号"
                      >
                        <LogIn size={11} /> 登录
                      </button>
                      <button
                        onClick={() => onStart(t.id)}
                        className="px-2.5 py-1 text-xs rounded-lg bg-indigo-500 text-white hover:bg-indigo-600 flex items-center gap-1 font-medium"
                        title="开始任务"
                      >
                        <Play size={11} /> 开始
                      </button>
                    </>
                  )}

                  {idle && t.has_login && (
                    <>
                      <button
                        onClick={() => onStart(t.id)}
                        className="px-3 py-1 text-xs rounded-lg bg-indigo-500 text-white hover:bg-indigo-600 flex items-center gap-1 font-medium"
                      >
                        <Play size={11} /> 开始
                      </button>
                      <button
                        onClick={() => onRefreshLogin(t.id)}
                        className="p-1.5 rounded-lg text-slate-400 hover:text-cyan-500 hover:bg-cyan-500/10"
                        title="刷新登录"
                      >
                        <RefreshCw size={13} />
                      </button>
                    </>
                  )}

                  {(loggingIn || running || paused) && (
                    <>
                      {running && (
                        <button
                          onClick={() => onPause(t.id)}
                          className="px-2.5 py-1 text-xs rounded-lg bg-amber-500 text-white hover:bg-amber-600 flex items-center gap-1 font-medium"
                        >
                          <Pause size={11} /> 暂停
                        </button>
                      )}
                      {paused && (
                        <button
                          onClick={() => onResume(t.id)}
                          className="px-2.5 py-1 text-xs rounded-lg bg-indigo-500 text-white hover:bg-indigo-600 flex items-center gap-1 font-medium"
                        >
                          <Play size={11} /> 继续
                        </button>
                      )}
                      <button
                        onClick={() => onStop(t.id)}
                        className="px-2.5 py-1 text-xs rounded-lg bg-slate-700 text-slate-200 hover:bg-slate-600 flex items-center gap-1 font-medium"
                      >
                        <Square size={11} /> 停止
                      </button>
                    </>
                  )}

                  <button
                    onClick={() => onEdit(t.id)}
                    className="p-1.5 rounded-lg text-slate-400 hover:text-indigo-500 hover:bg-indigo-500/10 ml-auto"
                    title="编辑"
                  >
                    <Edit2 size={13} />
                  </button>
                  <button
                    onClick={() => onDelete(t.id)}
                    className="p-1.5 rounded-lg text-slate-400 hover:text-red-500 hover:bg-red-500/10"
                    title="删除"
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
