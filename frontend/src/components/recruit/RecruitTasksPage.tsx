import { useCallback, useEffect, useRef, useState } from 'react';
import { ListTodo, Plus, Loader2, Play, Pause, Square, ChevronDown, ChevronUp, Terminal, ShieldAlert, RefreshCw, Sparkles } from 'lucide-react';
import { recruitApi, type ModelItem, type RecruitJob, type RecruitTaskRow } from '../../api/recruitApi';
import { authApi } from '../../api/authApi';
import { PageHeader } from '../common/PageHeader';
import { CARD, INPUT, LABEL, TASK_STATUS_META, Toggle, fmtTime } from './recruitShared';

const AI_BASE = { enabled: true, api_key: '', base_url: '', resume: '', expect_jd: '' };

function TaskCreateCard({ jobs, textModels, visionModels, cities, softwareLoggedIn, onCreated }: {
  jobs: RecruitJob[]; textModels: ModelItem[]; visionModels: ModelItem[];
  cities: { name: string; code: string }[]; softwareLoggedIn: boolean; onCreated: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [jobRef, setJobRef] = useState('');
  const [sourceMode, setSourceMode] = useState<'recommend' | 'search' | 'greeting'>('recommend');
  const [execMode, setExecMode] = useState<'dry_run' | 'auto_greet'>('dry_run');
  const [keywords, setKeywords] = useState('');
  const [cityCode, setCityCode] = useState('-2');
  const [modelIdx, setModelIdx] = useState('');
  const [visionIdx, setVisionIdx] = useState('');
  const [enableLlm, setEnableLlm] = useState(true);
  const [maxList, setMaxList] = useState(80);
  const [roundLimit, setRoundLimit] = useState(5);
  const [maxReads, setMaxReads] = useState(30);
  const [intervalSec, setIntervalSec] = useState(18);
  const [minScore, setMinScore] = useState(75);
  const [maxGreets, setMaxGreets] = useState(10);
  const [cooldownEvery, setCooldownEvery] = useState(40);
  const [cooldownMin, setCooldownMin] = useState(30);
  const [showAdv, setShowAdv] = useState(false);
  const [markRead, setMarkRead] = useState(false);
  const [confirmGreet, setConfirmGreet] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');

  useEffect(() => { if (!jobRef && jobs.length) setJobRef(jobs[0].id); }, [jobs, jobRef]);

  const submit = async (autoStart: boolean) => {
    if (!jobRef) { setErr('请先选择关联职位档案（若无请先创建或同步职位）'); return; }
    if (execMode === 'auto_greet' && autoStart && !confirmGreet) { setErr('自动打招呼模式请先勾选确认风险'); return; }
    setBusy(true); setErr(''); setMsg('');
    try {
      const tm = modelIdx !== '' ? textModels[Number(modelIdx)] : null;
      const vm = visionIdx !== '' ? visionModels[Number(visionIdx)] : null;
      const r = await recruitApi.createTask({
        job_ref: jobRef,
        source_mode: sourceMode,
        exec_mode: execMode,
        keywords,
        city_code: cityCode,
        max_list_count: maxList,
        round_candidate_limit: roundLimit,
        max_resume_reads: maxReads,
        interval_seconds: Math.max(15, intervalSec),
        auto_contact_min_score: minScore,
        max_greets: maxGreets,
        daily_greet_limit: 80,
        cooldown_every: cooldownEvery,
        cooldown_minutes: cooldownMin,
        enable_llm_score: enableLlm,
        allow_mark_read_in_greeting: sourceMode === 'greeting' ? markRead : false,
        vision_provider: vm?.provider || '',
        vision_model: vm?.model || '',
        ai_config: tm ? { ...AI_BASE, provider: tm.provider, model: tm.model } : null,
        auto_start: autoStart,
        confirm_auto_greet: autoStart && confirmGreet,
      });
      setMsg(autoStart ? `任务「${r.name}」已启动` : `任务已保存为草稿，可在下方手动启动`);
      setConfirmGreet(false);
      onCreated();
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <div className={`${CARD} overflow-hidden`}>
      <button className="w-full flex items-center justify-between px-5 py-4 hover:bg-white/[0.02] transition-colors" onClick={() => setOpen(!open)}>
        <span className="flex items-center gap-2 text-sm font-semibold text-slate-100"><Plus size={16} className="text-sky-400" /> 新建招聘筛选任务</span>
        {open ? <ChevronUp size={16} className="text-slate-400" /> : <ChevronDown size={16} className="text-slate-400" />}
      </button>
      {open && (
        <div className="px-5 pb-5 pt-2 border-t border-slate-800/80 space-y-4">
          {err && <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs px-3 py-2">{err}</div>}
          {msg && <div className="rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-xs px-3 py-2">{msg}</div>}

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div>
              <label className={LABEL}>关联职位画像 *</label>
              <select className={`${INPUT} w-full`} value={jobRef} onChange={(e) => setJobRef(e.target.value)}>
                {jobs.map((j) => <option key={j.id} value={j.id}>{j.name}{j.city ? `（${j.city}）` : ''}</option>)}
                {!jobs.length && <option value="">请先到「职位与人才画像」创建职位</option>}
              </select>
            </div>
            <div>
              <label className={LABEL}>采集来源模式</label>
              <div className="flex gap-1.5">
                {([['recommend', '推荐牛人'], ['search', '搜索牛人'], ['greeting', '新招呼']] as const).map(([v, label]) => (
                  <button key={v} type="button" onClick={() => setSourceMode(v)} className={`flex-1 py-2 rounded-xl text-xs border transition-colors ${sourceMode === v ? 'bg-blue-500/20 border-blue-500/50 text-blue-200 font-medium' : 'bg-surface-900/50 border-slate-700/40 text-slate-400'}`}>{label}</button>
                ))}
              </div>
            </div>
            <div>
              <label className={LABEL}>执行模式（默认只读安全模式）</label>
              <div className="flex gap-1.5">
                <button type="button" onClick={() => setExecMode('dry_run')} className={`flex-1 py-2 rounded-xl text-xs border ${execMode === 'dry_run' ? 'bg-emerald-500/15 border-emerald-500/50 text-emerald-300 font-medium' : 'bg-surface-900/50 border-slate-700/40 text-slate-400'}`}>dry_run 只筛选评分</button>
                <button type="button" onClick={() => setExecMode('auto_greet')} className={`flex-1 py-2 rounded-xl text-xs border ${execMode === 'auto_greet' ? 'bg-amber-500/15 border-amber-500/50 text-amber-300 font-medium' : 'bg-surface-900/50 border-slate-700/40 text-slate-400'}`}>自动打招呼</button>
              </div>
            </div>
          </div>

          {sourceMode === 'search' && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div><label className={LABEL}>搜索关键词（岗位/技能词）</label><input className={`${INPUT} w-full`} value={keywords} onChange={(e) => setKeywords(e.target.value)} placeholder="如：Java 后端" /></div>
              <div>
                <label className={LABEL}>搜索城市</label>
                <select className={`${INPUT} w-full`} value={cityCode} onChange={(e) => setCityCode(e.target.value)}>
                  {(cities.length ? cities : [{ name: '全国', code: '-2' }]).map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}
                </select>
              </div>
            </div>
          )}

          {sourceMode === 'greeting' && (
            <div className="rounded-xl bg-amber-500/10 border border-amber-500/20 p-3 flex items-center justify-between gap-4">
              <p className="text-xs text-amber-200/90 leading-relaxed">新招呼默认通过只读接口获取会话与简历，<b>不会点开未读消息</b>（避免误标已读导致 HR 漏回）。开启「允许点开未读」会真实触发已读，请谨慎。</p>
              <Toggle checked={markRead} onChange={setMarkRead} label="允许点开未读" />
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className={LABEL}>文本精评模型</label>
              <select className={`${INPUT} w-full`} value={modelIdx} onChange={(e) => setModelIdx(e.target.value)}>
                <option value="">自动使用模型管理当前模型（推荐）</option>
                {textModels.map((m, i) => <option key={`${m.provider}|${m.model}`} value={i}>{m.label}</option>)}
              </select>
            </div>
            <div>
              <label className={LABEL}>多模态兜底模型（Canvas 简历截图识别用）</label>
              <select className={`${INPUT} w-full`} value={visionIdx} onChange={(e) => setVisionIdx(e.target.value)}>
                <option value="">自动选择多模态模型（推荐）</option>
                {visionModels.map((m, i) => <option key={`${m.provider}|${m.model}`} value={i}>{m.label}</option>)}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
            <div><label className={LABEL}>本轮最多精评人数</label><input type="number" min={1} max={100} className={`${INPUT} w-full`} value={roundLimit} onChange={(e) => setRoundLimit(Number(e.target.value))} /></div>
            <div><label className={LABEL}>列表采集上限</label><input type="number" min={10} max={500} className={`${INPUT} w-full`} value={maxList} onChange={(e) => setMaxList(Number(e.target.value))} /></div>
            <div><label className={LABEL}>最多新读简历数</label><input type="number" min={1} className={`${INPUT} w-full`} value={maxReads} onChange={(e) => setMaxReads(Number(e.target.value))} /></div>
            <div><label className={LABEL}>处理间隔（≥15秒）</label><input type="number" min={15} max={180} className={`${INPUT} w-full`} value={intervalSec} onChange={(e) => setIntervalSec(Number(e.target.value))} /></div>
            <div><label className={LABEL}>触发达线分数</label><input type="number" min={0} max={100} className={`${INPUT} w-full`} value={minScore} onChange={(e) => setMinScore(Number(e.target.value))} /></div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-5">
              <Toggle checked={enableLlm} onChange={setEnableLlm} label="启用 LLM 精评（关闭则纯规则预估，0 模型成本）" />
              <button type="button" className="text-xs text-sky-400 hover:underline" onClick={() => setShowAdv(!showAdv)}>{showAdv ? '收起高级参数' : '展开节奏冷却参数'}</button>
            </div>
            <p className="text-[11px] text-slate-500">提示：首轮建议本轮精评人数设 3–5 人小样本验证画像准确度，不要一上来跑大批。</p>
          </div>

          {showAdv && (
            <div className="grid grid-cols-3 gap-3 rounded-xl bg-surface-900/40 border border-slate-800 p-3">
              <div><label className={LABEL}>单次最多打招呼</label><input type="number" min={0} max={200} className={`${INPUT} w-full`} value={maxGreets} onChange={(e) => setMaxGreets(Number(e.target.value))} /></div>
              <div><label className={LABEL}>每处理 N 人长冷却</label><input type="number" min={5} max={200} className={`${INPUT} w-full`} value={cooldownEvery} onChange={(e) => setCooldownEvery(Number(e.target.value))} /></div>
              <div><label className={LABEL}>长冷却分钟数</label><input type="number" min={1} max={120} className={`${INPUT} w-full`} value={cooldownMin} onChange={(e) => setCooldownMin(Number(e.target.value))} /></div>
            </div>
          )}

          {execMode === 'auto_greet' && (
            <div className="rounded-xl bg-amber-500/10 border border-amber-500/30 p-4 space-y-3">
              <div className="flex items-start gap-2.5">
                <ShieldAlert size={18} className="text-amber-400 shrink-0 mt-0.5" />
                <div className="text-xs text-amber-100/90 leading-relaxed">
                  <b>自动打招呼会真实发送 BOSS 消息</b>，且需要已登录软件账号（用于云端模型计费与身份校验）。系统只对<b>粗筛 pass、非 review、分数达线且未沟通过</b>的候选人触达；结果未知（unknown）绝不自动重发，连续 2 次 unknown 自动熔断触达。请先小样本 dry_run 确认质量后再开启。
                </div>
              </div>
              {!softwareLoggedIn && <div className="text-xs text-rose-300">当前未登录软件账号：启动 auto_greet 会被后端拒绝（401）。可先使用 dry_run 模式。</div>}
              <label className="flex items-center gap-2 text-xs text-slate-200 cursor-pointer">
                <input type="checkbox" className="accent-amber-500" checked={confirmGreet} onChange={(e) => setConfirmGreet(e.target.checked)} />
                我已理解平台风控风险，确认授权本次任务对上述合格候选人自动打招呼
              </label>
            </div>
          )}

          <div className="flex items-center gap-3 pt-1">
            <button className="pill-btn pill-soft" disabled={busy || !jobs.length} onClick={() => submit(false)}>保存为草稿（不启动）</button>
            <button className="pill-btn pill-blue" disabled={busy || !jobs.length} onClick={() => submit(true)}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />} 立即开始筛选
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export default function RecruitTasksPage() {
  const [tasks, setTasks] = useState<RecruitTaskRow[]>([]);
  const [jobs, setJobs] = useState<RecruitJob[]>([]);
  const [textModels, setTextModels] = useState<ModelItem[]>([]);
  const [visionModels, setVisionModels] = useState<ModelItem[]>([]);
  const [cities, setCities] = useState<{ name: string; code: string }[]>([]);
  const [softwareLoggedIn, setSoftwareLoggedIn] = useState(false);
  const [latchOpen, setLatchOpen] = useState(false);
  const [err, setErr] = useState('');
  const [logTaskId, setLogTaskId] = useState<string>('');
  const [logs, setLogs] = useState<{ ts: string; level: string; msg: string }[]>([]);
  const [confirmStart, setConfirmStart] = useState<RecruitTaskRow | null>(null);
  const [confirmChecked, setConfirmChecked] = useState(false);
  const logRef = useRef<HTMLDivElement>(null);

  const loadTasks = useCallback(async () => {
    try {
      const [t, o] = await Promise.all([recruitApi.tasks(), recruitApi.overview()]);
      setTasks(t);
      setLatchOpen(!!o.runtime?.latch?.open);
      setErr('');
    } catch (e: any) { setErr(e.message); }
  }, []);

  useEffect(() => {
    let alive = true;
    (async () => {
      try { await authApi.cloudModels().catch(() => {}); } catch { /* 未登录忽略 */ }
      if (!alive) return;
      const [j, m, c] = await Promise.all([
        recruitApi.jobs().catch(() => []),
        recruitApi.models().catch(() => ({ text_models: [], vision_models: [], logged_in: false, current_provider: '' })),
        recruitApi.constants().catch(() => ({ cities: [] })),
      ]);
      if (!alive) return;
      setJobs(j);
      setTextModels(m.text_models || []);
      setVisionModels(m.vision_models || []);
      setCities(c.cities || []);
      setSoftwareLoggedIn(!!m.logged_in);
    })();
    loadTasks();
    const id = setInterval(loadTasks, 3000);
    return () => { alive = false; clearInterval(id); };
  }, [loadTasks]);

  useEffect(() => {
    if (!logTaskId) return;
    const pull = () => recruitApi.taskLogs(logTaskId, 200).then((r) => setLogs(r.items || [])).catch(() => {});
    pull();
    const id = setInterval(pull, 2500);
    return () => clearInterval(id);
  }, [logTaskId]);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [logs]);

  const doControl = async (t: RecruitTaskRow, action: 'start' | 'pause' | 'resume' | 'stop') => {
    setErr('');
    try {
      if (action === 'start') {
        const isAutoGreet = (t.config?.exec_mode === 'auto_greet');
        if (isAutoGreet) { setConfirmStart(t); setConfirmChecked(false); return; }
        await recruitApi.startTask(t.id, false);
      } else {
        await recruitApi.controlTask(t.id, action);
      }
      await loadTasks();
    } catch (e: any) { setErr(e.message); }
  };

  const activeStatuses = ['running', 'launching', 'awaiting_login', 'paused'];

  return (
    <div className="p-5 space-y-4 animate-fade-in overflow-y-auto scrollbar-thin h-full">
      <PageHeader
        icon={<ListTodo size={24} />}
        accent="purple"
        title="招聘筛选任务"
        subtitle="推荐牛人 / 搜索牛人 / 新招呼三种来源；先采全列表到内存，再按粗筛 → 精评 → 节奏触达执行"
        note="浏览器占用规则：同一个企业招聘 profile 同一时刻只能运行一个任务 / 登录窗口 / 职位同步，冲突时系统会明确提示当前占用者。"
        actions={<button className="pill-btn pill-soft" onClick={() => loadTasks()}><RefreshCw size={14} /> 刷新</button>}
      />

      {latchOpen && <div className="rounded-xl bg-red-500/10 border border-red-500/40 text-red-300 text-xs px-4 py-3">停止闩锁当前为开启状态：自动打招呼已被全局禁止，请先在企业端概览页完成人工核实并清除闩锁。</div>}
      {err && <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs px-4 py-3">{err}</div>}

      <TaskCreateCard jobs={jobs} textModels={textModels} visionModels={visionModels} cities={cities} softwareLoggedIn={softwareLoggedIn} onCreated={() => { loadTasks(); }} />

      {tasks.length === 0 ? (
        <div className={`${CARD} p-12 text-center`}>
          <Sparkles size={32} className="mx-auto text-slate-600 mb-3" />
          <p className="text-sm text-slate-300">还没有筛选任务</p>
          <p className="text-xs text-slate-500 mt-1">展开上方「新建招聘筛选任务」，建议先用 dry_run 模式跑 3–5 人验证画像</p>
        </div>
      ) : (
        <div className="space-y-3">
          {tasks.map((t) => {
            const sm = TASK_STATUS_META[t.status] || { label: t.status, cls: 'text-slate-300' };
            const running = activeStatuses.includes(t.status);
            const st = t.stats || {};
            return (
              <div key={t.id} className={`${CARD} p-4 space-y-3`}>
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <h3 className="text-sm font-semibold text-slate-100">{t.name}</h3>
                      <span className={`text-xs font-medium ${sm.cls}`}>● {sm.label}</span>
                      <span className={`text-[10px] px-2 py-0.5 rounded-full ${t.config?.exec_mode === 'auto_greet' ? 'bg-amber-500/15 text-amber-300' : 'bg-emerald-500/10 text-emerald-300'}`}>
                        {t.config?.exec_mode === 'auto_greet' ? '自动打招呼' : 'dry_run 只读'}
                      </span>
                    </div>
                    <p className="text-xs text-slate-400 mt-1 truncate">{t.last_msg || '暂无消息'}</p>
                    {t.breaker_reason && <p className="text-xs text-rose-400 mt-1">熔断原因：{t.breaker_reason}</p>}
                  </div>

                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    {!running ? (
                      <button className="pill-btn pill-teal text-xs" disabled={latchOpen && t.config?.exec_mode === 'auto_greet'} onClick={() => doControl(t, 'start')}><Play size={13} /> 启动</button>
                    ) : (
                      <>
                        {t.status === 'paused'
                          ? <button className="pill-btn pill-teal text-xs" onClick={() => doControl(t, 'resume')}><Play size={13} /> 恢复</button>
                          : <button className="pill-btn pill-amber text-xs" onClick={() => doControl(t, 'pause')}><Pause size={13} /> 暂停</button>}
                        <button className="pill-btn pill-rose text-xs" onClick={() => doControl(t, 'stop')}><Square size={13} /> 停止</button>
                      </>
                    )}
                    <button className="pill-btn pill-soft text-xs" onClick={() => setLogTaskId(logTaskId === t.id ? '' : t.id)}>
                      <Terminal size={13} /> 日志 {logTaskId === t.id ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
                    </button>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2 text-[11px]">
                  {[
                    ['列表采集', st.list_collected ?? st.collected ?? 0],
                    ['粗筛通过', st.stage1_pass ?? 0],
                    ['已精评', st.scored ?? 0],
                    ['已发招呼', st.greets_sent ?? 0],
                    ['结果未知', st.greets_unknown ?? 0],
                    ['新读简历', st.resume_reads ?? 0],
                  ].map(([label, val]) => (
                    <span key={String(label)} className="px-2.5 py-1 rounded-lg bg-surface-900/60 border border-slate-800 text-slate-300">{label} <b className="text-slate-100">{val}</b></span>
                  ))}
                  <span className="ml-auto text-slate-500">更新于 {fmtTime(t.updated_at || t.created_at)}</span>
                </div>

                {logTaskId === t.id && (
                  <div ref={logRef} className="mt-2 max-h-64 overflow-y-auto scrollbar-thin rounded-xl bg-black/40 border border-slate-800 p-3 font-mono text-[11px] space-y-1">
                    {logs.length === 0 ? <p className="text-slate-600">暂无日志</p> : logs.map((l, i) => (
                      <div key={i} className={l.level === 'ERROR' ? 'text-rose-400' : l.level === 'WARN' ? 'text-amber-300' : l.level === 'SUCCESS' ? 'text-emerald-300' : 'text-slate-300'}>
                        <span className="text-slate-600 mr-2">{l.ts}</span>{l.msg}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {confirmStart && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={() => setConfirmStart(null)}>
          <div className="w-full max-w-md rounded-2xl bg-slate-900 border border-slate-700 p-5 space-y-4" onClick={(e) => e.stopPropagation()}>
            <h3 className="text-base font-semibold text-slate-100 flex items-center gap-2"><ShieldAlert size={18} className="text-amber-400" /> 确认启动自动打招呼任务</h3>
            <p className="text-xs text-slate-300 leading-relaxed">即将启动「{confirmStart.name}」。系统会真实向粗筛 pass 且分数 ≥ {confirmStart.config?.auto_contact_min_score ?? 75} 的候选人发送招呼消息。请确认账号环境正常且话术已核对。</p>
            <label className="flex items-center gap-2 text-xs text-slate-200 cursor-pointer">
              <input type="checkbox" className="accent-amber-500" checked={confirmChecked} onChange={(e) => setConfirmChecked(e.target.checked)} />
              我已核实职位话术与候选人质量，确认授权本次自动打招呼
            </label>
            <div className="flex justify-end gap-2">
              <button className="pill-btn pill-soft" onClick={() => setConfirmStart(null)}>取消</button>
              <button className="pill-btn pill-blue" disabled={!confirmChecked} onClick={async () => {
                try { await recruitApi.startTask(confirmStart.id, true); setConfirmStart(null); await loadTasks(); }
                catch (e: any) { setErr(e.message); setConfirmStart(null); }
              }}>确认启动</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

