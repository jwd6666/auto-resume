import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * 站内更新：下载安装包 → 静默安装 → 应用自动重启。
 *
 * 仅在打包后的桌面应用（Electron preload 注入了 downloadUpdate）中可用；
 * 浏览器 / 开发模式返回 supported=false，由调用方回退到「前往下载」外链。
 */

export interface DownloadProgress {
  received: number;
  total: number;
  percent: number;
}

export interface InAppUpdateState {
  /** 当前环境是否支持站内安装 */
  supported: boolean;
  /** 0-100；未开始为 null */
  percent: number | null;
  /** 下载完成后、安装器拉起前的短暂状态 */
  installing: boolean;
  error: string | null;
  start: (url: string) => Promise<void>;
  reset: () => void;
}

interface UpdateBridge {
  isPackagedApp?: boolean;
  downloadUpdate?: (url: string) => Promise<{ ok: boolean; path?: string; error?: string }>;
  onUpdateProgress?: (cb: (p: DownloadProgress) => void) => () => void;
}

export function formatBytes(n: number): string {
  if (!n) return '';
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${n} B`;
}

export function useInAppUpdate(): InAppUpdateState {
  const bridge = (window as any).autoresume as UpdateBridge | undefined;
  const supported = !!(bridge?.isPackagedApp && bridge?.downloadUpdate);
  const [percent, setPercent] = useState<number | null>(null);
  const [installing, setInstalling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const unsubRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    if (!supported || !bridge?.onUpdateProgress) return;
    unsubRef.current = bridge.onUpdateProgress((p) => {
      setPercent(p.percent);
      if (p.percent >= 100) setInstalling(true);
    });
    return () => {
      unsubRef.current?.();
      unsubRef.current = null;
    };
  }, [supported]);

  const start = useCallback(async (url: string) => {
    if (!bridge?.downloadUpdate) return;
    setError(null);
    setPercent(0);
    setInstalling(false);
    const res = await bridge.downloadUpdate(url);
    if (!res?.ok) {
      setError(res?.error || '下载失败');
      setPercent(null);
      setInstalling(false);
      return;
    }
    // 安装器已拉起，主进程会自行退出应用
    setInstalling(true);
  }, [bridge]);

  const reset = useCallback(() => {
    setError(null);
    setPercent(null);
    setInstalling(false);
  }, []);

  return { supported, percent, installing, error, start, reset };
}
