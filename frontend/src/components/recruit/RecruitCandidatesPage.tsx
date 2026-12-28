import { useCallback, useEffect, useMemo, useState } from 'react';
import { Users, Search, Download, RefreshCw, Loader2, FileSpreadsheet, X, CheckCircle2, AlertTriangle, Star, FileText, History, Send, MessageSquare, FileDown, Bookmark, RotateCcw, HandMetal } from 'lucide-react';
import { recruitApi, type CandidateRow, type RecruitJob } from '../../api/recruitApi';
import { authHeaders } from '../../api/common';
import { PageHeader } from '../common/PageHeader';
import { CARD, INPUT, TierBadge, PipelineBadge, fmtTime } from './recruitShared';

const ACTION_LABELS: Record<string, string> = {
  rescore: '重新筛选评分（纯本地，0 成本）',
  greet: '打招呼 / 首次沟通',
  send_message: '发送自定义消息',
  request_resume: '求附件简历',
  favorite: '收藏候选人',
  download_pdf: '下载附件简历 PDF',
};

const WRITE_ACTIONS = new Set(['greet', 'send_message', 'request_resume']);
const PIPE_STATUS_CLASS = (s?: string) =>
  s === 'contact_unknown' ? 'bg-yellow-500/10 border-yellow-500/30' : 'bg-surface-900/60 border-slate-700/40';

export default function RecruitCandidatesPage() {
  const [jobs, setJobs] = useState<RecruitJob[]>([]);
  const [jobRef, setJobRef] = useState('');
  const [tier, setTier] = useState('');
  const [pipe, setPipe] = useState('');
  const [keyword, setKeyword] = useState('');
  const [minScore, setMinScore] = useState('');
  const [page, setPage] = useState(1);
  const pageSize = 20;

  const [rows, setRows] = useState<CandidateRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');
  const [latchOpen, setLatchOpen] = useState(false);

  const [selected, setSelected] = useState<Record<string, { job_ref: string; cand_key: string }>>({});
  const [batchBusy, setBatchBusy] = useState(false);
  const [batchProg, setBatchProg] = useState<{ done: number; total: number; message: string } | null>(null);
  const [actionModal, setActionModal] = useState<string>('');
  const [customMsg, setCustomMsg] = useState('');
  const [forceRetry, setForceRetry] = useState(false);

  const [detail, setDetail] = useState<any | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  useEffect(() => {
    recruitApi.jobs().then(setJobs).catch(() => {});
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [r, ov] = await Promise.all([
        recruitApi.candidates({ job_ref: jobRef, tier, pipeline_status: pipe, keyword, min_score: minScore === '' ? undefined : Number(minScore), page, page_size: pageSize }),
        recruitApi.overview().catch(() => null),
      ]);
      setRows(r.items || []);
      setTotal(r.total || 0);
      if (ov) setLatchOpen(!!ov.runtime?.latch?.open);
      setErr('');
    } catch (e: any) { setErr(e.message); }
    finally { setLoading(false); }
  }, [jobRef, tier, pipe, keyword, minScore, page]);

  useEffect(() => { load(); }, [load]);

  const selList = useMemo(() => Object.values(selected), [selected]);
  const allPageChecked = rows.length > 0 && rows.every((r) => selected[`${r.job_ref}|${r.cand_key}`]);

  const toggleRow = (r: CandidateRow) => {
    const k = `${r.job_ref}|${r.cand_key}`;
    setSelected((s) => { const n = { ...s }; if (n[k]) delete n[k]; else n[k] = { job_ref: r.job_ref, cand_key: r.cand_key }; return n; });
  };

  const openDetail = async (r: CandidateRow) => {
    setDetailLoading(true);
    try {
      setDetail(await recruitApi.candidateDetail(r.job_ref, r.cand_key));
    } catch (e: any) { setErr(e.message); }
    finally { setDetailLoading(false); }
  };

  const openBatch = (action: string) => {
    if (!selList.length) { setErr('请先勾选至少 1 位候选人'); return; }
    setErr('');
    if (WRITE_ACTIONS.has(action)) {
      setActionModal(action);
      setCustomMsg('');
      setForceRetry(false);
    } else {
      executeBatch(action, '', false);
    }
  };

  const executeBatch = async (action: string, message: string, force: boolean) => {
    setBatchBusy(true); setErr(''); setNotice(''); setActionModal('');
    try {
      const items = selList.map((it) => ({ job_ref: it.job_ref, cand_key: it.cand_key, action, message, force }));
      let b = await recruitApi.batchAction({ action, items, message, force });
      const bid = b.batch_id;
      setBatchProg({ done: b.done || 0, total: b.total || selList.length, message: b.message || '正在执行…' });
      while (b.status === 'running' || b.status === 'pending') {
        await new Promise((res) => setTimeout(res, 2000));
        b = await recruitApi.batchStatus(bid);
        setBatchProg({ done: b.done || 0, total: b.total || selList.length, message: b.message || '正在执行…' });
      }
      const okCount = (b.results || []).filter((x) => x.status === 'sent' || x.status === 'skipped').length;
      const unkCount = (b.results || []).filter((x) => x.status === 'unknown').length;
      setNotice(`批量「${ACTION_LABELS[action] || action}」完成：共 ${b.total} 项，成功/跳过 ${okCount} 项${unkCount ? `，结果未知 ${unkCount} 项（请前往 BOSS 人工核实，未自动重发）` : ''}。`);
      setSelected({});
      await load();
    } catch (e: any) { setErr(e.message); }
    finally { setBatchBusy(false); setBatchProg(null); }
  };

  const doExport = async (format: 'csv' | 'md') => {
    try {
      const url = recruitApi.exportUrl({ job_ref: jobRef, tier, pipeline_status: pipe, min_score: minScore === '' ? -1 : Number(minScore) }, format);
      const res = await fetch(url, { headers: authHeaders() });
      if (!res.ok) throw new Error(`导出失败（${res.status}）`);
      const blob = await res.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `BOSS招聘候选人_${new Date().toISOString().slice(0, 10)}.${format === 'csv' ? 'csv' : 'md'}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    } catch (e: any) { setErr(e.message); }
  };

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="p-5 space-y-4 animate-fade-in overflow-y-auto scrollbar-thin h-full">
      <PageHeader
        icon={<Users size={24} />}
        accent="indigo"
        title="招聘候选人库"
        subtitle="按职位 / 等级 / 业务状态筛选，查看逐字原文核验证据，执行幂等批量触达或导出汇总表"
        note="状态带「结果未知」的候选人绝不自动重发；必须先人工去 BOSS 会话核实后，勾选「强制重试」再执行。"
        actions={
          <>
            <button className="pill-btn pill-soft" onClick={() => load()}><RefreshCw size={14} /> 刷新</button>
            <button className="pill-btn pill-teal" onClick={() => doExport('csv')}><FileSpreadsheet size={14} /> 导出 CSV（Excel）</button>
            <button className="pill-btn pill-soft" onClick={() => doExport('md')}><Download size={14} /> 导出 Markdown</button>
          </>
        }
      />

      {err && <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs px-4 py-3 flex justify-between"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-xs px-4 py-3">{notice}</div>}
      {latchOpen && <div className="rounded-xl bg-red-500/10 border border-red-500/40 text-red-300 text-xs px-4 py-3">停止闩锁已开启：打招呼、发消息、求简历等写动作已被锁定，请先在概览页人工核实并清除闩锁。</div>}

      {/* 筛选栏 */}
      <div className={`${CARD} p-4 grid grid-cols-2 md:grid-cols-6 gap-3 items-end`}>
        <div>
          <label className="block text-[11px] text-slate-500 mb-1">职位档案</label>
          <select className={`${INPUT} w-full`} value={jobRef} onChange={(e) => { setJobRef(e.target.value); setPage(1); }}>
            <option value="">全部职位</option>
            {jobs.map((j) => <option key={j.id} value={j.id}>{j.name}</option>)}
          </select>
        </div>
        <div>
          <label className="block text-[11px] text-slate-500 mb-1">等级</label>
          <select className={`${INPUT} w-full`} value={tier} onChange={(e) => { setTier(e.target.value); setPage(1); }}>
            <option value="">全部等级</option><option value="S">S 级</option><option value="A">A 级</option><option value="B">B 级</option><option value="C">C 级</option><option value="D">D 级</option>
          </select>
        </div>
        <div>
          <label className="block text-[11px] text-slate-500 mb-1">业务状态</label>
          <select className={`${INPUT} w-full`} value={pipe} onChange={(e) => { setPipe(e.target.value); setPage(1); }}>
            <option value="">全部状态</option>
            <option value="shortlisted">精选入围 S/A</option>
            <option value="scored">已精评</option>
            <option value="manual_review">待人工复核</option>
            <option value="greet_sent">已打招呼</option>
            <option value="contacted">已沟通/触达</option>
            <option value="contact_unknown">结果未知（待核实）</option>
            <option value="resume_requested">已求简历</option>
            <option value="rejected">粗筛淘汰</option>
          </select>
        </div>
        <div>
          <label className="block text-[11px] text-slate-500 mb-1">关键词（姓名/职位/技能）</label>
          <input className={`${INPUT} w-full`} value={keyword} onChange={(e) => { setKeyword(e.target.value); setPage(1); }} placeholder="搜索…" />
        </div>
        <div>
          <label className="block text-[11px] text-slate-500 mb-1">最低分</label>
          <input type="number" min={0} max={100} className={`${INPUT} w-full`} value={minScore} onChange={(e) => { setMinScore(e.target.value); setPage(1); }} placeholder="0" />
        </div>
        <div className="text-xs text-slate-400">共 <b className="text-slate-100">{total}</b> 人（已选 <b className="text-sky-300">{selList.length}</b> 人）</div>
      </div>

      {/* 批量操作工具栏 */}
      {selList.length > 0 && (
        <div className={`${CARD} p-3 px-4 flex flex-wrap items-center gap-2 border-sky-500/30`}>
          <span className="text-xs text-sky-300 font-medium mr-2">已选 {selList.length} 人：</span>
          <button disabled={batchBusy} className="pill-btn pill-soft text-xs" onClick={() => openBatch('rescore')}><RotateCcw size={13} /> 重算评分</button>
          <button disabled={batchBusy || latchOpen} className="pill-btn pill-teal text-xs" onClick={() => openBatch('greet')}><HandMetal size={13} /> 打招呼</button>
          <button disabled={batchBusy || latchOpen} className="pill-btn pill-soft text-xs" onClick={() => openBatch('send_message')}><MessageSquare size={13} /> 发消息</button>
          <button disabled={batchBusy || latchOpen} className="pill-btn pill-blue text-xs" onClick={() => openBatch('request_resume')}><Send size={13} /> 求简历</button>
          <button disabled={batchBusy} className="pill-btn pill-soft text-xs" onClick={() => openBatch('favorite')}><Bookmark size={13} /> 收藏</button>
          <button disabled={batchBusy} className="pill-btn pill-soft text-xs" onClick={() => openBatch('download_pdf')}><FileDown size={13} /> 下载附件 PDF</button>
          <button className="text-xs text-slate-500 hover:text-slate-300 ml-auto" onClick={() => setSelected({})}>清空选择</button>
        </div>
      )}
      {batchProg && <div className="rounded-xl bg-sky-500/10 border border-sky-500/30 text-sky-200 text-xs px-4 py-3 flex items-center gap-2"><Loader2 size={14} className="animate-spin" /> 批量执行中 {batchProg.done}/{batchProg.total}：{batchProg.message}</div>}

      {/* 表格 */}
      <div className={`${CARD} overflow-x-auto`}>
        <table className="w-full text-left text-xs min-w-[980px]">
          <thead>
            <tr className="border-b border-slate-800 text-slate-400 text-[11px]">
              <th className="py-3 px-3 w-10">
                <input type="checkbox" className="accent-blue-500" checked={allPageChecked} onChange={() => {
                  if (allPageChecked) { const n = { ...selected }; rows.forEach((r) => delete n[`${r.job_ref}|${r.cand_key}`]); setSelected(n); }
                  else { const n = { ...selected }; rows.forEach((r) => { n[`${r.job_ref}|${r.cand_key}`] = { job_ref: r.job_ref, cand_key: r.cand_key }; }); setSelected(n); }
                }} />
              </th>
              <th className="py-3 px-2">候选人</th>
              <th className="py-3 px-2">学历 / 年限 / 期望</th>
              <th className="py-3 px-2">期望城市 / 状态</th>
              <th className="py-3 px-2">评分</th>
              <th className="py-3 px-2">业务状态</th>
              <th className="py-3 px-2">说明 / 动作反馈</th>
            </tr>
          </thead>
          <tbody>
            {loading && rows.length === 0 ? (
              <tr><td colSpan={7} className="py-14 text-center text-slate-500"><Loader2 size={16} className="animate-spin inline mr-2" />加载中…</td></tr>
            ) : rows.length === 0 ? (
              <tr><td colSpan={7} className="py-14 text-center text-slate-500">暂无候选人。运行筛选任务后结果会自动汇总到这里。</td></tr>
            ) : rows.map((r) => {
              const ck = `${r.job_ref}|${r.cand_key}`;
              return (
                <tr key={ck} className="border-b border-slate-800/50 hover:bg-white/[0.03] cursor-pointer transition-colors" onClick={() => openDetail(r)}>
                  <td className="py-3 px-3" onClick={(e) => e.stopPropagation()}>
                    <input type="checkbox" className="accent-blue-500" checked={!!selected[ck]} onChange={() => toggleRow(r)} />
                  </td>
                  <td className="py-3 px-2">
                    <div className="font-medium text-slate-100">{r.name || '未获取姓名'}</div>
                    <div className="text-[10px] text-slate-500">{r.expect_position || r.card?.title || '方向未展示'}</div>
                  </td>
                  <td className="py-3 px-2 text-slate-300">
                    <div>{r.degree || '-'} · {r.experience_text || r.card?.experience_text || '-'}</div>
                    <div className="text-slate-400 text-[11px] mt-0.5">期望 {r.salary || '-'}</div>
                  </td>
                  <td className="py-3 px-2 text-slate-400">
                    <div>{r.expect_city || '-'}</div>
                    <div className="text-[11px] text-emerald-400/80 mt-0.5">{r.job_status || ''}</div>
                  </td>
                  <td className="py-3 px-2"><TierBadge tier={r.tier || undefined} score={r.score} stars={r.stars} /></td>
                  <td className="py-3 px-2"><PipelineBadge status={r.pipeline_status} msg={r.action_msg} /></td>
                  <td className="py-3 px-2 text-slate-400 max-w-[260px]">
                    <p className="truncate" title={r.action_msg}>{r.action_msg || (r.result?.summary || '点击查看详情')}</p>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="flex items-center justify-between text-xs text-slate-400">
        <span>第 {page} / {totalPages} 页</span>
        <div className="flex gap-2">
          <button disabled={page <= 1} className="pill-btn pill-soft text-xs" onClick={() => setPage((p) => Math.max(1, p - 1))}>上一页</button>
          <button disabled={page >= totalPages} className="pill-btn pill-soft text-xs" onClick={() => setPage((p) => p + 1)}>下一页</button>
        </div>
      </div>

      {(detail || detailLoading) && (
        <>
          <div className="fixed inset-0 bg-black/40 z-40" onClick={() => setDetail(null)} />
          <aside className="fixed right-0 top-0 bottom-0 w-full max-w-2xl z-50 bg-slate-900 border-l border-slate-700 shadow-2xl overflow-y-auto scrollbar-thin p-6 space-y-5">
            <div className="flex items-start justify-between gap-4">
              {detail ? (
                <div>
                  <h2 className="text-lg font-bold text-slate-100">{detail.name || '候选人详情'} <span className="text-xs font-normal text-slate-400 ml-2">{detail.job_info?.name}</span></h2>
                  <p className="text-xs text-slate-400 mt-1">{detail.degree || '-'} · {detail.experience_text || '-'} · 期望 {detail.salary || '-'} · {detail.expect_city || '-'}</p>
                </div>
              ) : <div className="text-sm text-slate-400">正在加载详情…</div>}
              <button className="p-1.5 rounded-lg bg-slate-800 text-slate-300 hover:text-white" onClick={() => setDetail(null)}><X size={18} /></button>
            </div>

            {detail && (
              <>
                <div className={`rounded-xl p-4 border ${PIPE_STATUS_CLASS(detail.pipeline_status)}`}>
                  <div className="flex items-center justify-between flex-wrap gap-3">
                    <div className="flex items-center gap-3">
                      <TierBadge tier={detail.tier || undefined} score={detail.score} stars={detail.stars} />
                      <PipelineBadge status={detail.pipeline_status} msg={detail.action_msg} />
                    </div>
                    <span className="text-[11px] text-slate-400">来源：{detail.source_mode} · 简历缓存：{detail.resume_text ? '已缓存' : '未读取'}</span>
                  </div>
                  {detail.action_msg && <p className="text-xs text-slate-200 mt-2">最近反馈：{detail.action_msg}</p>}
                  {detail.result?.summary && <p className="text-xs text-slate-300 mt-2 leading-relaxed">总结：{detail.result.summary}</p>}
                  {detail.result?.scored_by === 'rule' && <p className="text-[11px] text-amber-300 mt-2">注：本条为透明规则预估分（LLM 精评未成功或未开启），非模型精评结果。</p>}
                </div>

                {detail.stage1 && (
                  <div className="rounded-xl bg-surface-900/40 border border-slate-800 p-4 space-y-2 text-xs">
                    <h3 className="font-semibold text-slate-200">G1–G6 粗筛结果：{detail.stage1.status === 'pass' ? '通过 pass' : detail.stage1.status === 'review' ? '转人工 review' : '淘汰 reject'}</h3>
                    {(detail.stage1.reasons || []).map((r: string, i: number) => <p key={i} className="text-rose-300">✗ {r}</p>)}
                    {(detail.stage1.review_reasons || []).map((r: string, i: number) => <p key={i} className="text-amber-300">! {r}</p>)}
                    {(detail.stage1.soft_exceptions || []).map((r: string, i: number) => <p key={i} className="text-sky-300">↳ {r}</p>)}
                    {(detail.stage1.field_warnings || []).map((r: string, i: number) => <p key={i} className="text-slate-500">· 字段提示：{r}</p>)}
                  </div>
                )}

                {Array.isArray(detail.result?.dimensions) && detail.result.dimensions.length > 0 && (
                  <div className="space-y-2.5">
                    <h3 className="text-xs font-semibold text-slate-200 flex items-center gap-1.5"><Star size={13} className="text-amber-400" /> 维度得分与逐字证据核验</h3>
                    {detail.result.dimensions.map((d: any, i: number) => (
                      <div key={i} className="rounded-xl bg-surface-900/40 border border-slate-800 p-3.5 space-y-2">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-medium text-slate-200">{d.name} <span className="text-slate-500 font-normal">（满分 {d.max}）</span></span>
                          <b className="text-base text-slate-100">{d.score}</b>
                        </div>
                        {d.rationale && <p className="text-xs text-slate-400">{d.rationale}</p>}
                        {d.note && <p className="text-[11px] text-amber-300">{d.note}</p>}
                        <div className="space-y-1.5">
                          {(d.evidence || []).map((ev: any, j: number) => (
                            <div key={j} className={`text-[11px] rounded-lg px-2.5 py-1.5 border flex items-start gap-1.5 ${ev.verified ? 'bg-emerald-500/5 border-emerald-500/20 text-emerald-200' : 'bg-rose-500/5 border-rose-500/20 text-rose-300'}`}>
                              {ev.verified ? <CheckCircle2 size={13} className="shrink-0 mt-0.5 text-emerald-400" /> : <AlertTriangle size={13} className="shrink-0 mt-0.5 text-rose-400" />}
                              <span>「{ev.quote}」 <span className="text-slate-500 ml-1">{ev.verified ? '· 原文核验通过' : '· 未在原文中核实'}</span></span>
                            </div>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {(detail.result?.deductions?.length > 0 || detail.result?.risk_flags?.length > 0 || detail.result?.interview_questions?.length > 0) && (
                  <div className="space-y-3 text-xs">
                    {detail.result.deductions?.length > 0 && (
                      <div className="rounded-xl bg-amber-500/5 border border-amber-500/20 p-3.5 space-y-1.5">
                        <h4 className="font-semibold text-amber-300">确定性扣分项</h4>
                        {detail.result.deductions.map((d: any, i: number) => (
                          <div key={i} className="text-amber-100/90">- {d.reason}（-{d.points} 分）{(d.evidence || []).length ? `：${d.evidence.join('；')}` : ''}</div>
                        ))}
                      </div>
                    )}
                    {detail.result.risk_flags?.length > 0 && (
                      <div className="rounded-xl bg-surface-900/40 border border-slate-800 p-3.5 space-y-1">
                        <h4 className="font-semibold text-slate-300">待核实疑点（证据不足未扣分）</h4>
                        {detail.result.risk_flags.map((r: string, i: number) => <p key={i} className="text-slate-400">• {r}</p>)}
                      </div>
                    )}
                    {detail.result.interview_questions?.length > 0 && (
                      <div className="rounded-xl bg-surface-900/40 border border-slate-800 p-3.5 space-y-1">
                        <h4 className="font-semibold text-sky-300">建议面试追问问题</h4>
                        {detail.result.interview_questions.map((q: string, i: number) => <p key={i} className="text-slate-300">{i + 1}. {q}</p>)}
                      </div>
                    )}
                  </div>
                )}

                {detail.greeting_text && (
                  <div className="rounded-xl bg-surface-900/40 border border-slate-800 p-4">
                    <h3 className="text-xs font-semibold text-slate-200 mb-2">候选人主动留言</h3>
                    <p className="text-xs text-slate-300 whitespace-pre-wrap">{detail.greeting_text}</p>
                  </div>
                )}

                <div className="rounded-xl bg-surface-900/40 border border-slate-800 p-4 space-y-2">
                  <h3 className="text-xs font-semibold text-slate-200 flex items-center gap-1.5"><FileText size={13} /> 在线/附件简历正文</h3>
                  {detail.resume_text ? (
                    <pre className="text-xs text-slate-300 whitespace-pre-wrap font-sans leading-relaxed max-h-80 overflow-y-auto scrollbar-thin">{detail.resume_text}</pre>
                  ) : <p className="text-xs text-slate-500">尚未缓存简历正文（可在列表勾选后执行「求简历」或批量操作补充）。</p>}
                </div>

                <div className="rounded-xl bg-surface-900/40 border border-slate-800 p-4 space-y-2">
                  <h3 className="text-xs font-semibold text-slate-200 flex items-center gap-1.5"><History size={13} /> 动作历史（幂等记录）</h3>
                  {(detail.actions_history || []).length === 0 ? <p className="text-xs text-slate-500">暂无写动作记录</p> : (
                    <div className="space-y-2">
                      {detail.actions_history.map((a: any) => (
                        <div key={a.action_key || `${a.action_type}_${a.created_at}`} className="text-[11px] border-b border-slate-800/60 pb-1.5 last:border-0">
                          <div className="flex justify-between text-slate-300">
                            <span className="font-medium">{a.action_type} · <b className={a.status === 'sent' || a.status === 'confirmed' ? 'text-emerald-400' : a.status === 'unknown' ? 'text-yellow-300' : 'text-slate-400'}>{a.status}</b></span>
                            <span className="text-slate-500">{fmtTime(a.updated_at || a.created_at)}</span>
                          </div>
                          {a.result_msg && <p className="text-slate-500 mt-0.5">{a.result_msg}</p>}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </>
            )}
          </aside>
        </>
      )}

      {actionModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={() => setActionModal('')}>
          <div className="w-full max-w-lg rounded-2xl bg-slate-900 border border-slate-700 p-5 space-y-4" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-slate-100">确认批量执行：{ACTION_LABELS[actionModal]}</h3>
              <button onClick={() => setActionModal('')} className="text-slate-400 hover:text-white"><X size={18} /></button>
            </div>
            <p className="text-xs text-slate-300">即将对选中的 <b className="text-sky-300">{selList.length}</b> 位候选人执行「{ACTION_LABELS[actionModal]}」。写动作只通过 BOSS 官方页面按钮触发，完成后需 DOM 或系统消息证据确认。</p>

            {actionModal === 'send_message' && (
              <div>
                <label className="block text-xs text-slate-400 mb-1.5">发送内容（必填，同一批每位候选人发送前仍会核对会话身份）</label>
                <textarea className={`${INPUT} w-full h-24 resize-none`} value={customMsg} onChange={(e) => setCustomMsg(e.target.value)} placeholder="如：您好，您的经历与我们 Java 后端岗位很匹配，方便发一份附件简历进一步沟通吗？" />
              </div>
            )}
            {actionModal === 'greet' && (
              <div>
                <label className="block text-xs text-slate-400 mb-1.5">招呼语（留空则使用各职位已配置的招呼模板）</label>
                <textarea className={`${INPUT} w-full h-20 resize-none`} value={customMsg} onChange={(e) => setCustomMsg(e.target.value)} placeholder="可选自定义招呼语" />
              </div>
            )}

            <label className="flex items-start gap-2 text-xs text-slate-300 cursor-pointer bg-amber-500/5 border border-amber-500/20 rounded-xl p-3">
              <input type="checkbox" className="accent-amber-500 mt-0.5" checked={forceRetry} onChange={(e) => setForceRetry(e.target.checked)} />
              <span>强制重试（force）：我已前往 BOSS 人工核实过此前结果未知/失败记录，确认本次允许重新执行。未勾选时，幂等键已存在或结果未知的候选人会自动跳过。</span>
            </label>

            <div className="flex justify-end gap-2">
              <button className="pill-btn pill-soft" onClick={() => setActionModal('')}>取消</button>
              <button
                className="pill-btn pill-blue"
                disabled={actionModal === 'send_message' && !customMsg.trim()}
                onClick={() => executeBatch(actionModal, customMsg.trim(), forceRetry)}
              >确认执行</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
