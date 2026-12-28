/** 云端鉴权 API（经本地 sidecar 转发到云端服务器）。 */
import { authHeaders } from './common';

const isDev = location.port === '5173';
const isElectron = !!(window as any).autoresume?.apiBase;
const API_BASE = isDev ? '' : (isElectron ? (window as any).autoresume.apiBase : '');

export interface AuthUser {
  id: number;
  account: string;
  nickname: string;
  role: string;
  status: string;
  /** 云端下发的功能开关（登录/心跳携带），如 model_menu_enabled 控制侧边栏「模型管理」菜单 */
  flags?: Record<string, boolean>;
}

export interface AuthStatus {
  status: 'not_logged_in' | 'active' | 'banned';
  user: AuthUser | null;
  ban_reason: string | null;
  /** 被动退出原因（如账号在其他电脑登录） */
  notice?: string | null;
  cloud_server: string;
}

/** 额度用量：按功能来源的明细项（label 由后端映射，如 自动打招呼/简历对话） */
export interface UsageSourceItem {
  source: string;
  label: string;
  tokens: number;
  requests: number;
}

export interface UsageStats {
  day: string;
  today_tokens: number;
  today_requests: number;
  month_tokens: number;
  month_requests: number;
  daily_quota: number;
  remaining_today: number;
  /** 奖励池永久余额（签到/邀请/注册赠送所得） */
  bonus_balance: number;
  /** 今日从奖励池消耗 */
  today_bonus_tokens: number;
  today_by_source: UsageSourceItem[];
  month_by_source: UsageSourceItem[];
}

export interface CheckinStatus {
  /** 签到活动开关（后台可关闭；关闭时客户端隐藏入口） */
  enabled: boolean;
  checked_today: boolean;
  streak: number;
  bonus_balance: number;
  base_reward: number;
  streak_bonus: number;
  streak_cycle: number;
  days_to_bonus: number;
}

export interface CheckinResult {
  ok: boolean;
  reward: number;
  streak_bonus_applied: boolean;
  streak: number;
  bonus_balance: number;
}

export interface InviteInfo {
  /** 邀请活动开关（关闭时不计奖，客户端显示「暂未开放」） */
  enabled: boolean;
  invite_code: string;
  invited_count: number;
  total_reward: number;
  today_rewarded_count: number;
  reward_inviter: number;
  reward_invitee: number;
  daily_cap: number;
  bonus_balance: number;
}

async function http<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try { detail = (await res.json()).detail ?? detail; } catch { /* ignore */ }
    throw new Error(detail);
  }
  return res.json();
}

export const authApi = {
  status: () => http<AuthStatus>('/api/auth/status'),
  login: (account: string, password: string, consentVersion?: string) =>
    http<AuthStatus>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ account, password, consent_version: consentVersion }),
    }),
  logout: () => http<AuthStatus>('/api/auth/logout', { method: 'POST' }),
  sendCode: (email: string) =>
    http<{ ok: boolean; message: string }>('/api/auth/send-code', {
      method: 'POST',
      body: JSON.stringify({ email }),
    }),
  register: (email: string, code: string, password: string, inviteCode?: string, consentVersion?: string) =>
    http<AuthStatus>('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify({
        email,
        code,
        password,
        invite_code: inviteCode || undefined,
        consent_version: consentVersion,
      }),
    }),
  /** 忘记密码：向已注册的 QQ 邮箱发送重置验证码 */
  forgotCode: (email: string) =>
    http<{ ok: boolean; message: string }>('/api/auth/forgot-code', {
      method: 'POST',
      body: JSON.stringify({ email }),
    }),
  /** 忘记密码：用邮箱验证码重置密码（成功后旧登录态全部失效） */
  resetPassword: (email: string, code: string, newPassword: string) =>
    http<{ ok: boolean; message: string }>('/api/auth/reset-password', {
      method: 'POST',
      body: JSON.stringify({ email, code, new_password: newPassword }),
    }),
  checkinStatus: () => http<CheckinStatus>('/api/auth/checkin'),
  checkin: () => http<CheckinResult>('/api/auth/checkin', { method: 'POST' }),
  invite: () => http<InviteInfo>('/api/auth/invite'),
  changePassword: (oldPassword: string, newPassword: string) =>
    http<{ ok: boolean; message: string }>('/api/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
    }),
  cloudModels: () => http<any[]>('/api/auth/cloud-models'),
  cloudActivate: (templateId: number) =>
    http<{ ok: boolean; provider: string }>('/api/auth/cloud-activate', {
      method: 'POST',
      body: JSON.stringify({ template_id: templateId }),
    }),
  usage: () => http<UsageStats>('/api/auth/usage'),
};
