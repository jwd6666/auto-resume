import { useEffect, useState } from 'react';
import {
  AlertTriangle, Bell, CalendarCheck, CheckCircle2, Copy, Gauge, Gift, Globe, KeyRound, Loader2, LogIn, RefreshCw, Settings, Users, XCircle,
} from 'lucide-react';
import { PageHeader } from '../common/PageHeader';
import { updateApi, type UpdateStatus } from '../../api/updateApi';
import { authApi, type CheckinStatus, type InviteInfo, type UsageStats } from '../../api/authApi';
import { settingsApi, type BrowserMode, type BrowserSettings } from '../../api/settingsApi';

interface SystemSettingsPageProps {
  userAccount?: string | null;
}

const inputCls =
  'w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded-md text-sm text-slate-200 placeholder:text-slate-600 outline-none focus:border-sky-500 transition-colors';

export function SystemSettingsPage({ userAccount }: SystemSettingsPageProps) {
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [saving, setSaving] = useState(false);
  const [checking, setChecking] = useState(false);

  // 修改密码表单
  const [oldPwd, setOldPwd] = useState('');
  const [newPwd, setNewPwd] = useState('');
  const [confirmPwd, setConfirmPwd] = useState('');
  const [changing, setChanging] = useState(false);
  const [pwdMsg, setPwdMsg] = useState<{ ok: boolean; text: string } | null>(null);

  // 额度用量
  const [usage, setUsage] = useState<UsageStats | null>(null);
  const [usageLoading, setUsageLoading] = useState(false);
  const [usageError, setUsageError] = useState<string | null>(null);

  // 签到 / 邀请
  const [checkin, setCheckin] = useState<CheckinStatus | null>(null);
  const [checkinBusy, setCheckinBusy] = useState(false);
  const [checkinMsg, setCheckinMsg] = useState<string | null>(null);
  const [invite, setInvite] = useState<InviteInfo | null>(null);
  const [inviteCopied, setInviteCopied] = useState(false);

  // 浏览器内核
  const [browser, setBrowser] = useState<BrowserSettings | null>(null);
  const [browserSaving, setBrowserSaving] = useState(false);

  const load = () => updateApi.check().then(setStatus).catch(() => {});
  useEffect(() => { load(); }, []);

  const loadBrowser = () => settingsApi.getBrowser().then(setBrowser).catch(() => {});
  useEffect(() => { loadBrowser(); }, []);

  const changeBrowserMode = async (mode: BrowserMode) => {
    if (browserSaving || browser?.mode === mode) return;
    setBrowserSaving(true);
    try { setBrowser(await settingsApi.setBrowserMode(mode)); } catch { /* 下次刷新兜底 */ }
    finally { setBrowserSaving(false); }
  };

  const rescanBrowser = async () => {
    if (browserSaving) return;
    setBrowserSaving(true);
    try { setBrowser(await settingsApi.rescanBrowser()); } catch { /* ignore */ }
    finally { setBrowserSaving(false); }
  };

  const togglePrompt = async (enabled: boolean) => {
    setSaving(true);
    try {
      await updateApi.setPromptEnabled(enabled);
      await load();
    } catch { /* 轮询会兜底 */ }
    finally { setSaving(false); }
  };

  const checkNow = async () => {
    setChecking(true);
    try { setStatus(await updateApi.checkNow()); } catch { /* ignore */ }
    finally { setChecking(false); }
  };

  const changePassword = async () => {
    if (changing) return;
    if (!oldPwd) { setPwdMsg({ ok: false, text: '请输入原密码' }); return; }
    if (newPwd.length < 6) { setPwdMsg({ ok: false, text: '新密码至少 6 位' }); return; }
    if (newPwd !== confirmPwd) { setPwdMsg({ ok: false, text: '两次输入的新密码不一致' }); return; }
    setChanging(true);
    setPwdMsg(null);
    try {
      await authApi.changePassword(oldPwd, newPwd);
      setPwdMsg({ ok: true, text: '密码已更新' });
      setOldPwd(''); setNewPwd(''); setConfirmPwd('');
    } catch (e: any) {
      setPwdMsg({ ok: false, text: e.message || '修改失败，请稍后重试' });
    } finally { setChanging(false); }
  };

  const loadUsage = async () => {
    setUsageLoading(true);
    setUsageError(null);
    try {
      setUsage(await authApi.usage());
    } catch (e: any) {
      setUsageError(e.message || '额度查询失败');
    } finally { setUsageLoading(false); }
  };

  // 登录后自动拉取额度用量
  useEffect(() => { if (userAccount) loadUsage(); }, [userAccount]);

  const loadGrowth = async () => {
    try { setCheckin(await authApi.checkinStatus()); } catch { /* 云端不可达时不阻塞页面 */ }
    try { setInvite(await authApi.invite()); } catch { /* ignore */ }
  };
  useEffect(() => { if (userAccount) loadGrowth(); }, [userAccount]);

  const doCheckin = async () => {
    if (checkinBusy || checkin?.checked_today) return;
    setCheckinBusy(true);
    setCheckinMsg(null);
    try {
      const r = await authApi.checkin();
      setCheckinMsg(
        `签到成功 +${r.reward.toLocaleString('zh-CN')} Tokens${r.streak_bonus_applied ? '（含连签加成）' : ''}，已连签 ${r.streak} 天`
      );
      await Promise.all([loadGrowth(), loadUsage()]);
      window.dispatchEvent(new Event('autoresume:checkin-changed'));
    } catch (e: any) {
      setCheckinMsg(e.message || '签到失败');
      await loadGrowth();
    } finally {
      setCheckinBusy(false);
    }
  };

  const copyInvite = async () => {
    if (!invite?.invite_code) return;
    const text = `我在用 AutoResume（AI 求职自动化助手），注册时填我的邀请码 ${invite.invite_code}，你我都能得 Token 奖励额度！`;
    let ok = false;
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch {
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        ok = document.execCommand('copy');
        document.body.removeChild(ta);
      } catch { /* ignore */ }
    }
    if (ok) {
      setInviteCopied(true);
      setTimeout(() => setInviteCopied(false), 2000);
    }
  };

  const fmt = (n: number) => (n ?? 0).toLocaleString('zh-CN');
  const usagePct = usage ? Math.min(100, Math.round((usage.today_tokens / Math.max(1, usage.daily_quota)) * 100)) : 0;

  // 合并今日/本月明细：按来源一行展示两项数据，按本月用量降序
  const sourceDetail: { source: string; label: string; today: number; month: number }[] = [];
  {
    const bySource = new Map<string, { source: string; label: string; today: number; month: number }>();
    for (const it of usage?.month_by_source ?? []) {
      bySource.set(it.source, { source: it.source, label: it.label, today: 0, month: it.tokens });
    }
    for (const it of usage?.today_by_source ?? []) {
      const cur = bySource.get(it.source) ?? { source: it.source, label: it.label, today: 0, month: 0 };
      cur.today = it.tokens;
      bySource.set(it.source, cur);
    }
    sourceDetail.push(...[...bySource.values()].sort((a, b) => b.month - a.month));
  }

  return (
    <div className="p-5 h-full overflow-y-auto scrollbar-thin animate-fade-in">
      <PageHeader
        icon={<Settings size={24} />}
        accent="amber"
        title="系统设置"
        subtitle="配置账号安全、浏览器内核、软件更新与奖励额度"
        actions={userAccount ? (
          <button
            onClick={doCheckin}
            disabled={checkinBusy || !checkin || checkin.checked_today}
            className={`pill-btn ${checkin?.checked_today ? 'pill-soft' : 'pill-amber'}`}
          >
            {checkinBusy ? <Loader2 size={14} className="animate-spin" /> : <CalendarCheck size={14} />}
            {checkin?.checked_today ? '今日已签到' : `签到领 +${fmt(checkin?.base_reward ?? 20000)}`}
          </button>
        ) : undefined}
      />

      {/* 账号安全 */}
      <div className="card p-5 mb-4">
        <div className="flex items-center gap-2.5 mb-4">
          <div className="w-8 h-8 rounded-lg bg-blue-500 text-white flex items-center justify-center shadow-sm">
            <KeyRound size={16} />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-slate-100">账号安全</h2>
            <p className="text-[11px] text-slate-500">登录账号信息与安全设置</p>
          </div>
        </div>

        {userAccount ? (
          <>
            <div className="flex items-center justify-between py-3 border-t border-slate-800/60">
              <div>
                <div className="text-sm text-slate-300">当前账号</div>
                <div className="text-xs text-slate-500 mt-0.5">{userAccount}</div>
              </div>
            </div>
            <div className="py-3 border-t border-slate-800/60 space-y-2.5">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                <input
                  type="password"
                  value={oldPwd}
                  onChange={(e) => setOldPwd(e.target.value)}
                  placeholder="原密码"
                  autoComplete="current-password"
                  className={inputCls}
                />
                <input
                  type="password"
                  value={newPwd}
                  onChange={(e) => setNewPwd(e.target.value)}
                  placeholder="新密码（至少 6 位）"
                  autoComplete="new-password"
                  className={inputCls}
                />
                <input
                  type="password"
                  value={confirmPwd}
                  onChange={(e) => setConfirmPwd(e.target.value)}
                  placeholder="确认新密码"
                  autoComplete="new-password"
                  className={inputCls}
                />
              </div>
              <div className="flex items-center gap-3">
                <button
                  onClick={changePassword}
                  disabled={changing}
                  className="btn-primary text-xs disabled:opacity-50"
                >
                  {changing ? <Loader2 size={13} className="animate-spin" /> : <KeyRound size={13} />}
                  修改密码
                </button>
                {pwdMsg && (
                  <span className={`text-xs flex items-center gap-1 ${pwdMsg.ok ? 'text-emerald-400' : 'text-red-400'}`}>
                    {pwdMsg.ok ? <CheckCircle2 size={13} /> : <XCircle size={13} />}
                    {pwdMsg.text}
                  </span>
                )}
              </div>
            </div>
          </>
        ) : (
          <div className="flex items-center justify-between py-3 border-t border-slate-800/60">
            <div className="text-xs text-slate-500">登录后可修改账号密码</div>
            <button
              onClick={() => window.dispatchEvent(new Event('request-login'))}
              className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs text-sky-300 hover:text-sky-200 hover:bg-sky-500/10 transition-colors"
            >
              <LogIn size={13} /> 前往登录
            </button>
          </div>
        )}
      </div>

      {/* 浏览器内核 */}
      <div className="card p-5 mb-4">
        <div className="flex items-center gap-2.5 mb-4">
          <div className="w-8 h-8 rounded-lg bg-teal-500 text-white flex items-center justify-center shadow-sm">
            <Globe size={16} />
          </div>
          <div className="flex items-center gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">浏览器内核</h2>
              <p className="text-[11px] text-slate-500">独立浏览器环境，多账号互不干扰</p>
            </div>
          </div>
          {browser?.resolved && (
            <span className="ml-auto text-[11px] px-2.5 py-1 rounded-full bg-slate-800 text-slate-400">
              {browser.resolved.source_label}
            </span>
          )}
        </div>

        {/* 当前生效的内核 */}
        <div className="flex items-start justify-between gap-3 py-3 border-t border-slate-800/60">
          <div className="min-w-0">
            <div className="text-sm text-slate-300">
              当前生效
              {browser?.resolved && (
                <span className="ml-2 text-xs text-slate-500">
                  {browser.resolved.product || 'Chrome'} v{browser.resolved.version || '?'}
                </span>
              )}
            </div>
            <div className="text-xs text-slate-500 mt-0.5 break-all" title={browser?.resolved?.path}>
              {browser?.resolved?.path || '未检测到可用内核'}
            </div>
          </div>
          <button
            onClick={rescanBrowser}
            disabled={browserSaving}
            className="btn-primary text-xs shrink-0 disabled:opacity-50"
          >
            {browserSaving ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
            重新检测
          </button>
        </div>

        {/* 来源选择：本机 / 内置 */}
        <div className="py-3 border-t border-slate-800/60">
          <div className="text-sm text-slate-300 mb-2">内核来源</div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            {([
              {
                mode: 'auto' as BrowserMode,
                title: '自动（推荐）',
                desc: browser?.system
                  ? `优先本机 Chrome${browser.system.version ? ` v${browser.system.version}` : ''}`
                  : '本机未装 Chrome，自动用内置',
              },
              {
                mode: 'system' as BrowserMode,
                title: '仅本机 Chrome',
                desc: browser?.system ? `v${browser.system.version || '?'}` : '未检测到本机 Chrome',
              },
              {
                mode: 'bundled' as BrowserMode,
                title: '仅内置 Chrome',
                desc: browser?.bundled
                  ? `v${browser.bundled.version || '?'} · 用户无需安装`
                  : '内置内核缺失',
              },
            ]).map((opt) => {
              const active = (browser?.mode ?? 'auto') === opt.mode;
              const unavailable =
                (opt.mode === 'system' && !browser?.system) ||
                (opt.mode === 'bundled' && !browser?.bundled);
              return (
                <button
                  key={opt.mode}
                  onClick={() => changeBrowserMode(opt.mode)}
                  disabled={browserSaving || !browser}
                  className={`text-left p-3 rounded-lg border transition-colors disabled:opacity-50 ${
                    active
                      ? 'border-brand-500/60 bg-brand-500/10'
                      : 'border-slate-700 bg-slate-900/40 hover:border-slate-600'
                  }`}
                >
                  <div className="flex items-center gap-1.5 text-xs font-medium text-slate-200">
                    {active && <CheckCircle2 size={12} className="text-brand-400" />}
                    {opt.title}
                  </div>
                  <div className={`text-[11px] mt-1 ${unavailable ? 'text-amber-400' : 'text-slate-500'}`}>
                    {opt.desc}
                  </div>
                </button>
              );
            })}
          </div>

          {/* 版本落后 / 缺失告警 */}
          {browser?.warning && (
            <div className="flex items-start gap-1.5 text-xs text-amber-400 mt-2.5">
              <AlertTriangle size={13} className="mt-0.5 shrink-0" />
              <span>{browser.warning}</span>
            </div>
          )}

          <div className="text-[11px] text-slate-500 mt-2.5 leading-relaxed">
            每个任务使用独立 profile（%APPDATA%\AutoResume\profiles），不会读取或修改你本机 Chrome 的账号数据。
            切换后对下一次启动的任务生效；内核大版本变化时旧 profile 会自动备份并要求重新登录。
          </div>
        </div>
      </div>

      {/* 更新设置 */}
      <div className="card p-5 mb-4">
        <div className="flex items-center gap-2.5 mb-4">
          <div className="w-8 h-8 rounded-lg bg-indigo-500 text-white flex items-center justify-center shadow-sm">
            <RefreshCw size={16} />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-slate-100">软件更新</h2>
            <p className="text-[11px] text-slate-500">版本检查与更新提醒</p>
          </div>
        </div>

        {/* 当前版本 + 检查按钮 */}
        <div className="flex items-center justify-between py-3 border-t border-slate-800/60">
          <div>
            <div className="text-sm text-slate-300">当前版本</div>
            <div className="text-xs text-slate-500 mt-0.5">
              v{status?.current_version ?? '—'}
              {status?.last_checked_at && ` · 上次检查 ${new Date(status.last_checked_at + 'Z').toLocaleString('zh-CN')}`}
            </div>
          </div>
          <button
            onClick={checkNow}
            disabled={checking}
            className="btn-primary text-xs disabled:opacity-50"
          >
            {checking ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
            检查更新
          </button>
        </div>

        {/* 更新提示开关 */}
        <div className="flex items-center gap-4 py-3 border-t border-slate-800/60">
          <button
            role="switch"
            aria-checked={status?.prompt_enabled ?? true}
            disabled={saving || !status}
            onClick={() => togglePrompt(!(status?.prompt_enabled ?? true))}
            className={`relative w-11 h-6 rounded-full transition-colors shrink-0 disabled:opacity-50 ${
              status?.prompt_enabled ? 'bg-brand-500' : 'bg-slate-600'
            }`}
          >
            <span
              className={`absolute top-[2px] left-[2px] w-5 h-5 rounded-full bg-white shadow transition-all duration-200 ${
                status?.prompt_enabled ? 'translate-x-5' : 'translate-x-0'
              }`}
            />
          </button>
          <div>
            <div className="text-sm text-slate-300 flex items-center gap-1.5">
              <Bell size={13} className="text-slate-500" />
              更新提示
            </div>
            <div className="text-xs text-slate-500 mt-0.5">
              关闭后新版本不再弹横幅提醒，仍可手动检查更新（强制更新除外）
            </div>
          </div>
        </div>

        {/* 最近一次检查结果 */}
        {status && (
          <div className="py-3 border-t border-slate-800/60">
            {status.update_available ? (
              <div className="flex items-center gap-2 text-xs">
                <XCircle size={14} className="text-amber-400" />
                <span className="text-slate-400">
                  有可用新版本 <span className="text-slate-200 font-medium">v{status.latest?.version}</span>
                  {status.force && <span className="text-red-400">（强制更新）</span>}
                  {status.skipped_version === status.latest?.version && (
                    <span className="text-slate-500"> · 已跳过此版本的提醒</span>
                  )}
                </span>
              </div>
            ) : (
              <div className="flex items-center gap-2 text-xs text-slate-500">
                <CheckCircle2 size={14} className="text-emerald-400" />
                已是最新版本
              </div>
            )}
          </div>
        )}
      </div>

      {/* 额度用量 */}
      <div className="card p-5">
        <div className="flex items-center gap-2.5 mb-4">
          <div className="w-8 h-8 rounded-lg bg-purple-500 text-white flex items-center justify-center shadow-sm">
            <Gauge size={16} />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-slate-100">额度用量</h2>
            <p className="text-[11px] text-slate-500">每日基础额度与永久奖励池使用情况</p>
          </div>
        </div>

        {userAccount ? (
          <>
            <div className="py-3 border-t border-slate-800/60">
              <div className="text-sm text-slate-300">今日已消耗</div>
              <div className="text-xs text-slate-500 mt-0.5">
                {fmt(usage?.today_tokens ?? 0)} Tokens · {fmt(usage?.today_requests ?? 0)} 次请求
              </div>
            </div>
            <div className="py-3 border-t border-slate-800/60">
              <div className="text-sm text-slate-300">本月已消耗</div>
              <div className="text-xs text-slate-500 mt-0.5">
                {fmt(usage?.month_tokens ?? 0)} Tokens · {fmt(usage?.month_requests ?? 0)} 次请求
              </div>
            </div>
            <div className="py-3 border-t border-slate-800/60">
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-sm text-slate-300">剩余额度（今日）</div>
                  <div className="text-xs text-slate-500 mt-0.5">
                    {fmt(usage?.remaining_today ?? 0)} / {fmt(usage?.daily_quota ?? 0)} Tokens
                  </div>
                </div>
                <button
                  onClick={loadUsage}
                  disabled={usageLoading}
                  className="btn-primary text-xs disabled:opacity-50"
                >
                  {usageLoading ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
                  刷新统计
                </button>
              </div>
              {/* 今日额度使用进度条 */}
              <div className="mt-3 h-2 rounded-full bg-slate-800 overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all duration-500 ${
                    usagePct >= 90 ? 'bg-red-500' : usagePct >= 70 ? 'bg-amber-500' : 'bg-gradient-to-r from-brand-500 to-cyan-400'
                  }`}
                  style={{ width: `${usagePct}%` }}
                />
              </div>
              <div className="text-[10px] text-slate-600 mt-1">今日额度已用 {usagePct}%（每日重置，北京时间 0 点）</div>
            </div>

            {/* 奖励池：永久余额，日额度用完后自动使用 */}
            <div className="py-3 border-t border-slate-800/60">
              <div className="flex items-center justify-between p-3 rounded-xl bg-amber-500/10 border border-amber-500/20">
                <div>
                  <div className="text-sm font-medium text-slate-200 flex items-center gap-1.5">
                    <Gift size={14} className="text-amber-500" />
                    奖励额度池（永久有效）
                  </div>
                  <div className="text-xs text-slate-500 mt-0.5">
                    今日已用 {fmt(usage?.today_bonus_tokens ?? 0)} Tokens
                  </div>
                </div>
                <div className="text-lg font-bold text-amber-500 tabular-nums">
                  {fmt(usage?.bonus_balance ?? 0)}
                </div>
              </div>
              <div className="text-[10px] text-slate-600 mt-1.5">每日基础额度用完后自动使用奖励池；签到、邀请好友可获得奖励额度</div>
            </div>

            {/* 用量明细：区分打招呼 / 对话等功能来源 */}
            <div className="py-3 border-t border-slate-800/60">
              <div className="text-sm text-slate-300 mb-2">用量明细（按功能）</div>
              {sourceDetail.length === 0 ? (
                <div className="text-xs text-slate-600">暂无用量记录</div>
              ) : (
                <div className="space-y-1.5">
                  {sourceDetail.map((s) => (
                    <div key={s.source} className="flex items-center justify-between text-xs">
                      <span className="text-slate-400">{s.label}</span>
                      <span className="text-slate-500 tabular-nums">
                        今日 {fmt(s.today)} · 本月 {fmt(s.month)} Tokens
                      </span>
                    </div>
                  ))}
                </div>
              )}
              {usageError && (
                <div className="flex items-center gap-1 text-xs text-red-400 mt-2">
                  <XCircle size={13} /> {usageError}
                </div>
              )}
            </div>
          </>
        ) : (
          <div className="flex items-center justify-between py-3 border-t border-slate-800/60">
            <div className="text-xs text-slate-500">登录后可查看额度用量</div>
            <button
              onClick={() => window.dispatchEvent(new Event('request-login'))}
              className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs text-sky-300 hover:text-sky-200 hover:bg-sky-500/10 transition-colors"
            >
              <LogIn size={13} /> 前往登录
            </button>
          </div>
        )}
      </div>

      {/* 签到与邀请 */}
      {userAccount && (
        <div className="card p-5 mt-4">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-lg bg-orange-500 text-white flex items-center justify-center shadow-sm">
                <CalendarCheck size={16} />
              </div>
              <div>
                <h2 className="text-sm font-semibold text-slate-100">签到与邀请</h2>
                <p className="text-[11px] text-slate-500">每日签到与邀请好友，赢取永久奖励额度</p>
              </div>
            </div>
            <span className="badge-new">福利中心</span>
          </div>

          {/* 每日签到 */}
          <div className="flex items-center justify-between py-3 border-t border-slate-800/60">
            <div>
              <div className="text-sm text-slate-300 flex items-center gap-2">
                每日签到
                {checkin?.enabled === false && <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-slate-500/15 text-slate-400">暂未开放</span>}
              </div>
              <div className="text-xs text-slate-500 mt-0.5">
                {checkin?.enabled === false
                  ? '签到活动暂未开放，连签记录已保留，开放后可继续累计'
                  : checkin ? (
                    <>
                      每天 +{fmt(checkin.base_reward)} Tokens
                      {checkin.streak_bonus > 0 && ` · 连签满 ${checkin.streak_cycle} 天当天额外 +${fmt(checkin.streak_bonus)}`}
                      {checkin.streak > 0 && ` · 已连签 ${checkin.streak} 天`}
                    </>
                  ) : '每日签到领奖励额度'}
              </div>
              {checkinMsg && <div className="text-xs text-emerald-400 mt-1">{checkinMsg}</div>}
            </div>
            <button
              onClick={doCheckin}
              disabled={checkinBusy || !checkin || checkin.checked_today || checkin.enabled === false}
              className={`shrink-0 inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs transition-colors disabled:opacity-60 ${
                checkin?.enabled === false
                  ? 'border border-slate-700 text-slate-500 cursor-not-allowed'
                  : checkin?.checked_today
                    ? 'border border-slate-700 text-slate-400 cursor-default'
                    : 'btn-primary'
              }`}
            >
              {checkinBusy ? <Loader2 size={13} className="animate-spin" /> : checkin?.checked_today ? <CheckCircle2 size={13} /> : <CalendarCheck size={13} />}
              {checkin?.enabled === false ? '暂未开放' : checkin?.checked_today ? '今日已签到' : '立即签到'}
            </button>
          </div>

          {/* 邀请有礼 */}
          <div className="py-3 border-t border-slate-800/60">
            <div className="flex items-center justify-between">
              <div>
                <div className="text-sm text-slate-300 flex items-center gap-1.5">
                  <Users size={13} className="text-slate-400" />
                  邀请好友注册
                  {invite?.enabled === false && <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-slate-500/15 text-slate-400">暂未开放</span>}
                </div>
                <div className="text-xs text-slate-500 mt-0.5">
                  {invite?.enabled === false
                    ? '邀请活动暂未开放，好友仍可填写你的邀请码，但暂不计发奖励'
                    : invite
                      ? `好友注册时填你的邀请码：你得 ${fmt(invite.reward_inviter)}，好友得 ${fmt(invite.reward_invitee)} Tokens`
                      : '邀请好友注册，双方都得奖励额度'}
                </div>
              </div>
              {invite?.invite_code && (
                <button
                  onClick={copyInvite}
                  className={`shrink-0 text-xs ${invite.enabled === false ? 'border border-slate-700 text-slate-400 cursor-default' : 'btn-primary'}`}
                  title="复制邀请码和邀请文案"
                >
                  {inviteCopied ? <CheckCircle2 size={13} /> : <Copy size={13} />}
                  {inviteCopied ? '已复制' : '复制邀请'}
                </button>
              )}
            </div>
            {invite?.invite_code && (
              <div className="mt-2.5 flex items-center gap-3 flex-wrap">
                <span className="px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-700 font-mono text-sm text-amber-600 dark:text-amber-300 font-semibold tracking-widest select-all">
                  {invite.invite_code}
                </span>
                <span className="text-xs text-slate-500">
                  已邀请 {invite.invited_count} 人 · 累计获得 {fmt(invite.total_reward)} Tokens
                  {invite.daily_cap > 0 && ` · 今日已计奖 ${invite.today_rewarded_count}/${invite.daily_cap}`}
                </span>
              </div>
            )}
            <div className="text-[10px] text-slate-600 mt-2">同一台电脑只计一次邀请奖励；奖励进入永久奖励池</div>
          </div>
        </div>
      )}
    </div>
  );
}
