import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, Gift, Loader2, Lock, Mail, ShieldCheck, Ticket, UserPlus } from 'lucide-react';
import { authApi } from '../../api/authApi';
import { ThemeToggleButton } from '../common/ThemeToggleButton';
import { LEGAL_VERSION, LegalDocModal, type LegalDocKey } from './LegalDocs';

const QQ_EMAIL_RE = /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,31}@qq\.com$/;
const CONSENT_STORAGE_KEY = 'autoresume.legal.consent';

interface RegisterPageProps {
  onBack: () => void;
  /** 注册成功即登录，通知外层刷新登录态 */
  onRegistered?: () => void;
}

const inputCls =
  'w-full pl-9 pr-3 py-2.5 rounded-xl border border-slate-700 bg-slate-900 text-sm text-slate-200 placeholder:text-slate-600 outline-none focus:border-indigo-500 transition-colors';

export function RegisterPage({ onBack, onRegistered }: RegisterPageProps) {
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPwd, setConfirmPwd] = useState('');
  const [inviteCode, setInviteCode] = useState('');
  const [sending, setSending] = useState(false);
  const [countdown, setCountdown] = useState(0);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [agreed, setAgreed] = useState(() => {
    try {
      return localStorage.getItem(CONSENT_STORAGE_KEY) === LEGAL_VERSION;
    } catch {
      return false;
    }
  });
  const [consentHint, setConsentHint] = useState(false);
  const [docOpen, setDocOpen] = useState(false);
  const [docInitial, setDocInitial] = useState<LegalDocKey>('terms');
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current) window.clearInterval(timerRef.current);
    };
  }, []);

  const startCountdown = (seconds: number) => {
    setCountdown(seconds);
    if (timerRef.current) window.clearInterval(timerRef.current);
    timerRef.current = window.setInterval(() => {
      setCountdown((c) => {
        if (c <= 1 && timerRef.current) window.clearInterval(timerRef.current);
        return Math.max(0, c - 1);
      });
    }, 1000);
  };

  const emailValid = QQ_EMAIL_RE.test(email.trim().toLowerCase());

  const sendCode = async () => {
    if (sending || countdown > 0) return;
    setError(null);
    setInfo(null);
    if (!emailValid) {
      setError('请输入正确的 QQ 邮箱（仅支持 @qq.com）');
      return;
    }
    setSending(true);
    try {
      const res = await authApi.sendCode(email.trim().toLowerCase());
      setInfo(res.message || '验证码已发送，请查收邮件（注意垃圾箱）');
      startCountdown(60);
    } catch (e: any) {
      setError(e.message || '验证码发送失败');
    } finally {
      setSending(false);
    }
  };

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
    if (submitting) return;
    setError(null);
    setInfo(null);
    if (!emailValid) { setError('请输入正确的 QQ 邮箱（仅支持 @qq.com）'); return; }
    if (!/^\d{6}$/.test(code)) { setError('请输入 6 位数字验证码'); return; }
    if (password.length < 6) { setError('密码至少 6 位'); return; }
    if (password !== confirmPwd) { setError('两次输入的密码不一致'); return; }
    if (!agreed) { setConsentHint(true); return; }
    setConsentHint(false);
    setSubmitting(true);
    try {
      await authApi.register(
        email.trim().toLowerCase(),
        code,
        password,
        inviteCode.trim() || undefined,
        LEGAL_VERSION,
      );
      if (onRegistered) onRegistered();
      else onBack();
    } catch (err: any) {
      setError(err.message || '注册失败');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="h-full overflow-y-auto scrollbar-thin relative content-bg accent-purple">
      <ThemeToggleButton floating />
      <div className="w-full max-w-md mx-auto px-4 py-8 relative z-10">
        <div className="flex items-center gap-3 mb-6">
          <button
            onClick={onBack}
            className="w-10 h-10 rounded-xl border border-slate-700 bg-slate-900 flex items-center justify-center text-slate-400 hover:text-slate-200 hover:border-indigo-500 transition-colors shadow-sm"
            title="返回登录"
          >
            <ArrowLeft size={17} />
          </button>
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-slate-100">注册账号</h1>
            <p className="text-xs text-slate-500 mt-0.5">QQ 邮箱验证注册，注册成功自动登录</p>
          </div>
        </div>

        {/* 注册福利 */}
        <div className="card p-4 mb-4 flex items-start gap-3 !border-amber-400/30">
          <div className="w-10 h-10 rounded-xl bg-amber-500 text-white flex items-center justify-center shrink-0 shadow-md">
            <Gift size={18} />
          </div>
          <div className="text-xs text-slate-500 leading-relaxed">
            <span className="text-amber-600 dark:text-amber-300 font-semibold">注册即送 Token 奖励额度</span>
            ，每日签到再领额度，邀请好友注册双方都得奖励。
            奖励额度永久有效，每日基础额度用完后自动使用。
          </div>
        </div>

        <form onSubmit={handleSubmit} className="card p-6 space-y-3.5">
          {/* 邮箱 */}
          <div className="relative">
            <Mail size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="QQ 邮箱（如 12345678@qq.com）"
              autoFocus
              className={inputCls}
            />
          </div>

          {/* 验证码 */}
          <div className="flex gap-2">
            <div className="relative flex-1">
              <ShieldCheck size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                inputMode="numeric"
                maxLength={6}
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
                placeholder="6 位邮箱验证码"
                className={inputCls}
              />
            </div>
            <button
              type="button"
              onClick={sendCode}
              disabled={sending || countdown > 0 || !emailValid}
              className="shrink-0 px-4 rounded-xl border border-indigo-500/40 bg-slate-900 text-xs text-indigo-600 dark:text-sky-300 hover:bg-indigo-500/10 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
            >
              {sending ? <Loader2 size={14} className="animate-spin" /> : countdown > 0 ? `${countdown}s 后重发` : '获取验证码'}
            </button>
          </div>

          {/* 密码 */}
          <div className="relative">
            <Lock size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="设置密码（至少 6 位）"
              autoComplete="new-password"
              className={inputCls}
            />
          </div>
          <div className="relative">
            <Lock size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="password"
              value={confirmPwd}
              onChange={(e) => setConfirmPwd(e.target.value)}
              placeholder="确认密码"
              autoComplete="new-password"
              className={inputCls}
            />
          </div>

          {/* 邀请码（选填） */}
          <div className="relative">
            <Ticket size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              maxLength={16}
              value={inviteCode}
              onChange={(e) => setInviteCode(e.target.value.toUpperCase().replace(/\s/g, ''))}
              placeholder="邀请码（选填，填了双方都得奖励）"
              className={inputCls}
            />
          </div>

          {info && (
            <div className="text-xs text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded-lg px-3 py-2">
              {info}
            </div>
          )}
          {error && (
            <div className="text-xs text-red-400 bg-red-500/10 border border-red-500/20 rounded-lg px-3 py-2">
              {error}
            </div>
          )}

          {/* 协议确认 */}
          <div
            className={`flex items-start gap-2 pt-1 rounded-lg px-2 py-1.5 -mx-2 transition-colors ${
              consentHint && !agreed ? 'bg-red-500/10 border border-red-500/30' : 'border border-transparent'
            }`}
          >
            <input
              id="reg-legal-consent"
              type="checkbox"
              checked={agreed}
              onChange={(e) => {
                setAgreed(e.target.checked);
                if (e.target.checked) setConsentHint(false);
              }}
              className="mt-0.5 w-3.5 h-3.5 shrink-0 accent-sky-500 cursor-pointer"
            />
            <label htmlFor="reg-legal-consent" className="text-[11px] text-slate-500 leading-relaxed cursor-pointer select-none">
              我已阅读并同意
              <button type="button" onClick={() => openDoc('terms')} className="text-indigo-500 dark:text-sky-400 hover:underline mx-0.5">
                《用户协议》
              </button>
              <button type="button" onClick={() => openDoc('privacy')} className="text-indigo-500 dark:text-sky-400 hover:underline mx-0.5">
                《隐私政策》
              </button>
              <button type="button" onClick={() => openDoc('disclaimer')} className="text-indigo-500 dark:text-sky-400 hover:underline mx-0.5">
                《免责声明》
              </button>
            </label>
          </div>
          {consentHint && !agreed && (
            <div className="text-[11px] text-red-400 px-1">
              请先勾选同意《用户协议》《隐私政策》《免责声明》后再注册
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="pill-btn pill-blue w-full !py-2.5 !text-sm disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {submitting ? <Loader2 size={16} className="animate-spin" /> : <UserPlus size={16} />}
            {submitting ? '注册中...' : '注册并登录'}
          </button>
        </form>

        <p className="text-center text-xs text-slate-600 mt-4">
          已有账号？
          <button onClick={onBack} className="text-indigo-500 dark:text-sky-400 font-medium ml-1 transition-colors">
            直接登录
          </button>
        </p>
        <p className="text-center text-[10px] text-slate-600 mt-2 leading-relaxed">
          仅支持 @qq.com 邮箱注册；账号与首次注册的电脑绑定，换电脑请联系管理员解绑
        </p>
      </div>

      <LegalDocModal open={docOpen} initial={docInitial} onClose={() => setDocOpen(false)} onAgree={acceptConsent} />
    </div>
  );
}
