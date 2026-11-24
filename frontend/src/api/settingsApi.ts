/** 设置接口：浏览器内核来源（本机 Chrome / 内置 Chrome）。 */
import { authHeaders } from './common';

const isDev = location.port === '5173';
const isElectron = !!(window as any).autoresume?.apiBase;
const API_BASE = isDev ? '' : (isElectron ? (window as any).autoresume.apiBase : '');

export type BrowserMode = 'auto' | 'system' | 'bundled';

export interface ChromeCandidate {
  path: string;
  source: 'system' | 'bundled';
  source_label: string;
  version: string;
  product: string;
  exists: boolean;
  major: number;
}

export interface BrowserSettings {
  mode: BrowserMode;
  mode_label: string;
  /** 当前实际会使用的内核 */
  resolved: ChromeCandidate | null;
  /** 本机已安装的 Google Chrome */
  system: ChromeCandidate | null;
  /** 随包内置的 Chrome for Testing */
  bundled: ChromeCandidate | null;
  lag_major: number;
  lag_warn_major: number;
  warning: string | null;
}

async function http<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
  });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json();
}

export const settingsApi = {
  getBrowser: () => http<BrowserSettings>('/api/settings/browser'),
  setBrowserMode: (mode: BrowserMode) =>
    http<BrowserSettings>('/api/settings/browser', {
      method: 'PUT',
      body: JSON.stringify({ mode }),
    }),
  /** 用户刚装完 Chrome 时重新探测（清掉后端版本缓存） */
  rescanBrowser: () => http<BrowserSettings>('/api/settings/browser/rescan', { method: 'POST' }),
};
