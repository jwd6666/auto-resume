import { useState } from 'react';
import { BookOpen, Bot, Info, Loader2, Lock, LogIn, User, ShieldAlert } from 'lucide-react';
import { authApi } from '../../api/authApi';
import { RegisterPage } from './RegisterPage';
import { LEGAL_VERSION, LegalDocModal, type LegalDocKey } from './LegalDocs';

/** 使用教程（飞书 wiki） */
const TUTORIAL_URL = 'https://rcnchhlydglp.feishu.cn/wiki/KzNTwo9zDiqmuykXpXEctrD5nLd?from=from_copylink';

/** 本机记住的已同意版本：版本升级后要求重新确认 */
const CONSENT_STORAGE_KEY = 'autoresume.legal.consent';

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
    return <RegisterPage onBack={() => setShowRegister(false)} />;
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
    <div className="h-full flex items-center justify-center" style={{ background: '#0f172a' }}>
      <div className="w-full max-w-sm mx-4">
        {/* Logo */}
        <div className="flex flex-col items-center mb-6">
          <div className="w-16 h-16 rounded-2xl bg-gradient-brand flex items-center justify-center mb-3 shadow-lg shadow-brand-500/25">
            <Bot size={34} className="text-white" strokeWidth={1.5} />
          </div>
          <h1 className="text-2xl font-bold text-slate-100">AutoResume</h1>
          <p className="text-sm text-slate-500 mt-1">AI 驱动的求职自动化助手</p>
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
        <form onSubmit={handleSubmit} className="card p-5 space-y-3">
          <div className="relative">
            <User size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              value={account}
              onChange={(e) => setAccount(e.target.value)}
              placeholder="账号"
              autoFocus
              className="w-full pl-9 pr-3 py-2.5 rounded-lg border border-slate-700 text-sm text-slate-200 placeholder:text-slate-600 outline-none focus:border-sky-500 transition-colors"
              style={{ background: '#0b1220' }}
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
              className="w-full pl-9 pr-3 py-2.5 rounded-lg border border-slate-700 text-sm text-slate-200 placeholder:text-slate-600 outline-none focus:border-sky-500 transition-colors"
              style={{ background: '#0b1220' }}
            />
          </div>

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
            className="btn-primary w-full py-2.5 disabled:opacity-50 disabled:cursor-not-allowed"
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
          className="w-full mt-3 flex items-center justify-center gap-1.5 py-2 rounded-lg border border-sky-500/30 text-xs text-sky-300 hover:text-sky-200 hover:border-sky-400 hover:bg-sky-500/10 transition-colors"
          style={{ background: '#0b1220' }}
        >
          <BookOpen size={14} />
          使用教程（新手必看）
        </button>

        <p className="text-center text-xs text-slate-600 mt-4">
          还没有账号？
          <button
            onClick={() => setShowRegister(true)}
            className="text-sky-400 hover:text-sky-300 font-medium ml-1 transition-colors"
          >
            立即注册
          </button>
        </p>

        {!banned && onSkip && (
          <button
            onClick={onSkip}
            className="w-full mt-3 py-2 rounded-lg border border-slate-700 text-xs text-slate-400 hover:text-slate-200 hover:border-slate-500 transition-colors"
            style={{ background: '#0b1220' }}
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
