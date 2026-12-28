import { useEffect, useState } from 'react';
import { ArrowLeft, BookOpen, Bot, Info, KeyRound, Loader2, Lock, LogIn, Mail, User, ShieldAlert } from 'lucide-react';
import { authApi } from '../../api/authApi';
import { ThemeToggleButton } from '../common/ThemeToggleButton';
import { RegisterPage } from './RegisterPage';
import { LEGAL_VERSION, LegalDocModal, type LegalDocKey } from './LegalDocs';

/** 使用教程（飞书 wiki） */
const TUTORIAL_URL = 'https://rcnchhlydglp.feishu.cn/wiki/KzNTwo9zDiqmuykXpXEctrD5nLd?from=from_copylink';

/** 本机记住的已同意版本：版本升级后要求重新确认 */
const CONSENT_STORAGE_KEY = 'autoresume.legal.consent';

const RESEND_SECONDS = 60;

/** 忘记密码面板：QQ 邮箱验证码 → 新密码 */
function ForgotPasswordPanel({ onBack, onSuccess }: { onBack: () => void; onSuccess: (email: string) => void }) {
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [countdown, setCountdown] = useState(0);
  const [sending, setSending] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isQQEmail = /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,31}@qq\.com$/.test(email.trim().toLowerCase());

  useEffect(() => {
    if (countdown <= 0) return;
    const t = setTimeout(() => setCountdown((c) => c - 1), 1000);
    return () => clearTimeout(t);
  }, [countdown]);

  const sendCode = async () => {
    if (!isQQEmail || sending || countdown > 0) return;
    setSending(true);
    setError(null);
    setMessage(null);
    try {
      const res = await authApi.forgotCode(email.trim());
      setMessage(res.message);
      setCountdown(RESEND_SECONDS);
    } catch (err: any) {
      setError(err.message || '验证码发送失败');
    } finally {
      setSending(false);
    }
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!/^\d{6}$/.test(code) || newPassword.length < 6 || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await authApi.resetPassword(email.trim(), code, newPassword);
      onSuccess(email.trim());
    } catch (err: any) {
      setError(err.message || '重置失败');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="w-full max-w-[380px] mx-4 py-6 relative z-10">
      <button
        onClick={onBack}
        className="flex items-center gap-1 text-xs text-slate-500 hover:text-slate-300 mb-4 transition-colors"
      >
        <ArrowLeft size={14} />
        返回登录
      </button>

      <div className="card p-6 space-y-3.5">
        <div className="flex items-center gap-2.5 mb-1">
          <div className="w-9 h-9 rounded-xl bg-sky-500/15 text-sky-500 dark:text-sky-300 flex items-center justify-center">
            <KeyRound size={17} />
          </div>
          <div>
            <h2 className="text-base font-semibold text-slate-100">找回密码</h2>
            <p className="text-[11px] text-slate-500">仅支持注册时使用的 QQ 邮箱</p>
          </div>
        </div>

        <div className="relative">
          <Mail size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="注册邮箱（xxx@qq.com）"
            autoFocus
            className="w-full pl-9 pr-3 py-2.5 rounded-xl border border-slate-700 bg-slate-900 text-sm text-slate-200 placeholder:text-slate-600 outline-none focus:border-indigo-500 transition-colors"
          />
        </div>

        <div className="flex gap-2">
          <div className="relative flex-1">
            <Lock size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              inputMode="numeric"
              maxLength={6}
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
              placeholder="6 位验证码"
              className="w-full pl-9 pr-3 py-2.5 rounded-xl border border-slate-700 bg-slate-900 text-sm text-slate-200 placeholder:text-slate-600 outline-none focus:border-indigo-500 transition-colors"
            />
          </div>
          <button
            type="button"
            onClick={sendCode}
            disabled={!isQQEmail || sending || countdown > 0}
            className="shrink-0 px-3 py-2.5 rounded-xl border border-sky-500/30 text-xs text-sky-600 dark:text-sky-300 hover:bg-sky-500/10 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          >
            {sending ? <Loader2 size={14} className="animate-spin mx-auto" /> : countdown > 0 ? `${countdown}s 后重发` : '发送验证码'}
          </button>
        </div>

        <div className="relative">
          <Lock size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <input
            type="password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            placeholder="新密码（至少 6 位）"
            autoComplete="new-password"
            className="w-full pl-9 pr-3 py-2.5 rounded-xl border border-slate-700 bg-slate-900 text-sm text-slate-200 placeholder:text-slate-600 outline-none focus:border-indigo-500 transition-colors"
          />
        </div>

        {message && !error && (
          <div className="text-xs text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded-lg px-3 py-2">{message}</div>
        )}
        {error && (
          <div className="text-xs text-red-400 bg-red-500/10 border border-red-500/20 rounded-lg px-3 py-2">{error}</div>
        )}

        <button
          type="submit"
          onClick={submit}
          disabled={submitting || !isQQEmail || !/^\d{6}$/.test(code) || newPassword.length < 6}
          className="pill-btn pill-blue w-full !py-2.5 !text-sm disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {submitting ? <Loader2 size={16} className="animate-spin" /> : <KeyRound size={16} />}
          {submitting ? '重置中...' : '重置密码'}
        </button>
        <p className="text-[10px] text-slate-600 text-center">重置成功后，所有已登录设备将自动退出，请用新密码重新登录</p>
      </div>
    </div>
  );
}

interface LoginPageProps {
  initialStatus: 'not_logged_in' | 'banned' | null;
  banReason?: string | null;
  /** 被动退出原因（如账号在其他电脑登录），展示为提示条 */
  notice?: string | null;
  onLoggedIn: () => void;
  onSkip?: () => void;
}

export function LoginPage({ initialStatus, banReason, notice, onLoggedIn, onSkip }: LoginPageProps) {
  const [account, setAccount] = useState('');
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showRegister, setShowRegister] = useState(false);
  const [showForgot, setShowForgot] = useState(false);
  const [forgotDone, setForgotDone] = useState<string | null>(null);
  const [dismissedNotice, setDismissedNotice] = useState(false);
  const [agreed, setAgreed] = useState(() => {
    try {
      return localStorage.getItem(CONSENT_STORAGE_KEY) === LEGAL_VERSION;
    } catch {
      return false;
    }
  });
  const [docOpen, setDocOpen] = useState(false);
  const [docInitial, setDocInitial] = useState<LegalDocKey>('terms');
  const [consentHint, setConsentHint] = useState(false);
  const banned = initialStatus === 'banned';
  const noticeText = dismissedNotice ? null : notice;

  const openDoc = (key: LegalDocKey) => {
    setDocInitial(key);
    setDocOpen(true);
  };

  const acceptConsent = () => {
    setAgreed(true);
    setConsentHint(false);
    try {
      localStorage.setItem(CONSENT_STORAGE_KEY, LEGAL_VERSION);
    } catch {
      /* localStorage 不可用时仅本次会话有效 */
    }
    setDocOpen(false);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (account.trim().length < 3 || !password || loading) return;
    // 未勾选协议：不禁用按钮，点击后提示用户去勾选
    if (!agreed) {
      setConsentHint(true);
      return;
    }
    setConsentHint(false);
    setLoading(true);
    setError(null);
    try {
      await authApi.login(account.trim(), password, agreed ? LEGAL_VERSION : undefined);
      onLoggedIn();
    } catch (err: any) {
      setError(err.message || '登录失败');
    } finally {
      setLoading(false);
    }
  };

  if (showRegister) {
    return <RegisterPage onBack={() => setShowRegister(false)} onRegistered={onLoggedIn} />;
  }

  if (showForgot) {
    return (
      <div className="h-full flex items-center justify-center relative overflow-y-auto content-bg accent-indigo">
        <ThemeToggleButton floating />
        <ForgotPasswordPanel
          onBack={() => setShowForgot(false)}
          onSuccess={(email) => {
            setShowForgot(false);
            setAccount(email);
            setForgotDone(`${email} 的密码已重置，请用新密码登录`);
          }}
        />
      </div>
    );
  }

  const openTutorial = async () => {
    const bridge = (window as any).autoresume;
    if (bridge?.openExternal) {
      try {
        const res = await bridge.openExternal(TUTORIAL_URL);
        if (res?.ok !== false) return;
      } catch {
        /* 回落到 window.open */
      }
    }
    window.open(TUTORIAL_URL, '_blank', 'noopener,noreferrer');
  };

  return (
    <div className="h-full flex items-center justify-center relative overflow-y-auto content-bg accent-indigo">
      <ThemeToggleButton floating />
      {/* 背景柔和装饰光晕 */}
      <div className="pointer-events-none absolute -top-20 -left-20 w-96 h-96 rounded-full bg-blue-500/10 blur-3xl" />
      <div className="pointer-events-none absolute -bottom-24 -right-16 w-96 h-96 rounded-full bg-purple-500/10 blur-3xl" />

      <div className="w-full max-w-[380px] mx-4 py-6 relative z-10">
        {/* Logo */}
        <div className="flex flex-col items-center mb-6">
          <div className="w-14 h-14 rounded-2xl bg-gradient-to-br from-blue-500 to-indigo-600 flex items-center justify-center mb-3 shadow-lg shadow-indigo-500/25 ring-4 ring-indigo-500/10">
            <Bot size={30} className="text-white" strokeWidth={1.8} />
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100">AutoResume</h1>
          <p className="text-xs text-slate-500 mt-1">AI 驱动的求职自动化助手</p>
          <div className="flex items-center gap-2 mt-3">
            {['自动招呼', '简历优化', '模拟面试'].map((tag) => (
              <span key={tag} className="text-[10px] px-2.5 py-0.5 rounded-full bg-white/80 dark:bg-blacksection/60 border border-stroke text-slate-500">
                {tag}
              </span>
            ))}
          </div>
        </div>

        {/* 封禁提示 */}
        {banned && (
          <div className="card p-3 mb-3 flex items-start gap-2 border-red-500/30">
            <ShieldAlert size={16} className="text-red-400 shrink-0 mt-0.5" />
            <div className="text-xs text-red-300 leading-relaxed">
              <div className="font-semibold">账户已被禁用</div>
              {banReason && <div className="text-red-400/80 mt-0.5">{banReason}</div>}
              <div className="text-slate-500 mt-0.5">如有疑问请联系管理员，或使用其他账号登录</div>
            </div>
          </div>
        )}

        {/* 被动退出提示（如账号在其他电脑登录） */}
        {noticeText && !banned && (
          <div className="card p-3 mb-3 flex items-start gap-2 border-amber-500/30">
            <Info size={16} className="text-amber-400 shrink-0 mt-0.5" />
            <div className="text-xs text-amber-200 leading-relaxed flex-1">
              <div className="font-semibold">登录已失效</div>
              <div className="text-amber-300/80 mt-0.5">{noticeText}</div>
            </div>
            <button
              onClick={() => setDismissedNotice(true)}
              className="shrink-0 text-[11px] text-amber-400/70 hover:text-amber-300 transition-colors"
            >
              知道了
            </button>
          </div>
        )}

        {/* 登录表单 */}
        <form onSubmit={handleSubmit} className="card p-6 space-y-3.5">
          <div className="relative">
            <User size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              value={account}
              onChange={(e) => setAccount(e.target.value)}
              placeholder="账号"
              autoFocus
              className="w-full pl-9 pr-3 py-2.5 rounded-xl border border-slate-700 bg-slate-900 text-sm text-slate-200 placeholder:text-slate-600 outline-none focus:border-indigo-500 transition-colors"
            />
          </div>

          <div className="relative">
            <Lock size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="密码"
              autoComplete="current-password"
              className="w-full pl-9 pr-20 py-2.5 rounded-xl border border-slate-700 bg-slate-900 text-sm text-slate-200 placeholder:text-slate-600 outline-none focus:border-indigo-500 transition-colors"
            />
            <button
              type="button"
              onClick={() => { setForgotDone(null); setError(null); setShowForgot(true); }}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-[11px] text-sky-400 hover:text-sky-300 transition-colors"
            >
              忘记密码
            </button>
          </div>

          {forgotDone && (
            <div className="text-xs text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded-lg px-3 py-2">
              {forgotDone}
            </div>
          )}

          {error && (
            <div className="text-xs text-red-400 bg-red-500/10 border border-red-500/20 rounded-lg px-3 py-2">
              {error}
            </div>
          )}

          {/* 协议确认：未勾选也可点击登录，会提示勾选 */}
          <div
            className={`flex items-start gap-2 pt-1 rounded-lg px-2 py-1.5 -mx-2 transition-colors ${
              consentHint && !agreed
                ? 'bg-red-500/10 border border-red-500/30'
                : 'border border-transparent'
            }`}
          >
            <input
              id="legal-consent"
              type="checkbox"
              checked={agreed}
              onChange={(e) => {
                setAgreed(e.target.checked);
                if (e.target.checked) setConsentHint(false);
              }}
              className="mt-0.5 w-3.5 h-3.5 shrink-0 accent-sky-500 cursor-pointer"
            />
            <label htmlFor="legal-consent" className="text-[11px] text-slate-500 leading-relaxed cursor-pointer select-none">
              我已阅读并同意
              <button type="button" onClick={() => openDoc('terms')} className="text-sky-400 hover:text-sky-300 hover:underline mx-0.5">
                《用户协议》
              </button>
              <button type="button" onClick={() => openDoc('privacy')} className="text-sky-400 hover:text-sky-300 hover:underline mx-0.5">
                《隐私政策》
              </button>
              <button type="button" onClick={() => openDoc('disclaimer')} className="text-sky-400 hover:text-sky-300 hover:underline mx-0.5">
                《免责声明》
              </button>
            </label>
          </div>

          {consentHint && !agreed && (
            <div className="text-[11px] text-red-400 flex items-start gap-1.5 px-1">
              <span>请先勾选同意《用户协议》《隐私政策》《免责声明》后再登录</span>
            </div>
          )}

          <button
            type="submit"
            disabled={loading || account.trim().length < 3 || !password}
            className="pill-btn pill-blue w-full !py-2.5 !text-sm disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {loading ? (
              <Loader2 size={16} className="animate-spin" />
            ) : (
              <LogIn size={16} />
            )}
            {loading ? '登录中...' : '登录'}
          </button>
        </form>

        <button
          onClick={openTutorial}
          className="w-full mt-3 flex items-center justify-center gap-1.5 py-2.5 rounded-full border border-sky-500/30 bg-sky-500/5 text-xs text-sky-600 dark:text-sky-300 hover:bg-sky-500/10 transition-colors"
        >
          <BookOpen size={14} />
          使用教程（新手必看）
        </button>

        <p className="text-center text-xs text-slate-500 mt-4">
          还没有账号？
          <button
            onClick={() => setShowRegister(true)}
            className="text-indigo-500 dark:text-sky-400 hover:text-indigo-600 font-medium ml-1 transition-colors"
          >
            立即注册
          </button>
        </p>

        {!banned && onSkip && (
          <button
            onClick={onSkip}
            className="w-full mt-3 py-2.5 rounded-full border border-slate-700 bg-slate-900 text-xs text-slate-400 hover:text-slate-200 hover:border-slate-500 transition-colors"
          >
            跳过登录，直接使用
          </button>
        )}
        {!banned && onSkip && (
          <p className="text-center text-[10px] text-slate-600 mt-2">
            跳过后可正常使用，自动打招呼、官方模型与添加自定义模型需登录
          </p>
        )}

        {/* 底部常驻协议入口，未勾选也能随时查看 */}
        <div className="flex items-center justify-center gap-2 mt-5 text-[10px] text-slate-600">
          <button onClick={() => openDoc('terms')} className="hover:text-slate-400 transition-colors">
            用户协议
          </button>
          <span className="text-slate-700">|</span>
          <button onClick={() => openDoc('privacy')} className="hover:text-slate-400 transition-colors">
            隐私政策
          </button>
          <span className="text-slate-700">|</span>
          <button onClick={() => openDoc('disclaimer')} className="hover:text-slate-400 transition-colors">
            免责声明
          </button>
        </div>
      </div>

      <LegalDocModal
        open={docOpen}
        initial={docInitial}
        onClose={() => setDocOpen(false)}
        onAgree={acceptConsent}
      />
    </div>
  );
}
