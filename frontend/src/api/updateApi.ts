/** 更新检查 API（本地 sidecar）。 */
import { authHeaders } from './common';

const isDev = location.port === '5173';
const isElectron = !!(window as any).autoresume?.apiBase;
const API_BASE = isDev ? '' : (isElectron ? (window as any).autoresume.apiBase : '');

export interface UpdateInfo {
  version: string;
  notes: string;
  /** 外部下载链接（官网/网盘）；后台直接上传安装包时可为空字符串 */
  download_url: string;
  /** 后台安装包的站内下载地址（云端 uploads），桌面端优先用它做站内更新 */
  in_app_url?: string | null;
  /** 安装包字节数，用于显示下载体积 */
  file_size?: number;
  force: boolean;
  published_at?: string | null;
}

export interface UpdateStatus {
  current_version: string;
  latest: UpdateInfo | null;
  update_available: boolean;
  force: boolean;
  prompt_enabled: boolean;
  skipped_version: string | null;
  should_prompt: boolean;
  last_checked_at: string | null;
}

async function http<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
  });
  if (!res.ok) throw new Error(`${res.status}`);
  return res.json();
}

export const updateApi = {
  check: () => http<UpdateStatus>('/api/updates/check'),
  checkNow: () => http<UpdateStatus>('/api/updates/check-now', { method: 'POST' }),
  setPromptEnabled: (enabled: boolean) =>
    http<{ ok: boolean; settings: { prompt_enabled: boolean; skipped_version: string | null } }>(
      '/api/updates/settings',
      { method: 'PUT', body: JSON.stringify({ prompt_enabled: enabled }) },
    ),
  skipVersion: (version: string) =>
    http<{ ok: boolean; settings: { prompt_enabled: boolean; skipped_version: string | null } }>(
      '/api/updates/settings',
      { method: 'PUT', body: JSON.stringify({ skip_version: version }) },
    ),
};

/** 用系统浏览器打开更新下载外链（Electron 走 IPC，浏览器开发期直接 window.open） */
export function openDownloadUrl(url: string): void {
  const bridge = (window as any).autoresume;
  if (bridge?.openExternal) {
    bridge.openExternal(url);
  } else {
    window.open(url, '_blank', 'noopener,noreferrer');
  }
}

/** 选出本次更新要用的下载地址：站内安装优先用后台安装包地址，否则退到外链；都没有返回 '' */
export function pickUpdateUrl(update: UpdateInfo, inApp: boolean): string {
  if (inApp && update.in_app_url) return update.in_app_url;
  return update.download_url || update.in_app_url || '';
}
