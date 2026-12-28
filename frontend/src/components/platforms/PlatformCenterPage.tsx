import { useCallback, useEffect, useState } from 'react';
import {
  Layers, LogIn, LogOut, RefreshCw, CheckCircle2, FileText, Plus, ShieldCheck, AlertCircle, Play,
} from 'lucide-react';
import { platformApi, type PlatformAccountStatus, type PlatformKey } from '../../api/client';
import { PLATFORM_META, PLATFORM_ORDER } from '../../constants/platforms';
import { PageHeader } from '../common/PageHeader';
import clsx from 'clsx';

interface Props {
  onCreatePlan?: () => void;
}

export default function PlatformCenterPage({ onCreatePlan }: Props) {
  const [statuses, setStatuses] = useState<Partial<Record<PlatformKey, PlatformAccountStatus>>>({});
  const [loginBusy, setLoginBusy] = useState<Partial<Record<PlatformKey, boolean>>>({});
  const [resumeBusy, setResumeBusy] = useState<Partial<Record<PlatformKey, boolean>>>({});
  const [confirmLogout, setConfirmLogout] = useState<Partial<Record<PlatformKey, boolean>>>({});
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  const loadAll = useCallback(async () => {
    await Promise.all(PLATFORM_ORDER.map(async (p) => {
      try {
        const s = await platformApi.status(p);
        setStatuses((prev) => ({ ...prev, [p]: s }));
      } catch { /* sidecar 未就绪时静默 */ }
    }));
  }, []);

  useEffect(() => {
    loadAll();
    const t = window.setInterval(loadAll, 5000);
    return () => window.clearInterval(t);
  }, [loadAll]);

  useEffect(() => {
    if (!banner) return;
    const t = window.setTimeout(() => setBanner(null), 6000);
    return () => window.clearTimeout(t);
  }, [banner]);

  // 退出确认 3 秒自动复位
  useEffect(() => {
    const activeKeys = Object.keys(confirmLogout).filter((k) => confirmLogout[k as PlatformKey]);
    if (activeKeys.length === 0) return;
    const t = window.setTimeout(() => setConfirmLogout({}), 3500);
    return () => window.clearTimeout(t);
  }, [confirmLogout]);

  const handleLogin = async (p: PlatformKey) => {
    setLoginBusy((prev) => ({ ...prev, [p]: true }));
    setBanner(null);
    try {
      await platformApi.login(p);
      setBanner({ type: 'ok', text: `已打开 ${PLATFORM_META[p].label} 登录窗口，请扫码登录（登录成功自动保存登录态并关闭窗口）` });
      setTimeout(loadAll, 1200);
    } catch (e: any) {
      setBanner({ type: 'err', text: `${PLATFORM_META[p].label} 启动登录失败：${e?.message || e}` });
    } finally {
      setLoginBusy((prev) => ({ ...prev, [p]: false }));
    }
  };

  const handleLogout = async (p: PlatformKey) => {
    if (!confirmLogout[p]) {
      setConfirmLogout((prev) => ({ ...prev, [p]: true }));
      return;
    }
    setConfirmLogout((prev) => ({ ...prev, [p]: false }));
    try {
      await platformApi.logout(p);
      setBanner({ type: 'ok', text: `${PLATFORM_META[p].label} 已退出登录，本地登录缓存已清除` });
      await loadAll();
    } catch (e: any) {
      let msg = e?.message || '';
      try { const parsed = JSON.parse(msg.replace(/^\d+\s/, '')); msg = parsed.detail || msg; } catch { /* ignore */ }
      setBanner({ type: 'err', text: `退出 ${PLATFORM_META[p].label} 失败：${msg}` });
    }
  };

  const handleRefreshResumes = async (p: PlatformKey) => {
    setResumeBusy((prev) => ({ ...prev, [p]: true }));
    try {
      const r = await platformApi.refreshResumes(p);
      setStatuses((prev) => {
        const cur = prev[p];
        if (!cur) return prev;
        return { ...prev, [p]: { ...cur, resumes: r.items || [], fetched_at: r.fetched_at, hint: r.hint || '' } };
      });
      setBanner({
        type: r.hint ? 'err' : 'ok',
        text: `${PLATFORM_META[p].label} 简历同步完成${r.items?.length ? `，共 ${r.items.length} 份` : ''}${r.hint ? `（${r.hint}）` : ''}`,
      });
    } catch (e: any) {
      setBanner({ type: 'err', text: `同步 ${PLATFORM_META[p].label} 简历失败：${e?.message || e}` });
    } finally {
      setResumeBusy((prev) => ({ ...prev, [p]: false }));
    }
  };

  return (
    <div className="space-y-5">
      <PageHeader
        icon={<Layers size={20} />}
        title="平台账号与简历"
        subtitle="登录态按平台共享：在一个计划里扫码登录后，其它投递计划直接复用，无需重复扫码"
        note="支持 BOSS直聘、智联招聘、前程无忧 51job、猎聘四个平台；退出登录前需先暂停该平台正在运行的投递任务。"
        accent="indigo"
        actions={
          <div className="flex items-center gap-2">
            <button onClick={loadAll} className="pill-btn pill-soft">
              <RefreshCw size={14} /> 刷新状态
            </button>
            {onCreatePlan && (
              <button onClick={onCreatePlan} className="pill-btn pill-blue">
                <Plus size={14} /> 新建投递计划
              </button>
            )}
          </div>
        }
      />

      {banner && (
        <div className={clsx(
          'rounded-xl px-4 py-3 text-sm border flex items-start gap-2',
          banner.type === 'ok'
            ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-700 dark:text-emerald-300'
            : 'bg-amber-500/10 border-amber-500/30 text-amber-700 dark:text-amber-300',
        )}>
          {banner.type === 'ok' ? <CheckCircle2 size={16} className="mt-0.5 shrink-0" /> : <AlertCircle size={16} className="mt-0.5 shrink-0" />}
          <span>{banner.text}</span>
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        {PLATFORM_ORDER.map((p) => {
          const meta = PLATFORM_META[p];
          const st = statuses[p];
          const logged = !!st?.has_login;
          const loggingNow = !!st?.login_running;
          const lstate = st?.login_state?.status || '';
          const loginQueued = loggingNow && lstate === 'queued';
          const windowOpened = loggingNow && (lstate === 'awaiting_login');
          const runningPlans = st?.running_plans || [];

          return (
            <div key={p} className="card p-5 flex flex-col gap-4">
              {/* 顶部 */}
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className={clsx('w-12 h-12 rounded-2xl bg-gradient-to-br text-white flex items-center justify-center font-bold text-sm shadow-md', meta.gradient)}>
                    {meta.shortLabel}
                  </div>
                  <div>
                    <div className="flex items-center gap-2 flex-wrap">
                      <h3 className="text-base font-semibold text-slate-100">{meta.label}</h3>
                      <span className={clsx('px-2 py-0.5 rounded-full text-[10px] font-medium', meta.badgeClass)}>
                        {meta.action}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center gap-1.5 text-xs">
                      <span className={clsx(
                        'w-2 h-2 rounded-full',
                        logged ? 'bg-emerald-500' : loggingNow ? 'bg-sky-500 animate-pulse' : 'bg-amber-400',
                      )} />
                      <span className={logged ? 'text-emerald-600 dark:text-emerald-300 font-medium' : 'text-slate-500'}>
                        {logged
                          ? '已登录 · 登录态共享中'
                          : loginQueued
                            ? '登录排队中（等浏览器空闲）'
                            : windowOpened
                              ? '等待扫码登录中…'
                              : loggingNow ? '正在打开登录窗口…' : '未登录'}
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              {/* 登录态提示与操作 */}
              {loginQueued && (
                <div className="rounded-xl bg-amber-500/10 border border-amber-500/30 px-3.5 py-2.5 text-xs text-amber-700 dark:text-amber-300 space-y-0.5">
                  <div className="font-medium">正在排队等待该平台浏览器空闲</div>
                  <div>该平台浏览器正被投递计划或其它窗口占用，释放后会自动弹出登录窗口，无需重复点击。</div>
                </div>
              )}
              {loggingNow && !loginQueued && (
                <div className="rounded-xl bg-sky-500/10 border border-sky-500/30 px-3.5 py-2.5 text-xs text-sky-700 dark:text-sky-300 space-y-0.5">
                  <div className="font-medium flex items-center gap-1.5">
                    <span className="w-1.5 h-1.5 rounded-full bg-sky-500 animate-ping" />
                    {windowOpened ? '登录浏览器窗口已打开' : '正在打开登录浏览器…'}
                  </div>
                  <div>
                    {windowOpened
                      ? '请在弹出的浏览器窗口中扫码，成功后窗口自动关闭'
                      : (st?.login_state?.last_msg || '正在启动浏览器，请稍候')}
                  </div>
                </div>
              )}

              {runningPlans.length > 0 && (
                <div className="text-[11px] text-slate-400 flex items-center gap-1.5 flex-wrap">
                  <Play size={11} className="text-emerald-500" />
                  正在使用本平台的计划：
                  {runningPlans.map((rp) => (
                    <span key={rp.task_id} className="px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-600 dark:text-emerald-300">
                      {rp.name}
                    </span>
                  ))}
                </div>
              )}

              <div className="flex items-center gap-2 flex-wrap">
                <button
                  onClick={() => handleLogin(p)}
                  disabled={!!loginBusy[p] || loggingNow}
                  className={clsx('pill-btn disabled:opacity-50', logged ? 'pill-soft' : 'pill-blue')}
                >
                  <LogIn size={14} /> {logged ? '重新扫码登录' : loginQueued ? '排队等待浏览器中…' : loggingNow ? '正在打开窗口…' : '扫码登录'}
                </button>
                {logged && (
                  <button
                    onClick={() => handleLogout(p)}
                    className={clsx(
                      'pill-btn',
                      confirmLogout[p] ? '!bg-rose-600 !text-white hover:!bg-rose-500' : 'pill-soft',
                    )}
                    title="清除本地保存的 Cookie 登录态"
                  >
                    <LogOut size={14} /> {confirmLogout[p] ? '确认退出？（再点一次）' : '退出登录'}
                  </button>
                )}
              </div>

              {/* 简历区 */}
              <div className="rounded-2xl bg-slate-800/30 border border-slate-800 p-4 space-y-3 flex-1">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <span className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                    <FileText size={14} className="text-indigo-400" />
                    {meta.supportsResumeSelect ? `账号内简历（投递时可下拉指定）` : '简历投递方式'}
                  </span>
                  {meta.supportsResumeSelect && (
                    <button
                      onClick={() => handleRefreshResumes(p)}
                      disabled={!!resumeBusy[p]}
                      className="text-xs px-2.5 py-1.5 rounded-lg bg-indigo-500/15 text-indigo-600 dark:text-indigo-300 hover:bg-indigo-500/25 flex items-center gap-1.5 disabled:opacity-50"
                    >
                      <RefreshCw size={12} className={clsx(resumeBusy[p] && 'animate-spin')} />
                      {resumeBusy[p] ? '同步中…' : '同步简历列表'}
                    </button>
                  )}
                </div>

                {meta.supportsResumeSelect ? (
                  <>
                    {(st?.resumes && st.resumes.length > 0) ? (
                      <div className="flex flex-wrap gap-2">
                        {st.resumes.map((it) => (
                          <div
                            key={`${it.type}-${it.name}`}
                            className="px-2.5 py-1.5 rounded-lg bg-slate-800/60 border border-slate-700 flex items-center gap-2 max-w-full"
                            title={it.name}
                          >
                            <span className={clsx(
                              'text-[10px] px-1.5 py-0.5 rounded font-medium shrink-0',
                              it.type === 'file'
                                ? 'bg-violet-500/15 text-violet-600 dark:text-violet-300'
                                : 'bg-sky-500/15 text-sky-600 dark:text-sky-300',
                            )}>
                              {it.type === 'file' ? '附件' : '在线'}
                            </span>
                            <span className="text-xs text-slate-200 truncate max-w-[220px]">{it.name}</span>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <div className="text-xs text-slate-500 py-3 text-center rounded-xl border border-dashed border-slate-700/70">
                        暂无缓存的简历列表{logged ? '，点击右上角「同步简历列表」抓取' : '，请先扫码登录后再同步'}
                      </div>
                    )}
                    <div className="text-[11px] text-slate-500 flex items-start gap-1">
                      <ShieldCheck size={12} className="mt-0.5 shrink-0 text-emerald-500" />
                      <span>
                        {st?.fetched_at ? `最近同步：${st.fetched_at}。` : ''}
                        {st?.hint || '匹配不到指定简历时自动跳过该岗位，不会拿默认简历乱投。'}
                      </span>
                    </div>
                  </>
                ) : (
                  <ul className="text-xs text-slate-400 space-y-1.5 leading-relaxed">
                    <li>· BOSS直聘固定使用账号当前的<strong className="text-slate-200">默认在线简历</strong>发起打招呼。</li>
                    <li>· 如需发图片版简历：在「新建/编辑投递计划 → BOSS 专属」里上传<strong className="text-slate-200">图片简历</strong>，打招呼成功后自动发送。</li>
                    <li>· 支持开启 AI 匹配筛选、AI 生成个性化招呼语，均可在每个计划内独立配置。</li>
                  </ul>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
