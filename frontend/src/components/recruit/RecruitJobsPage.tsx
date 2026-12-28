import { useCallback, useEffect, useState } from 'react';
import { Briefcase, Plus, RefreshCw, Loader2, Sparkles, Trash2, Edit3, Scale, CheckCircle2 } from 'lucide-react';
import { recruitApi, type RecruitDimension, type RecruitJob, type MustRule } from '../../api/recruitApi';
import { PageHeader } from '../common/PageHeader';
import { CARD, INPUT, LABEL, ModalShell, Toggle, splitTags } from './recruitShared';

const DEFAULT_MUST: MustRule = {
  enabled: true, min_degree: '大专', degree_relaxable: true, degree_relax_deduction: 5, min_years: 0,
  cities: [], salary_gate_basis: 'min', max_salary_k: null, salary_float_ratio: 0.1,
  exclude_status: ['暂不考虑'], exclude_keywords: [], required_directions: [], skip_already_contacted: true,
  manual_review_keywords: ['薪资可谈', '随时到岗', '可议', '可商量', '期望可谈'],
};
const DEFAULT_DIMS: RecruitDimension[] = [
  { key: 'tech_stack', name: '专业/岗位能力匹配', weight: 40, description: '核心技能与岗位要求的重合度' },
  { key: 'project_exp', name: '项目/业绩成果', weight: 25, description: '可量化的成果与业务复杂度' },
  { key: 'experience_fit', name: '行业与工作经验匹配', weight: 20, description: '相关行业背景与年限匹配度' },
  { key: 'stability_fit', name: '稳定性与薪资地点', weight: 15, description: '任职稳定性、期望薪资与城市匹配' },
];
const DEFAULT_THR = { s_min: 80, a_min: 65, b_min: 50, c_min: 35 };

const blankJob = (): Partial<RecruitJob> & { name: string } => ({
  name: '', boss_job_id: '', city: '', salary_desc: '', jd_text: '',
  must: { ...DEFAULT_MUST }, dimensions: DEFAULT_DIMS.map((d) => ({ ...d })),
  thresholds: { ...DEFAULT_THR }, short_stint_penalty: 10, conflict_penalty: 15,
  greeting_template: '您好，看到您在{direction}方面的经历，和我们{job}比较匹配。方便发一份简历过来吗？我这边可以同步看下细节。',
  auto_greeting: false,
});

function normalizeWeights(dims: RecruitDimension[]): RecruitDimension[] {
  const total = dims.reduce((s, d) => s + Math.max(0, Number(d.weight) || 0), 0);
  if (total <= 0) return dims.map((d) => ({ ...d, weight: Math.round(100 / dims.length) }));
  let acc = 0;
  return dims.map((d, i) => {
    const w = i === dims.length - 1 ? Math.max(0, 100 - acc) : Math.max(0, Math.round((Number(d.weight) || 0) * 100 / total));
    acc += w;
    return { ...d, weight: w };
  });
}

function JobFormModal({ initial, presets, degrees, onClose, onSaved }: {
  initial: Partial<RecruitJob> & { name: string };
  presets: Record<string, RecruitDimension[]>;
  degrees: string[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [form, setForm] = useState<Partial<RecruitJob> & { name: string }>(() => ({
    ...blankJob(), ...initial,
    must: { ...DEFAULT_MUST, ...(initial.must || {}) },
    thresholds: { ...DEFAULT_THR, ...(initial.thresholds || {}) },
    dimensions: (initial.dimensions && initial.dimensions.length ? initial.dimensions : DEFAULT_DIMS).map((d) => ({ ...d })),
  }));
  const [saving, setSaving] = useState(false);
  const [aiBusy, setAiBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');

  const must = form.must as MustRule;
  const setMust = (patch: Partial<MustRule>) => setForm((f) => ({ ...f, must: { ...(f.must as MustRule), ...patch } }));
  const dims = form.dimensions || [];
  const dimSum = dims.reduce((s, d) => s + Number(d.weight || 0), 0);

  const save = async () => {
    if (!form.name.trim()) { setErr('请填写职位名称'); return; }
    setSaving(true); setErr('');
    try {
      const body = { ...form, dimensions: normalizeWeights(dims) };
      if (form.id) await recruitApi.updateJob(form.id, body);
      else await recruitApi.createJob(body);
      onSaved();
    } catch (e: any) { setErr(e.message); }
    finally { setSaving(false); }
  };

  const genProfile = async () => {
    if ((form.jd_text || '').trim().length < 20) { setErr('请先粘贴完整 JD（至少 20 字）再生成 AI 人才画像'); return; }
    setAiBusy(true); setErr(''); setMsg('');
    try {
      const r = await recruitApi.aiProfile(form.jd_text || '', form.name || '');
      const s = r.must_suggestion || {};
      setForm((f) => ({
        ...f,
        dimensions: (r.dimensions || dims).map((d) => ({ ...d })),
        must: {
          ...(f.must as MustRule),
          min_degree: s.min_degree || (f.must as MustRule).min_degree,
          min_years: Number(s.min_years ?? (f.must as MustRule).min_years),
          required_directions: s.required_directions?.length ? s.required_directions : (f.must as MustRule).required_directions,
        },
      }));
      setMsg(`AI 画像已生成（岗位类型 ${r.job_kind}），已填入评分维度与粗筛建议，可继续微调后保存`);
    } catch (e: any) { setErr(e.message); }
    finally { setAiBusy(false); }
  };

  return (
    <ModalShell
      title={form.id ? `编辑职位：${form.name}` : '新建招聘职位与人才画像'}
      onClose={onClose}
      wide
      footer={
        <>
          <button className="pill-btn pill-soft" onClick={onClose}>取消</button>
          <button className="pill-btn pill-blue" disabled={saving} onClick={save}>{saving ? <Loader2 size={14} className="animate-spin" /> : null} 保存职位</button>
        </>
      }
    >
      <div className="space-y-5">
        {err && <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs px-3 py-2">{err}</div>}
        {msg && <div className="rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-xs px-3 py-2 flex items-center gap-2"><CheckCircle2 size={14} />{msg}</div>}

        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <div className="md:col-span-2"><label className={LABEL}>职位名称 *</label><input className={`${INPUT} w-full`} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="如：Java 后端开发工程师" /></div>
          <div><label className={LABEL}>工作城市</label><input className={`${INPUT} w-full`} value={form.city || ''} onChange={(e) => setForm({ ...form, city: e.target.value })} placeholder="深圳" /></div>
          <div><label className={LABEL}>薪资范围（如 15-25K）</label><input className={`${INPUT} w-full`} value={form.salary_desc || ''} onChange={(e) => setForm({ ...form, salary_desc: e.target.value })} placeholder="15-25K" /></div>
          <div><label className={LABEL}>BOSS 职位 ID（encryptJobId，可留空）</label><input className={`${INPUT} w-full`} value={form.boss_job_id || ''} onChange={(e) => setForm({ ...form, boss_job_id: e.target.value })} placeholder="从 BOSS 同步可自动填入" /></div>
        </div>

        <div>
          <div className="flex items-center justify-between mb-1.5">
            <label className="text-xs font-medium text-slate-300">职位描述 JD（用于 Must 建议与精评对照）</label>
            <button type="button" disabled={aiBusy} onClick={genProfile} className="pill-btn pill-purple text-xs">
              {aiBusy ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />} AI 生成人才画像与权重
            </button>
          </div>
          <textarea className={`${INPUT} w-full h-28 resize-y`} value={form.jd_text || ''} onChange={(e) => setForm({ ...form, jd_text: e.target.value })} placeholder="粘贴职位职责与任职要求…" />
        </div>

        {/* Must 粗筛 */}
        <div className="rounded-xl bg-surface-900/50 border border-slate-700/30 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h4 className="text-xs font-semibold text-slate-200">第一阶段 · G1–G6 列表粗筛规则（0 模型成本）</h4>
            <Toggle checked={must.enabled} onChange={(v) => setMust({ enabled: v })} label="启用粗筛" />
          </div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div>
              <label className={LABEL}>G1 最低学历</label>
              <select className={`${INPUT} w-full`} value={must.min_degree} onChange={(e) => setMust({ min_degree: e.target.value })}>
                {(degrees.length ? degrees : ['不限', '大专', '本科', '硕士', '博士']).map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
            </div>
            <div>
              <label className={LABEL}>G2 最低正式年限</label>
              <input type="number" min={0} max={50} className={`${INPUT} w-full`} value={must.min_years} onChange={(e) => setMust({ min_years: Number(e.target.value) })} />
            </div>
            <div>
              <label className={LABEL}>G4 期望月薪预算上限（K）</label>
              <input type="number" min={0} className={`${INPUT} w-full`} value={must.max_salary_k ?? ''} placeholder="留空取职位薪资上限" onChange={(e) => setMust({ max_salary_k: e.target.value === '' ? null : Number(e.target.value) })} />
            </div>
            <div>
              <label className={LABEL}>G4 薪资容忍上浮（%）</label>
              <input type="number" min={0} max={100} className={`${INPUT} w-full`} value={Math.round(must.salary_float_ratio * 100)} onChange={(e) => setMust({ salary_float_ratio: Number(e.target.value) / 100 })} />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-5">
            <Toggle checked={must.degree_relaxable} onChange={(v) => setMust({ degree_relaxable: v })} label="大专对本科等低一档可放宽（扣分）" />
            <Toggle checked={must.skip_already_contacted} onChange={(v) => setMust({ skip_already_contacted: v })} label="跳过已沟通过的人" />
            <label className="flex items-center gap-1 text-xs text-slate-400">薪资口径
              <select className="ml-1 px-2 py-1 rounded bg-slate-800 border border-slate-700 text-slate-200" value={must.salary_gate_basis} onChange={(e) => setMust({ salary_gate_basis: e.target.value as 'min' | 'max' })}>
                <option value="min">看期望下限（宽）</option><option value="max">看期望上限（严）</option>
              </select>
            </label>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div><label className={LABEL}>G3 可接受期望城市（逗号分隔，空=不限）</label><input className={`${INPUT} w-full`} defaultValue={must.cities.join(', ')} onBlur={(e) => setMust({ cities: splitTags(e.target.value) })} placeholder="深圳, 东莞" /></div>
            <div><label className={LABEL}>G5 意向排除词（逗号分隔）</label><input className={`${INPUT} w-full`} defaultValue={must.exclude_keywords.join(', ')} onBlur={(e) => setMust({ exclude_keywords: splitTags(e.target.value) })} placeholder="销售, 纯外包" /></div>
            <div><label className={LABEL}>G5 意向方向词（期望职位需命中任一，空=不限）</label><input className={`${INPUT} w-full`} defaultValue={must.required_directions.join(', ')} onBlur={(e) => setMust({ required_directions: splitTags(e.target.value) })} placeholder="Java, 后端" /></div>
            <div><label className={LABEL}>G6 排除求职状态</label><input className={`${INPUT} w-full`} defaultValue={must.exclude_status.join(', ')} onBlur={(e) => setMust({ exclude_status: splitTags(e.target.value) })} /></div>
            <div className="md:col-span-2"><label className={LABEL}>软例外留言词（留言命中时薪资/城市/状态超范围转人工复核，而非直接淘汰）</label><input className={`${INPUT} w-full`} defaultValue={must.manual_review_keywords.join(', ')} onBlur={(e) => setMust({ manual_review_keywords: splitTags(e.target.value) })} /></div>
          </div>
        </div>

        {/* 评分维度权重 */}
        <div className="rounded-xl bg-surface-900/50 border border-slate-700/30 p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="text-xs font-semibold text-slate-200 flex items-center gap-1.5"><Scale size={14} /> 第二阶段 · LLM 精评维度与权重（满分之和须为 100）</h4>
            <div className="flex items-center gap-2">
              <select className="px-2 py-1 rounded bg-slate-800 border border-slate-700 text-xs text-slate-200" defaultValue="" onChange={(e) => { const k = e.target.value; if (k && presets[k]) setForm((f) => ({ ...f, dimensions: presets[k].map((d) => ({ ...d })) })); }}>
                <option value="">套用岗位模板…</option>
                <option value="tech">研发技术岗</option><option value="ai">算法/AI岗</option><option value="function">职能岗</option><option value="general">通用综合岗</option>
              </select>
              <button type="button" className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200" onClick={() => setForm((f) => ({ ...f, dimensions: normalizeWeights(f.dimensions || []) }))}>一键归一化</button>
              <span className={`text-xs font-semibold ${dimSum === 100 ? 'text-emerald-400' : 'text-amber-400'}`}>当前总和 {dimSum}</span>
            </div>
          </div>
          {dims.map((d, i) => (
            <div key={d.key || i} className="grid grid-cols-12 gap-2 items-center">
              <input className={`${INPUT} col-span-4`} value={d.name} onChange={(e) => { const arr = [...dims]; arr[i] = { ...d, name: e.target.value }; setForm({ ...form, dimensions: arr }); }} />
              <div className="col-span-3 flex items-center gap-1">
                <input type="number" min={0} max={100} className={`${INPUT} w-full`} value={d.weight} onChange={(e) => { const arr = [...dims]; arr[i] = { ...d, weight: Number(e.target.value) }; setForm({ ...form, dimensions: arr }); }} />
                <span className="text-xs text-slate-500">分</span>
              </div>
              <input className={`${INPUT} col-span-4`} value={d.description || ''} placeholder="评分要点" onChange={(e) => { const arr = [...dims]; arr[i] = { ...d, description: e.target.value }; setForm({ ...form, dimensions: arr }); }} />
              <button type="button" disabled={dims.length <= 1} className="col-span-1 text-slate-500 hover:text-rose-400 disabled:opacity-30 flex justify-center" onClick={() => setForm({ ...form, dimensions: dims.filter((_, j) => j !== i) })}><Trash2 size={14} /></button>
            </div>
          ))}
          <button type="button" className="text-xs text-sky-400 hover:underline" onClick={() => setForm({ ...form, dimensions: [...dims, { key: `dim_${Date.now()}`, name: '新维度', weight: 10, description: '' }] })}>+ 添加评分维度</button>
          <div className="grid grid-cols-2 md:grid-cols-6 gap-3 pt-2 border-t border-slate-800">
            {(['s_min', 'a_min', 'b_min', 'c_min'] as const).map((k, idx) => (
              <div key={k}><label className={LABEL}>{['S', 'A', 'B', 'C'][idx]} 级最低分</label><input type="number" className={`${INPUT} w-full`} value={(form.thresholds as any)?.[k] ?? DEFAULT_THR[k]} onChange={(e) => setForm((f) => ({ ...f, thresholds: { ...(f.thresholds || DEFAULT_THR), [k]: Number(e.target.value) } }))} /></div>
            ))}
            <div><label className={LABEL}>短任期扣分</label><input type="number" className={`${INPUT} w-full`} value={form.short_stint_penalty ?? 10} onChange={(e) => setForm({ ...form, short_stint_penalty: Number(e.target.value) })} /></div>
            <div><label className={LABEL}>履历矛盾扣分</label><input type="number" className={`${INPUT} w-full`} value={form.conflict_penalty ?? 15} onChange={(e) => setForm({ ...form, conflict_penalty: Number(e.target.value) })} /></div>
          </div>
        </div>

        <div className="rounded-xl bg-surface-900/50 border border-slate-700/30 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h4 className="text-xs font-semibold text-slate-200">打招呼话术模板</h4>
            <Toggle checked={!!form.auto_greeting} onChange={(v) => setForm({ ...form, auto_greeting: v })} label="允许 AI 结合简历亮点生成个性化开场白（模板兜底）" />
          </div>
          <textarea className={`${INPUT} w-full h-20 resize-none`} value={form.greeting_template || ''} onChange={(e) => setForm({ ...form, greeting_template: e.target.value })} />
          <p className="text-[11px] text-slate-500">支持占位符 {'{direction}'}（候选人期望方向）、{'{job}'}（职位名）。自动打招呼模式仅在任务执行时且粗筛 pass 达线才发送。</p>
        </div>
      </div>
    </ModalShell>
  );
}

export default function RecruitJobsPage() {
  const [jobs, setJobs] = useState<RecruitJob[]>([]);
  const [presets, setPresets] = useState<Record<string, RecruitDimension[]>>({});
  const [degrees, setDegrees] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [editing, setEditing] = useState<Partial<RecruitJob> & { name: string } | null>(null);
  const [deletingId, setDeletingId] = useState<string>('');
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [list, c] = await Promise.all([recruitApi.jobs(), recruitApi.constants()]);
      setJobs(list);
      setPresets(c.dimension_presets || {});
      setDegrees(c.degrees || []);
      setErr('');
    } catch (e: any) { setErr(e.message); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const syncBoss = async () => {
    setSyncing(true); setErr(''); setMsg('');
    try {
      const r = await recruitApi.syncJobs();
      setJobs(r.jobs || []);
      setMsg(r.message || '已从 BOSS 同步在招职位（已保留本地自定义粗筛规则与权重）');
    } catch (e: any) { setErr(e.message); }
    finally { setSyncing(false); }
  };

  return (
    <div className="p-5 space-y-4 animate-fade-in overflow-y-auto scrollbar-thin h-full">
      <PageHeader
        icon={<Briefcase size={24} />}
        accent="sky"
        title="招聘职位与人才画像"
        subtitle="同步 BOSS 企业端在招职位或手动录入 JD，配置 Must 粗筛规则与两段式评分权重"
        note="首次使用建议先点击「同步 BOSS 在招职位」（需先在企业端概览页扫码登录 BOSS 招聘账号），再按岗位补充 Must 条件。"
        actions={
          <>
            <button className="pill-btn pill-teal" disabled={syncing} onClick={syncBoss}>
              {syncing ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} {syncing ? '正在同步 BOSS…' : '同步 BOSS 在招职位'}
            </button>
            <button className="pill-btn pill-blue" onClick={() => setEditing(blankJob())}><Plus size={15} /> 新建职位</button>
          </>
        }
      />

      {err && <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 text-rose-300 text-sm px-4 py-3">{err}</div>}
      {msg && <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 text-emerald-300 text-sm px-4 py-3">{msg}</div>}

      {loading && jobs.length === 0 ? (
        <div className="py-16 text-center text-slate-500 text-sm"><Loader2 className="animate-spin inline mr-2" size={16} />加载职位中…</div>
      ) : jobs.length === 0 ? (
        <div className={`${CARD} p-12 text-center`}>
          <Briefcase size={36} className="mx-auto text-slate-600 mb-3" />
          <p className="text-sm text-slate-300">暂无招聘职位档案</p>
          <p className="text-xs text-slate-500 mt-1 mb-5">可从 BOSS 一键同步在招职位，或手动粘贴 JD 让 AI 自动生成人才画像</p>
          <button className="pill-btn pill-blue" onClick={() => setEditing(blankJob())}><Plus size={14} /> 手动新建第一个职位</button>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 xl:grid-cols-3 gap-4">
          {jobs.map((j) => (
            <div key={j.id} className={`${CARD} p-5 flex flex-col gap-3`}>
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <h3 className="text-sm font-semibold text-slate-100 truncate">{j.name}</h3>
                  <p className="text-xs text-slate-400 mt-0.5">{j.city || '未填城市'} · {j.salary_desc || '薪资面议/未填'}</p>
                </div>
                <span className={`text-[10px] px-2 py-0.5 rounded-full shrink-0 ${j.source === 'boss_sync' || j.boss_job_id ? 'bg-sky-500/15 text-sky-300' : 'bg-slate-700/40 text-slate-400'}`}>
                  {j.boss_job_id ? '已关联 BOSS' : '手动档案'}
                </span>
              </div>

              <div className="flex flex-wrap gap-1.5 text-[11px]">
                <span className="px-2 py-0.5 rounded bg-surface-900/80 border border-slate-700/40 text-slate-300">学历 ≥{j.must?.min_degree || '不限'}</span>
                <span className="px-2 py-0.5 rounded bg-surface-900/80 border border-slate-700/40 text-slate-300">经验 ≥{j.must?.min_years ?? 0}年</span>
                {j.must?.max_salary_k ? <span className="px-2 py-0.5 rounded bg-surface-900/80 border border-slate-700/40 text-slate-300">预算 ≤{j.must.max_salary_k}K</span> : null}
                {j.must?.cities?.length ? <span className="px-2 py-0.5 rounded bg-surface-900/80 border border-slate-700/40 text-slate-300">{j.must.cities.join('/')}</span> : null}
                {j.must?.enabled === false && <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-300">粗筛已停用</span>}
              </div>

              <p className="text-xs text-slate-500 line-clamp-2 leading-relaxed min-h-[2.4em]">{(j.jd_text || '').replace(/\n/g, ' ') || '未填写 JD 正文'}</p>

              <div className="pt-2 border-t border-slate-800 space-y-1 text-[11px] text-slate-400">
                <div className="flex flex-wrap gap-x-3 gap-y-1">
                  {(j.dimensions || []).slice(0, 5).map((d) => <span key={d.key}>{d.name} <b className="text-slate-300">{d.weight}%</b></span>)}
                </div>
                <div className="text-slate-500">分级线 S≥{j.thresholds?.s_min} A≥{j.thresholds?.a_min} B≥{j.thresholds?.b_min} · 招呼模板 {j.auto_greeting ? 'AI+模板' : '纯模板'}</div>
              </div>

              <div className="flex items-center justify-end gap-2 pt-1">
                {deletingId === j.id ? (
                  <>
                    <button className="pill-btn pill-rose text-xs" onClick={async () => { try { await recruitApi.deleteJob(j.id); setDeletingId(''); await load(); } catch (e: any) { setErr(e.message); } }}>确认删除</button>
                    <button className="pill-btn pill-soft text-xs" onClick={() => setDeletingId('')}>取消</button>
                  </>
                ) : (
                  <>
                    <button className="pill-btn pill-soft text-xs text-rose-300" onClick={() => { setDeletingId(j.id); setTimeout(() => setDeletingId((cur) => (cur === j.id ? '' : cur)), 4000); }}><Trash2 size={13} /> 删除</button>
                    <button className="pill-btn pill-blue text-xs" onClick={() => setEditing(j)}><Edit3 size={13} /> 编辑画像与规则</button>
                  </>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {editing && <JobFormModal initial={editing} presets={presets} degrees={degrees} onClose={() => setEditing(null)} onSaved={async () => { setEditing(null); await load(); }} />}
    </div>
  );
}

