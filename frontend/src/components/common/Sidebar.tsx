import { useState, useEffect } from 'react';
import {
  Bot, LayoutDashboard, ListTodo, Briefcase, Cpu, FileText, MessageSquare,
  Sparkles, Target, Settings, PanelLeftClose, PanelLeftOpen, User, LogOut, LogIn,
  BookOpen, Gift, CheckCircle2, Loader2, Layers, Building2, Users,
} from 'lucide-react';
import { authApi } from '../../api/authApi';
import { ThemeToggleButton } from './ThemeToggleButton';

const TUTORIAL_URL = 'https://rcnchhlydglp.feishu.cn/wiki/KzNTwo9zDiqmuykXpXEctrD5nLd?from=from_copylink';

interface Props {
  active: string;
  onSelect: (id: string) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  userAccount?: string | null;
  onLoggedOut: () => void;
  onLogin: () => void;
  onOpenSettings: () => void;
  version?: string;
  /** 云端功能开关：为 false 时隐藏「模型管理」菜单（后台可控） */
  showModelMenu?: boolean;
}

export function Sidebar({
  active, onSelect, collapsed, onToggleCollapse,
  userAccount, onLoggedOut, onLogin, onOpenSettings, version, showModelMenu = true,
}: Props) {
  const [confirmLogout, setConfirmLogout] = useState(false);
  const [checkingOut, setCheckingOut] = useState(false);
  const [checkinInfo, setCheckinInfo] = useState<{ enabled: boolean; checked_today: boolean; streak: number; base_reward: number } | null>(null);
  const [checkingIn, setCheckingIn] = useState(false);
  const [checkinMsg, setCheckinMsg] = useState<string | null>(null);

  const groups: { label?: string; items: { id: string; label: string; icon: React.ReactNode; iconColor?: string; badge?: string }[] }[] = [
    {
      items: [{ id: 'home', label: '首页概览', icon: <LayoutDashboard size={17} />, iconColor: 'text-cyan-200' }],
    },
    {
      label: '多平台投递',
      items: [
        { id: 'tasks', label: '投递计划', icon: <ListTodo size={17} />, iconColor: 'text-indigo-200' },
        { id: 'platform-center', label: '平台账号与简历', icon: <Layers size={17} />, iconColor: 'text-teal-200' },
        { id: 'job-manage', label: '岗位管理', icon: <Briefcase size={17} />, iconColor: 'text-amber-200' },
        { id: 'accounts', label: '模型管理', icon: <Cpu size={17} />, iconColor: 'text-emerald-200' },
      ],
    },
    {
      label: 'BOSS 招聘助手（企业端）',
      items: [
        { id: 'hr-dashboard', label: '企业端概览', icon: <Building2 size={17} />, iconColor: 'text-teal-200' },
        { id: 'hr-jobs', label: '职位与人才画像', icon: <Briefcase size={17} />, iconColor: 'text-sky-200' },
        { id: 'hr-tasks', label: '招聘筛选任务', icon: <ListTodo size={17} />, iconColor: 'text-purple-200' },
        { id: 'hr-candidates', label: '招聘候选人库', icon: <Users size={17} />, iconColor: 'text-amber-200', badge: 'HR' },
      ],
    },
    {
      label: '智能工具',
      items: [
        { id: 'resume', label: '简历优化 Agent', icon: <FileText size={17} />, iconColor: 'text-sky-200' },
        { id: 'interview-sim', label: 'AI 模拟面试', icon: <MessageSquare size={17} />, iconColor: 'text-pink-200', badge: 'BETA' },
        { id: 'ai-copy', label: 'AI 话术生成', icon: <Sparkles size={17} />, iconColor: 'text-purple-200' },
        { id: 'job-analysis', label: '职位分析', icon: <Target size={17} />, iconColor: 'text-orange-200' },
      ],
    },
    {
      label: '系统',
      items: [{ id: 'system-settings', label: '系统设置', icon: <Settings size={17} />, iconColor: 'text-cyan-200' }],
    },
  ];

  // 云端开关关闭时隐藏「模型管理」菜单项（空分组一并去掉）
  const visibleGroups = showModelMenu
    ? groups
    : groups
        .map((g) => ({ ...g, items: g.items.filter((it) => it.id !== 'accounts') }))
        .filter((g) => g.items.length > 0);

  // 登录后加载签到信息（并响应设置页的签到广播）
  useEffect(() => {
    if (!userAccount) {
      setCheckinInfo(null);
      return;
    }
    let alive = true;
    const load = () => {
      authApi.checkinStatus()
        .then((s) => { if (alive) setCheckinInfo({ enabled: s.enabled !== false, checked_today: s.checked_today, streak: s.streak, base_reward: s.base_reward }); })
        .catch(() => {});
    };
    load();
    const t = setInterval(load, 60000);
    const onChecked = () => load();
    window.addEventListener('autoresume:checkin-changed', onChecked);
    return () => {
      alive = false;
      clearInterval(t);
      window.removeEventListener('autoresume:checkin-changed', onChecked);
    };
  }, [userAccount]);

  useEffect(() => {
    if (!confirmLogout) return;
    const t = setTimeout(() => setConfirmLogout(false), 3500);
    return () => clearTimeout(t);
  }, [confirmLogout]);

  const handleLogout = async () => {
    if (checkingOut) return;
    if (!confirmLogout) {
      setConfirmLogout(true);
      return;
    }
    setCheckingOut(true);
    try {
      await authApi.logout();
      onLoggedOut();
    } catch {
      /* 即使远端登出失败也切回本地未登录态 */
      onLoggedOut();
    } finally {
      setCheckingOut(false);
      setConfirmLogout(false);
    }
  };

  const handleQuickCheckin = async () => {
    if (checkingIn || checkinInfo?.checked_today) return;
    setCheckingIn(true);
    setCheckinMsg(null);
    try {
      const r = await authApi.checkin();
      setCheckinMsg(r.streak_bonus_applied ? `+${r.reward / 10000}万（含加成）` : `签到 +${r.reward / 10000}万`);
      window.dispatchEvent(new CustomEvent('autoresume:checkin-changed'));
      const s = await authApi.checkinStatus().catch(() => null);
      if (s) setCheckinInfo({ enabled: s.enabled !== false, checked_today: s.checked_today, streak: s.streak, base_reward: s.base_reward });
      setTimeout(() => setCheckinMsg(null), 3000);
    } catch (e: any) {
      setCheckinMsg(e.message || '签到失败');
      setTimeout(() => setCheckinMsg(null), 3000);
    } finally {
      setCheckingIn(false);
    }
  };

  const openTutorial = async () => {
    const bridge = (window as any).autoresume;
    if (bridge?.openExternal) {
      try {
        const res = await bridge.openExternal(TUTORIAL_URL);
        if (res?.ok !== false) return;
      } catch { /* 回落 */ }
    }
    window.open(TUTORIAL_URL, '_blank', 'noopener,noreferrer');
  };

  return (
    <aside
      className={`${collapsed ? 'w-[76px]' : 'w-60'} sidebar-transition h-full flex flex-col shrink-0 relative z-30 select-none overflow-hidden
        bg-gradient-to-b from-blue-600 via-indigo-600 to-purple-600
        dark:from-[#1c2136] dark:via-[#2c3149] dark:to-[#181c31]
        border-r border-white/10 shadow-xl`}
    >
      {/* 品牌区 */}
      <div className={`pt-5 ${collapsed ? 'px-2' : 'px-4'} pb-3`}>
        <div className={`flex items-center ${collapsed ? 'justify-center' : 'justify-between'} mb-3`}>
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-11 h-11 rounded-2xl bg-white/20 backdrop-blur-md flex items-center justify-center shrink-0 shadow-lg border border-white/20">
              <Bot size={24} className="text-white" />
            </div>
            {!collapsed && (
              <div className="min-w-0">
                <h1 className="text-base font-bold text-white tracking-tight truncate">AutoResume</h1>
                <p className="text-[11px] text-white/70 truncate">智能求职工作台</p>
              </div>
            )}
          </div>
          {!collapsed && (
            <button
              onClick={onToggleCollapse}
              title="收起侧栏"
              className="w-7 h-7 rounded-lg flex items-center justify-center text-white/70 hover:text-white hover:bg-white/10 transition-colors"
            >
              <PanelLeftClose size={16} />
            </button>
          )}
        </div>

        {!collapsed && (
          <div className="space-y-2.5">
            <div className="flex items-center gap-2 px-1 text-xs text-white/85">
              <span className="relative flex h-2.5 w-2.5">
                <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-60" />
                <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-emerald-400" />
              </span>
              <span>{userAccount ? '账号已连接 · 服务正常' : '本地服务运行正常'}</span>
            </div>
            <ThemeToggleButton />
          </div>
        )}
      </div>

      {collapsed && (
        <div className="px-2 pb-2 flex justify-center">
          <button
            onClick={onToggleCollapse}
            title="展开侧栏"
            className="w-9 h-9 rounded-xl bg-white/10 hover:bg-white/20 flex items-center justify-center text-white/80 transition-colors"
          >
            <PanelLeftOpen size={17} />
          </button>
        </div>
      )}

      {/* 导航分组 */}
      <nav className={`flex-1 overflow-y-auto scrollbar-thin ${collapsed ? 'px-2' : 'px-3'} py-1`}>
        {visibleGroups.map((g, gi) => (
          <div key={gi} className={gi > 0 ? 'mt-4' : ''}>
            {g.label && !collapsed && (
              <div className="px-3 mb-1.5 text-[10px] font-semibold tracking-widest text-white/45 uppercase">
                {g.label}
              </div>
            )}
            {g.label && collapsed && gi > 0 && (
              <div className="mx-3 my-2 border-t border-white/10" />
            )}
            {g.items.map((item) => {
              const isActive = active === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => onSelect(item.id)}
                  title={collapsed ? item.label : undefined}
                  className={`nav-item w-full ${collapsed ? 'nav-item-collapsed' : ''} ${isActive ? 'active' : ''}`}
                >
                  <span className={`nav-icon shrink-0 ${isActive ? '' : (item.iconColor || '')}`}>{item.icon}</span>
                  {!collapsed && <span className="flex-1 text-left truncate">{item.label}</span>}
                  {!collapsed && item.badge && <span className="badge-new">{item.badge}</span>}
                  {!collapsed && isActive && (
                    <span className="w-2 h-2 rounded-full bg-cyan-300 animate-pulse shrink-0 ml-1" />
                  )}
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      {/* 签到快捷卡（仅展开且已登录；后台关闭签到活动时隐藏） */}
      {!collapsed && userAccount && checkinInfo?.enabled !== false && (
        <div className="mx-3 mb-2 rounded-xl bg-white/10 hover:bg-white/[0.14] border border-white/10 px-3 py-2.5 transition-colors">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <Gift size={15} className="text-amber-200 shrink-0" />
              <div className="min-w-0">
                <div className="text-xs font-medium text-white truncate">
                  {checkinMsg ? checkinMsg : checkinInfo?.checked_today ? `今日已签到 · 连签${checkinInfo.streak}天` : '每日签到领额度'}
                </div>
                {!checkinMsg && (
                  <div className="text-[10px] text-white/60 truncate">
                    {checkinInfo?.checked_today ? '明天继续领奖励池额度' : `签到 +${(checkinInfo?.base_reward ?? 20000) / 10000}万永久额度`}
                  </div>
                )}
              </div>
            </div>
            {checkinInfo?.checked_today ? (
              <button
                onClick={() => onSelect('system-settings')}
                title="查看奖励池与邀请"
                className="text-emerald-200 hover:text-white p-1"
              >
                <CheckCircle2 size={16} />
              </button>
            ) : (
              <button
                onClick={handleQuickCheckin}
                disabled={checkingIn}
                className="shrink-0 px-2.5 py-1 rounded-full bg-white text-indigo-700 text-[11px] font-semibold hover:scale-105 transition-transform disabled:opacity-60"
              >
                {checkingIn ? <Loader2 size={12} className="animate-spin" /> : '签到'}
              </button>
            )}
          </div>
        </div>
      )}

      {/* 底部用户区 + 版本号 */}
      <div className={`border-t border-white/10 ${collapsed ? 'px-2 py-3' : 'px-4 py-3'}`}>
        {collapsed ? (
          <div className="flex flex-col items-center gap-2">
            <button
              onClick={userAccount ? handleLogout : onLogin}
              title={userAccount ? `退出登录（${userAccount}）` : '登录账号'}
              className={`w-9 h-9 rounded-xl flex items-center justify-center transition-colors ${
                confirmLogout
                  ? 'bg-red-500 text-white'
                  : 'bg-white/10 text-white/85 hover:bg-white/20'
              }`}
            >
              {userAccount ? <LogOut size={15} /> : <LogIn size={15} />}
            </button>
            <button
              onClick={onOpenSettings}
              title="系统设置"
              className="w-9 h-9 rounded-xl bg-white/10 hover:bg-white/20 flex items-center justify-center text-white/85 transition-colors"
            >
              <Settings size={15} />
            </button>
          </div>
        ) : (
          <>
            <div className="flex items-center gap-2.5">
              {userAccount ? (
                <>
                  <div className="w-8 h-8 rounded-full bg-gradient-to-br from-cyan-400 to-blue-500 flex items-center justify-center text-white text-xs font-bold shrink-0 shadow-md">
                    {userAccount.charAt(0).toUpperCase()}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="text-xs font-medium text-white truncate">{userAccount}</div>
                    <div className="text-[10px] text-white/55">已登录账号</div>
                  </div>
                  <button
                    onClick={openTutorial}
                    title="使用教程"
                    className="w-7 h-7 rounded-lg flex items-center justify-center text-white/65 hover:text-white hover:bg-white/10"
                  >
                    <BookOpen size={14} />
                  </button>
                  <button
                    onClick={handleLogout}
                    disabled={checkingOut}
                    title={confirmLogout ? '再次点击确认退出' : '退出登录'}
                    className={`h-7 px-2 rounded-lg flex items-center justify-center text-[11px] transition-colors ${
                      confirmLogout
                        ? 'bg-red-500 text-white px-2.5 font-medium'
                        : 'text-white/65 hover:text-white hover:bg-white/10'
                    }`}
                  >
                    {checkingOut ? <Loader2 size={13} className="animate-spin" /> : confirmLogout ? '确认退出' : <LogOut size={14} />}
                  </button>
                </>
              ) : (
                <>
                  <div className="w-8 h-8 rounded-full bg-white/15 flex items-center justify-center text-white/80 shrink-0">
                    <User size={15} />
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="text-xs font-medium text-white">游客模式</div>
                    <div className="text-[10px] text-white/55">登录解锁全部功能</div>
                  </div>
                  <button
                    onClick={onLogin}
                    className="px-2.5 py-1 rounded-full bg-white text-indigo-700 text-[11px] font-semibold hover:scale-105 transition-transform"
                  >
                    登录
                  </button>
                </>
              )}
            </div>
            <div className="mt-2 text-center text-[10px] text-white/45">
              v{version || '0.1.0'}
            </div>
          </>
        )}
      </div>
    </aside>
  );
}
