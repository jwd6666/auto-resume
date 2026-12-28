import { AlertTriangle, Download, ExternalLink, RefreshCw } from 'lucide-react';
import { openDownloadUrl, pickUpdateUrl, type UpdateInfo } from '../../api/updateApi';
import { formatBytes, useInAppUpdate } from '../../hooks/useInAppUpdate';

interface ForceUpdateGateProps {
  update: UpdateInfo;
  currentVersion: string;
}

/** 强制更新拦截页：覆盖整个应用，仅允许前往下载新版本。 */
export function ForceUpdateGate({ update, currentVersion }: ForceUpdateGateProps) {
  const notesLines = (update.notes || '').split('\n').map((l) => l.trim()).filter(Boolean);
  const app = useInAppUpdate();
  const url = pickUpdateUrl(update, app.supported);
  const inApp = app.supported && !!update.in_app_url;
  const busy = app.percent !== null || app.installing;

  const label = app.installing
    ? '正在安装，应用即将重启…'
    : app.percent !== null
      ? `正在下载 ${app.percent}%`
      : inApp
        ? `立即更新到 v${update.version}`
        : `前往下载 v${update.version}`;

  return (
    <div className="h-full flex items-center justify-center bg-surface-850 p-6 animate-fade-in">
      <div className="card p-8 max-w-md w-full text-center">
        <div className="w-16 h-16 rounded-2xl bg-red-500/15 flex items-center justify-center mx-auto mb-5">
          <AlertTriangle size={30} className="text-red-400" />
        </div>
        <h1 className="text-lg font-bold text-slate-100">需要更新后才能继续使用</h1>
        <p className="text-sm text-slate-400 mt-2">
          当前版本 v{currentVersion} 已停用，请更新到 <span className="text-slate-200 font-medium">v{update.version}</span> 后重新打开应用。
        </p>
        {notesLines.length > 0 && (
          <ul className="mt-4 text-left text-xs text-slate-400 space-y-1 border border-slate-800 rounded-lg p-3 max-h-40 overflow-y-auto scrollbar-thin list-disc list-inside">
            {notesLines.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        )}
        <button
          onClick={() => (inApp ? app.start(url) : openDownloadUrl(url))}
          disabled={!url || busy}
          className="mt-6 w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg text-sm font-semibold text-white bg-red-500 hover:bg-red-400 transition-colors disabled:opacity-70 disabled:cursor-default"
        >
          {busy ? <RefreshCw size={15} className="animate-spin" /> : inApp ? <Download size={15} /> : <ExternalLink size={15} />}
          {label}
        </button>
        {app.percent !== null && !app.installing && (
          <div className="mt-3 h-1 w-full rounded-full bg-slate-700/70 overflow-hidden">
            <div className="h-full bg-red-500 transition-all" style={{ width: `${app.percent}%` }} />
          </div>
        )}
        {app.error && (
          <p className="text-[11px] text-red-400 mt-3">
            站内更新失败：{app.error}
            <button onClick={app.reset} className="ml-2 underline underline-offset-2">重试</button>
            {update.download_url && (
              <button onClick={() => openDownloadUrl(update.download_url!)} className="ml-2 underline underline-offset-2">
                浏览器下载
              </button>
            )}
          </p>
        )}
        <p className="text-[11px] text-slate-600 mt-3">
          {inApp
            ? `安装包${update.file_size ? `（${formatBytes(update.file_size)}）` : ''}将自动下载并安装，完成后应用会自动重新打开`
            : '下载完成后安装新版本即可恢复使用'}
        </p>
      </div>
    </div>
  );
}
