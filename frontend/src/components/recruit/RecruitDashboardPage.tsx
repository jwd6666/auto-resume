import { useCallback, useEffect, useState } from 'react';
import { Building2, Users, UserPlus, Sparkles, ShieldAlert, RefreshCw, Loader2, QrCode, LogOut, XCircle, CheckCircle2, ArrowRight, ShieldCheck } from 'lucide-react';
import { recruitApi, type OverviewData, type RecruitTaskRow } from '../../api/recruitApi';
import { PageHeader } from '../common/PageHeader';
import { CARD, TierBadge, TASK_STATUS_META, fmtTime } from './recruitShared';

export default function RecruitDashboardPage({ onNavigate }: { onNavigate?: (menu: string) => void }) {
  const [ov, setOv] = useState<OverviewData | null>(null);
  const [tasks, setTasks] = useState<RecruitTaskRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');
  const [busyAction, setBusyAction] = useState('');
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearNote, setClearNote] = useState('');
  const [confirmLogout, setConfirmLogout] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [o, t] = await Promise.all([recruitApi.overview(), recruitApi.tasks()]);
      setOv(o);
      setTasks(t);
      setErr('');
    } catch (e: any) {
      setErr(e.message || '获取概览失败');
    }
  }, []);

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 4000);
    return () => clearInterval(id);
  }, [refresh]);

  const runLoginOp = async (kind: 'start' | 'stop' | 'logout') => {
    setBusyAction(kind);
    setErr('');
    try {
      if (kind === 'start') await recruitApi.loginStart();
      if (kind === 'stop') await recruitApi.loginStop();
      if (kind === 'logout') await recruitApi.loginLogout();
      await refresh();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusyAction('');
      setConfirmLogout(false);
    }
  };

  const latchOpen = !!ov?.runtime?.latch?.open;
  const latchInfo = ov?.runtime?.latch;
  const login = ov?.login;

  return (
    <div className="p-5 space-y-4 animate-fade-in overflow-y-auto scrollbar-thin h-full">
      <PageHeader
        icon={<Building2 size={24} />}
        accent="teal"
        title="BOSS 招聘助手 · 企业端概览"
        subtitle="独立企业招聘账号环境 · 推荐牛人 / 搜索牛人 / 新招呼三路采集 · 两段式证据核验评分"
        note="合规提醒：仅限本企业或已获授权的招聘账号使用。默认 dry_run 只读筛选不发送任何消息；自动触达仅限粗筛 pass 且非人工复核项。"
        actions={
          <>
            <button className="pill-btn pill-soft" onClick={() => refresh()}>
              <RefreshCw size={14} /> 刷新
            </button>
            <button className="pill-btn pill-blue" onClick={() => onNavigate?.('hr-tasks')}>
              新建筛选任务 <ArrowRight size={14} />
            </button>
          </>
        }
      />

      {err && <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 text-rose-300 text-sm px-4 py-3">{err}</div>}

      {latchOpen && (
        <div className="rounded-2xl border border-red-500/40 bg-red-500/10 p-4 space-y-3">
          <div className="flex items-start gap-3">
            <ShieldAlert size={22} className="text-red-400 shrink-0 mt-0.5" />
            <div className="flex-1">
              <div className="text-sm font-semibold text-red-300">停止闩锁已开启：所有自动触达与批量写动作已被锁定</div>
              <p className="text-xs text-red-200/80 mt-1">
                触发原因：{latchInfo?.reason || '平台风控或安全验证'}（触发时间：{fmtTime(latchInfo?.triggered_at) || '-'}）。
                这是防封号保护机制。请先在弹出的 BOSS 招聘浏览器中手动完成滑块/安全验证并确认账号正常，再回到此处清除闩锁。
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3 pl-9">
            <label className="flex items-center gap-2 text-xs text-slate-200 cursor-pointer">
              <input type="checkbox" checked={confirmClear} onChange={(e) => setConfirmClear(e.target.checked)} className="accent-emerald-500" />
              我已在 BOSS 浏览器人工完成安全验证并确认账号无异常
            </label>
            <input className="px-3 py-1.5 rounded-lg bg-surface-900/70 border border-slate-700/50 text-xs text-slate-200" placeholder="备注（可选）" value={clearNote} onChange={(e) => setClearNote(e.target.value)} />
            <button
              disabled={!confirmClear}
              className="pill-btn pill-teal"
              onClick={async () => {
                try { await recruitApi.clearLatch(clearNote); setConfirmClear(false); setClearNote(''); await refresh(); }
                catch (e: any) { setErr(e.message); }
              }}
            >
              清除停止闩锁
            </button>
          </div>
        </div>
      )}

      {/* 统计卡片 */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
        {[
          { label: '候选人库总数', val: ov?.total ?? 0, icon: <Users size={16} className="text-sky-400" /> },
          { label: '今日新入库', val: ov?.today_new ?? 0, icon: <UserPlus size={16} className="text-emerald-400" /> },
          { label: '已缓存简历精评', val: ov?.resume_cached_total ?? 0, icon: <Sparkles size={16} className="text-purple-400" /> },
          { label: '已触达/打招呼', val: ov?.greeted_total ?? 0, icon: <CheckCircle2 size={16} className="text-teal-400" /> },
          { label: '今日已打招呼', val: ov?.daily_greet_count ?? 0, icon: <ShieldCheck size={16} className="text-amber-400" /> },
          { label: '今日搜索次数', val: ov?.daily_search_count ?? 0, icon: <ShieldCheck size={16} className="text-slate-400" /> },
        ].map((s) => (
          <div key={s.label} className={`${CARD} p-4`}>
            <div className="flex items-center justify-between text-xs text-slate-400 mb-2"><span>{s.label}</span>{s.icon}</div>
            <div className="text-2xl font-bold text-slate-100 tabular-nums">{s.val}</div>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* 企业招聘账号登录卡片 */}
        <div className={`${CARD} p-5 space-y-4`}>
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-100 flex items-center gap-2"><QrCode size={16} className="text-teal-400" /> BOSS 企业招聘账号</h3>
            <span className={`text-xs px-2 py-0.5 rounded-full ${login?.has_login_session ? 'bg-emerald-500/15 text-emerald-300' : 'bg-slate-700/40 text-slate-400'}`}>
              {login?.has_login_session ? '已保存登录态' : '未登录'}
            </span>
          </div>
          <div className="text-xs space-y-1.5 text-slate-400">
            <div>会话状态：<span className="text-slate-200">{login?.session_state || 'idle'}</span></div>
            {login?.last_success_at && <div>最近登录成功：{fmtTime(login.last_success_at)}</div>}
            {login?.browser_busy_by && <div className="text-amber-300">浏览器正被占用：{login.browser_busy_by}</div>}
            <p className="text-slate-500 leading-relaxed pt-1">{login?.message || '使用独立 profile（boss_recruiter），与求职者端 BOSS 账号完全隔离。'}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button className="pill-btn pill-teal" disabled={!!busyAction || ov?.runtime.busy} onClick={() => runLoginOp('start')}>
              {busyAction === 'start' ? <Loader2 size={14} className="animate-spin" /> : <QrCode size={14} />}
              {login?.session_state === 'awaiting_login' ? '扫码窗口已打开' : '扫码登录 / 打开招聘浏览器'}
            </button>
            {login?.session_state === 'launching' || login?.session_state === 'awaiting_login' ? (
              <button className="pill-btn pill-soft" disabled={!!busyAction} onClick={() => runLoginOp('stop')}><XCircle size={14} /> 关闭登录窗口</button>
            ) : null}
            {login?.has_login_session && (
              confirmLogout ? (
                <button className="pill-btn pill-rose" onClick={() => runLoginOp('logout')}><LogOut size={14} /> 确认清除登录态</button>
              ) : (
                <button className="pill-btn pill-soft" onClick={() => { setConfirmLogout(true); setTimeout(() => setConfirmLogout(false), 4000); }}>退出招聘账号</button>
              )
            )}
          </div>
          <div className="pt-3 border-t border-slate-800 flex items-center justify-between text-xs">
            <span className="text-slate-400">运行状态：{ov?.runtime.busy ? <span className="text-emerald-300">{ov.runtime.busy_by || '忙碌中'}</span> : <span className="text-slate-500">空闲</span>}</span>
            <button className="text-sky-400 hover:underline" onClick={() => onNavigate?.('hr-candidates')}>进入候选人库 →</button>
          </div>
        </div>

        {/* 等级分布 */}
        <div className={`${CARD} p-5 space-y-3`}>
          <h3 className="text-sm font-semibold text-slate-100">候选人等级分布</h3>
          <div className="space-y-2.5">
            {(['S', 'A', 'B', 'C', 'D'] as const).map((t) => {
              const cnt = ov?.tiers?.[t] ?? 0;
              const total = ov?.total || 1;
              const pct = Math.min(100, Math.round((cnt / total) * 100));
              const labelMap: Record<string, string> = { S: 'S 级 · 强烈推荐', A: 'A 级 · 优先沟通', B: 'B 级 · 备选跟进', C: 'C 级 · 观望', D: 'D 级 · 不推荐/淘汰' };
              return (
                <div key={t}>
                  <div className="flex justify-between items-center mb-1"><TierBadge tier={t} /><span className="text-xs text-slate-400">{labelMap[t]}：<b className="text-slate-200">{cnt}</b></span></div>
                  <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden"><div className="h-full bg-gradient-to-r from-blue-500 to-teal-400" style={{ width: `${pct}%` }} /></div>
                </div>
              );
            })}
          </div>
        </div>

        {/* 流程状态 */}
        <div className={`${CARD} p-5 space-y-3`}>
          <h3 className="text-sm font-semibold text-slate-100">触达与复核状态</h3>
          <div className="space-y-2 text-xs">
            {[
              ['shortlisted', '精选入围（S/A 待联系）'],
              ['manual_review', '待人工复核（含薪资/地域待确认）'],
              ['greet_sent', '已成功打招呼'],
              ['contacted', '已沟通 / 已发消息'],
              ['contact_unknown', '结果未知（需人工去 BOSS 核实）'],
              ['resume_requested', '已发起求简历'],
              ['rejected', '粗筛淘汰'],
            ].map(([k, label]) => (
              <div key={k} className={`flex items-center justify-between px-3 py-2 rounded-lg ${k === 'contact_unknown' && (ov?.pipeline?.[k] ?? 0) > 0 ? 'bg-yellow-500/10 border border-yellow-500/20' : 'bg-surface-900/40'}`}>
                <span className={k === 'contact_unknown' ? 'text-yellow-300' : 'text-slate-300'}>{label}</span>
                <b className="text-slate-100 tabular-nums">{ov?.pipeline?.[k] ?? 0}</b>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* 最近任务 */}
      <div className={`${CARD} p-5`}>
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm font-semibold text-slate-100">最近筛选任务</h3>
          <button className="text-xs text-sky-400 hover:underline" onClick={() => onNavigate?.('hr-tasks')}>全部任务 →</button>
        </div>
        {tasks.length === 0 ? (
          <p className="text-xs text-slate-500 py-4 text-center">还没有招聘筛选任务。先去「职位与人才画像」同步 BOSS 在招职位或手动新建职位。</p>
        ) : (
          <div className="space-y-2">
            {tasks.slice(0, 6).map((t) => {
              const sm = TASK_STATUS_META[t.status] || { label: t.status, cls: 'text-slate-300' };
              return (
                <div key={t.id} className="flex items-center justify-between px-3 py-2.5 rounded-xl bg-surface-900/30 border border-slate-800/60 text-xs">
                  <div className="min-w-0">
                    <span className="font-medium text-slate-200">{t.name}</span>
                    <span className="text-slate-500 ml-2">{t.job_name || t.job_ref}</span>
                    <p className="text-slate-500 truncate mt-0.5 max-w-xl">{t.last_msg}</p>
                  </div>
                  <div className="flex items-center gap-4 shrink-0">
                    <span className="text-slate-400">精评 {t.stats?.scored ?? 0} · 触达 {t.stats?.greets_sent ?? 0}</span>
                    <span className={`font-medium ${sm.cls}`}>{sm.label}</span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
