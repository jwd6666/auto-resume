import { Sparkles, FileSearch, PenTool, Palette, Target } from 'lucide-react';

interface Props {
  onNavigate?: () => void;
}

export function ResumeAgentCard({ onNavigate }: Props) {
  const features = [
    { icon: <FileSearch size={14} />, label: '智能诊断', desc: '深度分析问题', color: 'bg-blue-500' },
    { icon: <PenTool size={14} />, label: '内容优化', desc: '突出核心优势', color: 'bg-indigo-500' },
    { icon: <Palette size={14} />, label: '格式美化', desc: '专业排版布局', color: 'bg-purple-500' },
    { icon: <Target size={14} />, label: '匹配度分析', desc: '贴合目标岗位', color: 'bg-pink-500' },
  ];

  return (
    <div className="card card-lift p-5 flex flex-col h-full relative overflow-hidden animate-slide-up" style={{ animationDelay: '140ms' }}>
      <div className="relative">
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-purple-500 text-white flex items-center justify-center shadow-sm">
              <Sparkles size={16} />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-100">简历优化 Agent</h3>
              <p className="text-[11px] text-slate-500">AI 智能优化，提升竞争力</p>
            </div>
          </div>
          <span className="badge-new">AI 修改</span>
        </div>

        <button onClick={onNavigate} className="pill-btn pill-purple w-full !py-2.5 !text-xs">
          <Sparkles size={14} />
          开始优化简历 →
        </button>

        <div className="mt-4 grid grid-cols-2 gap-2">
          {features.map((f, i) => (
            <div
              key={i}
              className="flex items-center gap-2 p-2 rounded-xl bg-slate-950/40 border border-slate-800/80 hover:border-indigo-500/30 transition-colors group"
            >
              <div className={`w-7 h-7 rounded-lg ${f.color} text-white flex items-center justify-center shrink-0 shadow-sm`}>
                {f.icon}
              </div>
              <div className="min-w-0">
                <div className="text-xs font-medium text-slate-200 truncate">{f.label}</div>
                <div className="text-[10px] text-slate-500 truncate">{f.desc}</div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
