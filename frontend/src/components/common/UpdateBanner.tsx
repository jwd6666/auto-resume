import { useState } from 'react';
import { AlertTriangle, Download, ExternalLink, RefreshCw, X } from 'lucide-react';
import { openDownloadUrl, pickUpdateUrl, type UpdateInfo } from '../../api/updateApi';
import { formatBytes, useInAppUpdate } from '../../hooks/useInAppUpdate';

interface UpdateBannerProps {
  update: UpdateInfo;
  force: boolean;
  currentVersion: string;
  onSkip: (version: string) => void;
  onDismiss: () => void;
}

export function UpdateBanner({ update, force, currentVersion, onSkip, onDismiss }: UpdateBannerProps) {
  const [expanded, setExpanded] = useState(false);
  const app = useInAppUpdate();
  const url = pickUpdateUrl(update, app.supported);
  const busy = app.percent !== null || app.installing;
  const notesLines = (update.notes || '').split('\n').map((l) => l.trim()).filter(Boolean);

  const handleUpdate = () => {
    if (!url) return;
    // 站内：桌面端 + 后台安装包地址；否则跳浏览器
    if (app.supported && update.in_app_url) {
      app.start(url);
    } else {
      openDownloadUrl(url);
    }
  };

  const primaryLabel = app.installing
    ? '正在安装，应用即将重启…'
    : app.percent !== null
      ? `正在下载 ${app.percent}%${update.file_size ? ` · ${formatBytes(update.file_size)}` : ''}`
      : app.supported && update.in_app_url
        ? `立即更新${update.file_size ? ` (${formatBytes(update.file_size)})` : ''}`
        : '前往下载';

  return (
    <div
      className={`px-5 py-2.5 border-b flex items-start gap-3 animate-fade-in ${
        force
          ? 'bg-red-500/15 border-red-500/40'
          : 'bg-brand-500/10 border-brand-500/25'
      }`}
    >
      {force ? (
        <AlertTriangle size={17} className="text-red-400 shrink-0 mt-0.5" />
      ) : (
        <Download size={16} className="text-brand-400 shrink-0 mt-0.5" />
      )}

      <div className="flex-1 min-w-0 text-sm">
        <div className="flex items-center gap-2 flex-wrap">
          <span className={force ? 'text-red-600 dark:text-red-300 font-semibold' : 'text-indigo-600 dark:text-brand-300 font-semibold'}>
            {force ? '重要更新' : '发现新版本'} v{update.version}
          </span>
          <span className="text-xs text-slate-500">当前 v{currentVersion}</span>
          {notesLines.length > 0 && (
            <button
              onClick={() => setExpanded((v) => !v)}
              className="text-xs text-slate-400 hover:text-slate-200 underline underline-offset-2"
            >
              {expanded ? '收起' : '查看更新内容'}
            </button>
          )}
        </div>
        {expanded && notesLines.length > 0 && (
          <ul className="mt-1.5 space-y-0.5 text-xs text-slate-400 list-disc list-inside">
            {notesLines.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        )}
        {app.percent !== null && !app.installing && (
          <div className="mt-1.5 h-1 w-56 rounded-full bg-slate-700/70 overflow-hidden">
            <div className="h-full bg-brand-500 transition-all" style={{ width: `${app.percent}%` }} />
          </div>
        )}
        {app.error && (
          <p className="mt-1 text-xs text-red-400">
            站内更新失败：{app.error}
            {update.download_url && (
              <button onClick={() => openDownloadUrl(update.download_url!)} className="ml-2 underline underline-offset-2">
                改用浏览器下载
              </button>
            )}
            <button onClick={app.reset} className="ml-2 underline underline-offset-2 text-slate-400 hover:text-slate-200">重试</button>
          </p>
        )}
      </div>

      <div className="flex items-center gap-2 shrink-0">
        {url && (
          <button
            onClick={handleUpdate}
            disabled={busy}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-white transition-colors disabled:opacity-70 disabled:cursor-default ${
              force
                ? 'bg-red-500 hover:bg-red-400'
                : 'bg-gradient-to-r from-brand-600 to-brand-500 hover:brightness-110'
            }`}
          >
            {busy ? <RefreshCw size={13} className="animate-spin" /> : app.supported && update.in_app_url ? <Download size={13} /> : <ExternalLink size={13} />}
            {primaryLabel}
          </button>
        )}
        {!force && (
          <>
            <button
              onClick={() => onSkip(update.version)}
              className="px-2 py-1.5 rounded-lg text-xs text-slate-500 hover:text-slate-300"
              title="此版本不再提醒"
            >
              跳过此版本
            </button>
            <button
              onClick={onDismiss}
              className="w-6 h-6 flex items-center justify-center rounded text-slate-500 hover:text-slate-300 hover:bg-white/5"
              title="本次不提醒"
            >
              <X size={14} />
            </button>
          </>
        )}
      </div>
    </div>
  );
}
