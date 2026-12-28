import { MessageCircle, Play, ListChecks, TrendingUp } from 'lucide-react';

interface Props {
  todaySent: number;
  dailyLimit: number;
  runningTasks: number;
  totalTasks: number;
}

export function StatsGrid({ todaySent, dailyLimit, runningTasks, totalTasks }: Props) {
  const pct = dailyLimit > 0 ? Math.min(100, Math.round((todaySent / dailyLimit) * 100)) : 0;

  const stats = [
    {
      label: '今日招呼',
      value: `${todaySent}`,
      suffix: `/ ${dailyLimit}`,
      icon: <MessageCircle size={20} />,
      footer: `今日目标完成 ${pct}%`,
      iconBg: 'bg-teal-500 text-white',
      bar: 'bg-teal-500',
      progress: pct,
    },
    {
      label: '运行中任务',
      value: `${runningTasks}`,
      suffix: '个正在跑',
      icon: <Play size={20} />,
      footer: runningTasks > 0 ? '自动招呼进行中' : '暂无运行中任务',
      iconBg: 'bg-emerald-500 text-white',
      bar: 'bg-emerald-500',
      progress: totalTasks > 0 ? (runningTasks / totalTasks) * 100 : 0,
    },
    {
      label: '任务总数',
      value: `${totalTasks}`,
      suffix: '个配置',
      icon: <ListChecks size={20} />,
      footer: '包含已保存的全部任务',
      iconBg: 'bg-indigo-500 text-white',
      bar: 'bg-indigo-500',
      progress: 100,
    },
    {
      label: '今日完成率',
      value: `${pct}%`,
      suffix: '达成率',
      icon: <TrendingUp size={20} />,
      footer: pct >= 100 ? '今日额度已打满' : '持续推进中',
      iconBg: 'bg-orange-500 text-white',
      bar: 'bg-orange-500',
      progress: pct,
    },
  ];

  return (
    <div className="grid grid-cols-2 xl:grid-cols-4 gap-3.5 animate-slide-up" style={{ animationDelay: '60ms' }}>
      {stats.map((s, i) => (
        <div key={i} className="card card-lift p-4 relative overflow-hidden">
          <div className="flex items-center justify-between mb-3">
            <span className="text-xs font-medium text-slate-500">{s.label}</span>
            <div className={`w-10 h-10 rounded-xl ${s.iconBg} shadow-md flex items-center justify-center`}>
              {s.icon}
            </div>
          </div>
          <div className="flex items-baseline gap-1.5">
            <span className="text-3xl font-bold text-slate-100 tabular-nums tracking-tight">{s.value}</span>
            <span className="text-xs text-slate-500">{s.suffix}</span>
          </div>
          <div className="mt-3">
            <div className="h-1.5 w-full rounded-full bg-slate-800/80 overflow-hidden">
              <div
                className={`h-full rounded-full ${s.bar} transition-all duration-500`}
                style={{ width: `${Math.max(4, Math.min(100, s.progress))}%` }}
              />
            </div>
            <p className="mt-1.5 text-[11px] text-slate-500">{s.footer}</p>
          </div>
        </div>
      ))}
    </div>
  );
}
