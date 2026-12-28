import { useState, useEffect, useRef } from 'react';
import { FileText, Inbox } from 'lucide-react';
import clsx from 'clsx';
import type { TaskInfo } from '../../api/client';
import { openTaskWS } from '../../api/client';

interface LogEntry { ts: string; level: string; msg: string; }

interface Props {
  selectedTask: TaskInfo | null;
}

export function LogsPanel({ selectedTask }: Props) {
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const logRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setLogs([]);
    if (wsRef.current) { wsRef.current.close(); wsRef.current = null; }

    if (!selectedTask) return;

    const taskId = selectedTask.id;

    const ws = openTaskWS(taskId, (m) => {
      if (m.type === 'snapshot') {
        setLogs(m.logs || []);
      } else if (m.type === 'log') {
        setLogs((prev) => [...prev.slice(-499), m.entry]);
      }
    });
    wsRef.current = ws;

    const ping = setInterval(() => {
      if (ws.readyState === WebSocket.OPEN) ws.send('ping');
    }, 25_000);

    return () => {
      clearInterval(ping);
      ws.close();
      wsRef.current = null;
    };
  }, [selectedTask?.id]);

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight });
  }, [logs.length]);

  return (
    <div className="card p-5 flex flex-col h-[420px] animate-slide-up" style={{ animationDelay: '160ms' }}>
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-sky-500 text-white flex items-center justify-center shadow-sm">
            <FileText size={16} />
          </div>
          <div>
            <h3 className="text-sm font-semibold text-slate-100">运行日志</h3>
            <p className="text-[11px] text-slate-500 truncate max-w-[200px]">
              {selectedTask ? `当前选中：${selectedTask.name}` : '实时查看任务运行记录'}
            </p>
          </div>
        </div>
        {selectedTask && (
          <span className="inline-flex items-center gap-1.5 text-[11px] text-slate-500">
            <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" /> 已连接
          </span>
        )}
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin font-mono text-[11px] leading-relaxed space-y-1 rounded-xl bg-slate-950/50 border border-slate-800/80 p-3">
        {!selectedTask ? (
          <div className="h-full flex flex-col items-center justify-center text-center py-6 font-sans">
            <div className="w-10 h-10 rounded-2xl bg-slate-800/60 flex items-center justify-center mb-2">
              <Inbox size={18} className="text-slate-500" />
            </div>
            <p className="text-xs text-slate-500">未选中任务</p>
            <p className="text-[11px] text-slate-600 mt-1">在左侧「自动招呼任务」中选择一个任务查看日志</p>
          </div>
        ) : logs.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-center py-6 font-sans">
            <div className="w-10 h-10 rounded-2xl bg-slate-800/60 flex items-center justify-center mb-2">
              <Inbox size={18} className="text-slate-500" />
            </div>
            <p className="text-xs text-slate-500">暂无运行日志</p>
            <p className="text-[11px] text-slate-600 mt-1">任务启动后，运行记录将实时显示在这里</p>
          </div>
        ) : (
          logs.map((l, i) => (
            <div key={i} className="flex gap-2">
              <span className="text-slate-500 shrink-0">{l.ts?.slice(11, 19) || ''}</span>
              <span className={clsx(
                'w-16 shrink-0 font-semibold',
                l.level === 'ERROR' && 'text-red-500',
                l.level === 'WARN' && 'text-amber-500',
                l.level === 'SUCCESS' && 'text-emerald-500',
                l.level === 'INFO' && 'text-sky-500',
              )}>{l.level}</span>
              <span className="text-slate-300 break-all">{l.msg}</span>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
