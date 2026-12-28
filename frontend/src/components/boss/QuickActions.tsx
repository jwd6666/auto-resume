import { Plus, Sparkles, Settings, Zap } from 'lucide-react';

interface Props {
  onCreateTask: () => void;
  onAICopy: () => void;
  onSystemSettings: () => void;
}

export function QuickActions({ onCreateTask, onAICopy, onSystemSettings }: Props) {
  const actions = [
    {
      icon: <Plus size={18} />,
      label: '创建任务',
      desc: '快速创建自动招呼任务',
      onClick: onCreateTask,
      color: 'bg-sky-500',
      glow: 'bg-sky-500/10 group-hover:bg-sky-500/20',
    },
    {
      icon: <Sparkles size={18} />,
      label: 'AI 话术',
      desc: '生成个性化招呼话术',
      onClick: onAICopy,
      color: 'bg-purple-500',
      glow: 'bg-purple-500/10 group-hover:bg-purple-500/20',
    },
    {
      icon: <Settings size={18} />,
      label: '系统设置',
      desc: '签到领额度与偏好配置',
      onClick: onSystemSettings,
      color: 'bg-amber-500',
      glow: 'bg-amber-500/10 group-hover:bg-amber-500/20',
    },
  ];

  return (
    <div className="card p-5 flex flex-col h-full animate-slide-up" style={{ animationDelay: '180ms' }}>
      <div className="flex items-center justify-between mb-3.5">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-amber-500 text-white flex items-center justify-center shadow-sm">
            <Zap size={16} />
          </div>
          <div>
            <h3 className="text-sm font-semibold text-slate-100">快捷操作</h3>
            <p className="text-[11px] text-slate-500">常用功能快速入口</p>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-3 gap-2.5 flex-1">
        {actions.map((action, i) => (
          <button
            key={i}
            onClick={action.onClick}
            className="group relative overflow-hidden p-3 rounded-xl border border-slate-800 bg-slate-950/40 hover:border-slate-700 hover:shadow-md text-left flex flex-col items-center text-center transition-all"
          >
            <div className={`absolute -top-6 -right-6 w-20 h-20 rounded-full ${action.glow} blur-xl transition-colors`} />
            <div className="relative flex flex-col items-center">
              <div className={`w-10 h-10 rounded-xl ${action.color} flex items-center justify-center text-white shadow-md mb-2.5 group-hover:scale-110 transition-transform`}>
                {action.icon}
              </div>
              <div className="text-xs font-semibold text-slate-200">
                {action.label}
              </div>
              <div className="text-[10px] text-slate-500 mt-1 leading-snug hidden sm:block">
                {action.desc}
              </div>
            </div>
          </button>
        ))}
      </div>
    </div>
  );
}
