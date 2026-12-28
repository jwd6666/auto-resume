import { useState, useEffect, useCallback, useRef } from 'react';
import { Briefcase, FileText, Loader2, AlertTriangle, X, RotateCw, Check, Sparkles, Cpu, ChevronDown, Settings } from 'lucide-react';
import clsx from 'clsx';
import type { Job, Resume, CustomModel } from '../../api/agentApi';
import { agentApi } from '../../api/agentApi';
import { authApi } from '../../api/authApi';
import { JobPanel } from './JobPanel';
import { ResumePanel } from './ResumePanel';
import { ChatPanel, type ChatPanelHandle } from './ChatPanel';
import { BrowserPreview, type BrowserPreviewHandle } from './BrowserPreview';
import { RestyleResumeModal, type RestyleParams } from './RestyleResumeModal';
import { RestyleProgressDialog, type RestyleProgressState } from './RestyleProgressDialog';
import { GenerateResumeInline } from './GenerateResumeInline';

interface UploadTask {
  id: number;
  filename: string;
  status: 'uploading' | 'error' | 'done';
  mode: 'modal' | 'toast';
  message?: string;
  retryFile?: File;
  jobId?: number;
}

const DEFAULT_RATIO = 0.38;
const MIN_RATIO = 0.2;
const MAX_RATIO = 0.65;

interface ModelOption {
  providerKey: string;
  modelId: string;
  label: string;
  hasKey: boolean;
}

export function ResumeAgentPage() {
  const [job, setJob] = useState<Job | null>(null);
  const [resume, setResume] = useState<Resume | null>(null);
  const [resumeTick, setResumeTick] = useState(0);
  const [jobModalOpen, setJobModalOpen] = useState(false);
  const [resumeModalOpen, setResumeModalOpen] = useState(false);
  const [restyleModalOpen, setRestyleModalOpen] = useState(false);
  const [restyleProgress, setRestyleProgress] = useState<RestyleProgressState | null>(null);
  const restyleAbortRef = useRef<AbortController | null>(null);
  const restyleParamsRef = useRef<RestyleParams | null>(null);
  const restyleResumeIdRef = useRef<number | null>(null);
  const [sourceHtml, setSourceHtml] = useState('');
  const [generatePanelOpen, setGeneratePanelOpen] = useState(false);

  // ── 模型选择（全局设置，与 AI 生成简历并排展示）──
  const [modelOptions, setModelOptions] = useState<ModelOption[]>([]);
  const selectedProviderRef = useRef('');
  const selectedModelRef = useRef('');
  const [selectedLabel, setSelectedLabel] = useState('');
  const [modelDropdownOpen, setModelDropdownOpen] = useState(false);
  const [modelReady, setModelReady] = useState<boolean | null>(null);

  const loadModels = useCallback(() => {
    agentApi.getSettings().then(s => {
      const providers = s.providers as Record<string, any>;
      const customModels: CustomModel[] = s.custom_models || [];
      const opts: ModelOption[] = [];
      for (const [key, pconfig] of Object.entries(providers)) {
        const hasKey = !!s.api_keys_set[key];
        for (const m of pconfig.models || []) {
          opts.push({ providerKey: key, modelId: m.id, label: `${pconfig.name_cn} · ${m.name}`, hasKey });
        }
      }
      for (const cm of customModels) {
        opts.push({ providerKey: `custom:${cm.id}`, modelId: cm.model_id, label: `自定义 · ${cm.display_name || cm.model_id}`, hasKey: true });
      }
      authApi.cloudModels().then(templates => {
        for (const tpl of templates) {
          opts.push({ providerKey: `cloud:${tpl.id}`, modelId: tpl.model_id, label: `官方 · ${tpl.display_name || tpl.model_id}`, hasKey: true });
        }
        setModelOptions(opts.filter(o => o.hasKey || (o.providerKey === s.provider && o.modelId === s.model)));
        const current = opts.find(o => o.providerKey === s.provider && o.modelId === s.model);
        setSelectedLabel(current?.label || s.model);
      }).catch(() => {
        setModelOptions(opts.filter(o => o.hasKey || (o.providerKey === s.provider && o.modelId === s.model)));
        const current = opts.find(o => o.providerKey === s.provider && o.modelId === s.model);
        setSelectedLabel(current?.label || s.model);
      });
      selectedProviderRef.current = s.provider;
      selectedModelRef.current = s.model;
      const hasKey = s.provider.startsWith('cloud:') || s.provider.startsWith('custom:') || s.provider === 'custom' ? true : !!s.api_keys_set[s.provider];
      setModelReady(hasKey);
    }).catch(() => setModelReady(false));
  }, []);

  useEffect(() => { loadModels(); }, [loadModels]);

  useEffect(() => {
    const onModelsUpdated = () => loadModels();
    window.addEventListener('models-updated', onModelsUpdated);
    return () => window.removeEventListener('models-updated', onModelsUpdated);
  }, [loadModels]);

  const handleModelSelect = async (opt: ModelOption) => {
    try {
      await agentApi.updateSettings({ provider: opt.providerKey, model: opt.modelId });
      selectedProviderRef.current = opt.providerKey;
      selectedModelRef.current = opt.modelId;
      setSelectedLabel(opt.label);
      setModelReady(opt.hasKey);
      setModelDropdownOpen(false);
    } catch { /* */ }
  };

  const [splitRatio, setSplitRatio] = useState(DEFAULT_RATIO);
  const [dragging, setDragging] = useState(false);
  const [chatCollapsed, setChatCollapsed] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const chatPanelRef = useRef<ChatPanelHandle>(null);
  const browserPreviewRef = useRef<BrowserPreviewHandle>(null);

  // ── 后台上传任务（关闭弹窗不影响进度）──
  const [uploadTasks, setUploadTasks] = useState<UploadTask[]>([]);
  const uploadIdRef = useRef(0);
  const abortControllersRef = useRef<Map<number, AbortController>>(new Map());

  const updateTask = useCallback((id: number, patch: Partial<UploadTask>) => {
    setUploadTasks(prev => prev.map(t => (t.id === id ? { ...t, ...patch } : t)));
  }, []);

  const removeTask = useCallback((id: number) => {
    setUploadTasks(prev => prev.filter(t => t.id !== id));
  }, []);

  const runUpload = useCallback(async (jobId: number, file: File, id: number) => {
    const controller = new AbortController();
    abortControllersRef.current.set(id, controller);
    updateTask(id, { status: 'uploading', message: undefined, retryFile: file, jobId });
    try {
      await agentApi.uploadAndGenerate(jobId, file, undefined, controller.signal);
      updateTask(id, { status: 'done' });
      setResumeTick(t => t + 1);
      setTimeout(() => setUploadTasks(prev => prev.filter(t => t.id !== id)), 3000);
    } catch (e: any) {
      if (controller.signal.aborted || e?.name === 'AbortError') {
        removeTask(id);
        return;
      }
      updateTask(id, { status: 'error', message: e.message || '上传生成简历失败' });
    } finally {
      abortControllersRef.current.delete(id);
    }
  }, [updateTask, removeTask]);

  const startBgUpload = useCallback((jobId: number, file: File) => {
    const id = ++uploadIdRef.current;
    setUploadTasks(prev => [...prev, { id, filename: file.name, status: 'uploading', mode: 'modal', retryFile: file, jobId }]);
    runUpload(jobId, file, id);
  }, [runUpload]);

  const retryUpload = useCallback((id: number) => {
    const task = uploadTasks.find(t => t.id === id);
    if (!task?.retryFile || !task.jobId) return;
    runUpload(task.jobId, task.retryFile, id);
  }, [uploadTasks, runUpload]);

  const abortUpload = useCallback((id: number) => {
    abortControllersRef.current.get(id)?.abort();
    removeTask(id);
  }, [removeTask]);

  const abortAllModal = useCallback(() => {
    setUploadTasks(prev => {
      prev.filter(t => t.mode === 'modal').forEach(t => {
        abortControllersRef.current.get(t.id)?.abort();
      });
      return prev.filter(t => t.mode !== 'modal');
    });
  }, []);

  const toBackgroundAll = useCallback(() => {
    setUploadTasks(prev => prev.map(t => (t.mode === 'modal' ? { ...t, mode: 'toast' } : t)));
  }, []);

  useEffect(() => {
    if (resume?.rendered_html) {
      setSourceHtml(resume.rendered_html);
    } else {
      setSourceHtml('');
    }
  }, [resume?.id]);

  const handleResumeSelect = (r: Resume | null) => {
    if (!r) { setResume(null); setSourceHtml(''); return; }
    setResumeModalOpen(false);
    setResume(r);
    if (r.rendered_html) {
      setSourceHtml(r.rendered_html);
    } else {
      setSourceHtml('');
    }
  };

  const handleResumeSaved = (r: Resume) => {
    setResume(r);
    setResumeTick(t => t + 1);
    if (r.rendered_html) {
      setSourceHtml(r.rendered_html);
    } else {
      setSourceHtml('');
    }
  };

  const runRestyle = useCallback(async (resumeId: number, params: RestyleParams) => {
    restyleAbortRef.current = new AbortController();
    restyleParamsRef.current = params;
    restyleResumeIdRef.current = resumeId;
    setRestyleProgress({ status: 'running' });

    try {
      let finalResumeId: number | null = null;
      for await (const chunk of agentApi.restyleResumeStream(
        resumeId,
        params.style,
        params.accent,
        params.description,
        params.avatarBase64 || undefined,
        params.refImageBase64 || undefined,
      )) {
        if (chunk.type === 'done' && chunk.resume_id) {
          finalResumeId = chunk.resume_id;
        } else if (chunk.type === 'error' && chunk.content) {
          setRestyleProgress({ status: 'error', error: chunk.content });
          return;
        }
      }

      if (finalResumeId) {
        const updated = await agentApi.getResume(finalResumeId);
        setResume(updated);
        setResumeTick(t => t + 1);
        setSourceHtml(updated.rendered_html || '');
        setRestyleProgress({ status: 'done' });
        setTimeout(() => setRestyleProgress(null), 4000);
      } else {
        setRestyleProgress({ status: 'error', error: '重新排版未返回有效结果，请重试' });
      }
    } catch (e: any) {
      if (restyleAbortRef.current?.signal.aborted) return;
      let msg = e.message || '重新排版失败';
      try {
        const parsed = JSON.parse(msg);
        if (parsed.detail) msg = parsed.detail;
      } catch { /* keep */ }
      setRestyleProgress({ status: 'error', error: msg });
    }
  }, []);

  const handleRestyleConfirm = useCallback((params: RestyleParams) => {
    if (!resume) return;
    setRestyleModalOpen(false);
    runRestyle(resume.id, params);
  }, [resume, runRestyle]);

  const handleRestyleRetry = useCallback(() => {
    const params = restyleParamsRef.current;
    const resumeId = restyleResumeIdRef.current;
    if (!params || !resumeId) return;
    runRestyle(resumeId, params);
  }, [runRestyle]);

  const handleRestyleDismiss = useCallback(() => {
    setRestyleProgress(null);
  }, []);

  const handleSourceHtmlChange = (html: string) => {
    setSourceHtml(html);
  };

  const handleInsertTag = useCallback((tagName: string, sectionId?: string, textContent?: string) => {
    chatPanelRef.current?.insertDomTag(tagName, sectionId, textContent);
  }, []);

  const handleMouseDown = useCallback((e: React.MouseEvent) => {
    if (chatCollapsed) return;
    e.preventDefault();
    setDragging(true);
  }, [chatCollapsed]);

  useEffect(() => {
    if (!dragging) return;
    const handleMouseMove = (e: MouseEvent) => {
      if (!containerRef.current) return;
      const rect = containerRef.current.getBoundingClientRect();
      const ratio = (e.clientX - rect.left) / rect.width;
      setSplitRatio(Math.min(MAX_RATIO, Math.max(MIN_RATIO, ratio)));
    };
    const handleMouseUp = () => {
      setDragging(false);
    };
    document.addEventListener('mousemove', handleMouseMove);
    document.addEventListener('mouseup', handleMouseUp);
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    return () => {
      document.removeEventListener('mousemove', handleMouseMove);
      document.removeEventListener('mouseup', handleMouseUp);
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
    };
  }, [dragging]);

  return (
    <div className="h-full flex flex-col overflow-hidden">
      <div className="shrink-0 card relative z-30 mx-5 mt-5 mb-3 p-4">
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-3.5">
            <div className="p-3 rounded-xl bg-purple-500 text-white shadow-lg shadow-purple-500/25 shrink-0">
              <FileText size={22} />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-xl font-bold tracking-tight text-slate-100">简历优化 Agent</h1>
                <span className="badge-new">AI修改</span>
              </div>
              <p className="text-sm text-slate-500 mt-0.5">AI一键生成简历 → 智能修改 → 导出</p>
              <p className="text-[11px] text-amber-600 dark:text-amber-400/80 mt-0.5">
                提示：生成/修改简历时，你的简历与岗位内容会发送给当前所选的 AI 模型服务商处理。
              </p>
            </div>
          </div>
        </div>
        <div className="flex items-center gap-3 flex-wrap pt-3 border-t border-slate-800">
          <button
            onClick={() => setJobModalOpen(true)}
            className="flex items-center gap-2 px-3 py-1.5 rounded-lg border border-slate-700/40 bg-surface-800/40 hover:bg-surface-700/40 transition-colors text-sm"
          >
            <Briefcase size={14} className="text-accent-purple" />
            <span className="text-slate-300">岗位：</span>
            <span className="text-accent-blue font-medium truncate max-w-[200px]">{job?.title || '未选择'}</span>
          </button>
          <button
            onClick={() => setResumeModalOpen(true)}
            className="flex items-center gap-2 px-3 py-1.5 rounded-lg border border-slate-700/40 bg-surface-800/40 hover:bg-surface-700/40 transition-colors text-sm"
          >
            <FileText size={14} className="text-accent-blue" />
            <span className="text-slate-300">简历：</span>
            <span className="text-accent-blue font-medium truncate max-w-[200px]">{resume?.title || '未选择'}</span>
          </button>
          <button
            onClick={() => setGeneratePanelOpen(p => !p)}
            className={`flex items-center gap-2 px-3 py-1.5 rounded-lg border transition-colors text-sm ${
              generatePanelOpen
                ? 'border-accent-purple/40 bg-accent-purple/10 text-accent-purple'
                : 'border-slate-700/40 bg-surface-800/40 hover:bg-surface-700/40 text-slate-300'
            }`}
          >
            <Sparkles size={14} className="text-accent-purple" />
            AI 生成简历
          </button>
          {/* 模型选择 */}
          <div className="relative">
            <button
              onClick={() => setModelDropdownOpen(v => !v)}
              className={clsx(
                'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm transition-colors border',
                modelReady === false
                  ? 'bg-red-500/10 text-red-400 border-red-500/30'
                  : 'bg-surface-800/40 text-slate-300 border-slate-700/40 hover:bg-surface-700/40',
              )}
            >
              <Cpu size={14} className="shrink-0" />
              <span className="max-w-[180px] truncate">{selectedLabel || '选择模型'}</span>
              {modelReady === false && <span className="text-[10px] shrink-0">(未配置Key)</span>}
              <ChevronDown size={12} className="shrink-0" />
            </button>
            {modelDropdownOpen && (
              <>
                <div className="fixed inset-0 z-40" onClick={() => setModelDropdownOpen(false)} />
                <div className="absolute left-0 top-full mt-1 w-72 max-h-96 overflow-y-auto scrollbar-thin bg-surface-800 border border-slate-700/60 rounded-xl shadow-2xl z-50 animate-fade-in">
                  <div className="p-2 border-b border-slate-700/30">
                    <p className="text-xs text-slate-400 px-2 py-1">选择 AI 模型（切换后自动保存）</p>
                  </div>
                  <div className="p-1.5 space-y-0.5">
                    {Object.entries(
                      modelOptions.reduce((acc, opt) => {
                        const providerName = opt.label.split(' · ')[0];
                        if (!acc[providerName]) acc[providerName] = [];
                        acc[providerName].push(opt);
                        return acc;
                      }, {} as Record<string, ModelOption[]>)
                    ).map(([providerName, opts]) => (
                      <div key={providerName}>
                        <div className={`px-2 py-1.5 text-[11px] font-medium uppercase tracking-wider ${providerName === '官方' ? 'text-emerald-400/80' : 'text-slate-500'}`}>
                          {providerName === '官方' ? '🛡 官方模型（云端代理）' : providerName}
                        </div>
                        {opts.map(opt => {
                          const isActive = selectedProviderRef.current === opt.providerKey && selectedModelRef.current === opt.modelId;
                          return (
                            <button
                              key={`${opt.providerKey}-${opt.modelId}`}
                              onClick={() => handleModelSelect(opt)}
                              className={clsx(
                                'w-full text-left px-3 py-1.5 rounded-md text-xs flex items-center gap-1.5 transition-colors',
                                opt.providerKey.startsWith('cloud:') && isActive ? 'bg-emerald-500/15 text-emerald-400' :
                                isActive ? 'bg-accent-blue/15 text-accent-blue' : 'text-slate-300 hover:bg-surface-700/40',
                              )}
                            >
                              {isActive && <Check size={11} className="shrink-0" />}
                              <span className={clsx('truncate', isActive ? '' : 'ml-3.5')}>{opt.label.split(' · ').slice(1).join(' · ') || opt.label}</span>
                              {!opt.hasKey && <span className="text-[9px] text-slate-600 shrink-0 ml-auto">未配置</span>}
                            </button>
                          );
                        })}
                      </div>
                    ))}
                    {modelOptions.length === 0 && (
                      <p className="text-xs text-slate-500 px-2.5 py-2">暂无可用模型，请先配置API Key</p>
                    )}
                  </div>
                  <div className="p-2 border-t border-slate-700/30">
                    <button
                      onClick={() => { setModelDropdownOpen(false); window.dispatchEvent(new CustomEvent('navigate-model-management')); }}
                      className="w-full flex items-center gap-1.5 px-2 py-1.5 text-xs text-slate-400 hover:text-slate-200 hover:bg-surface-700/40 rounded-md transition-colors"
                    >
                      <Settings size={11} />
                      前往模型管理（配置Key、添加模型）
                    </button>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      </div>

      <JobPanel open={jobModalOpen} onClose={() => setJobModalOpen(false)} selectedJob={job} onSelect={(j) => { setJob(j); setResume(null); }} />
      <ResumePanel open={resumeModalOpen} onClose={() => setResumeModalOpen(false)} job={job} selectedResume={resume} onSelect={handleResumeSelect} onGenerate={() => setResumeTick(t => t + 1)} refreshTick={resumeTick} autoClose={false} onBgUpload={job ? (file) => startBgUpload(job.id, file) : undefined} />

      {/* 上传进度：居中弹窗模式（后台继续 / 关闭中断） */}
      {uploadTasks.some(t => t.mode === 'modal') && (
        <div className="fixed inset-0 z-[80] flex items-center justify-center">
          <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={abortAllModal} />
          <div className="relative bg-surface-800 border border-slate-700/60 rounded-xl shadow-2xl w-[420px] max-w-[92vw] animate-fade-in">
            <div className="px-5 py-3 border-b border-slate-700/30 flex items-center gap-2">
              <Loader2 size={14} className="animate-spin text-accent-blue" />
              <span className="text-sm font-semibold text-slate-200">AI 识别简历</span>
            </div>
            <div className="px-5 py-4 space-y-2 max-h-[40vh] overflow-y-auto scrollbar-thin">
              {uploadTasks.filter(t => t.mode === 'modal').map(task => (
                <div key={task.id} className="flex items-center gap-2 px-3 py-2 rounded-lg bg-surface-900/50 border border-slate-700/40">
                  {task.status === 'uploading' && <Loader2 size={13} className="animate-spin text-accent-blue shrink-0" />}
                  {task.status === 'error' && <AlertTriangle size={13} className="text-red-400 shrink-0" />}
                  {task.status === 'done' && <Check size={13} className="text-emerald-400 shrink-0" />}
                  <div className="flex-1 min-w-0">
                    <p className="text-xs font-medium text-slate-200 truncate">{task.filename}</p>
                    <p className={`text-[11px] mt-0.5 ${
                      task.status === 'error' ? 'text-red-300/90' : task.status === 'done' ? 'text-emerald-300/90' : 'text-slate-400'
                    }`}>
                      {task.status === 'uploading' && '正在上传并 AI 识别简历…'}
                      {task.status === 'done' && '生成完成'}
                      {task.status === 'error' && (task.message || '上传失败')}
                    </p>
                  </div>
                </div>
              ))}
            </div>
            <div className="px-5 py-3 border-t border-slate-700/30 flex gap-2 justify-end">
              <button
                onClick={abortAllModal}
                className="px-3 py-1.5 text-xs rounded-lg bg-surface-700/50 text-slate-400 hover:text-red-400 hover:bg-red-500/10 transition-colors"
              >
                关闭并中断
              </button>
              <button
                onClick={toBackgroundAll}
                className="px-3 py-1.5 text-xs rounded-lg bg-accent-blue/20 text-accent-blue hover:bg-accent-blue/30 transition-colors"
              >
                后台继续
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 后台上传 Toast（点「后台继续」后显示，关闭仅隐藏通知，上传继续） */}
      {uploadTasks.some(t => t.mode === 'toast') && (
        <div className="fixed bottom-5 right-5 z-[70] flex flex-col gap-2 w-80 max-w-[calc(100vw-40px)]">
          {uploadTasks.filter(t => t.mode === 'toast').map(task => (
            <div
              key={task.id}
              className={`rounded-lg border px-3 py-2.5 shadow-2xl bg-surface-800/95 backdrop-blur animate-fade-in flex items-start gap-2 ${
                task.status === 'error'
                  ? 'border-red-500/30'
                  : task.status === 'done'
                    ? 'border-emerald-500/30'
                    : 'border-accent-blue/30'
              }`}
            >
              {task.status === 'uploading' && <Loader2 size={15} className="animate-spin text-accent-blue shrink-0 mt-0.5" />}
              {task.status === 'error' && <AlertTriangle size={15} className="text-red-400 shrink-0 mt-0.5" />}
              {task.status === 'done' && <Check size={15} className="text-emerald-400 shrink-0 mt-0.5" />}
              <div className="flex-1 min-w-0">
                <p className="text-xs font-medium text-slate-200 truncate">{task.filename}</p>
                <p className={`text-[11px] mt-0.5 ${
                  task.status === 'error' ? 'text-red-300/90' : task.status === 'done' ? 'text-emerald-300/90' : 'text-slate-400'
                }`}>
                  {task.status === 'uploading' && 'AI 识别简历中，可继续其他操作…'}
                  {task.status === 'done' && '生成完成，已加入简历库'}
                  {task.status === 'error' && (task.message || '上传失败')}
                </p>
              </div>
              {task.status === 'error' && (
                <button onClick={() => retryUpload(task.id)} className="text-red-400 hover:text-red-300 shrink-0" title="重试">
                  <RotateCw size={13} />
                </button>
              )}
              <button onClick={() => removeTask(task.id)} className="text-slate-500 hover:text-slate-300 shrink-0">
                <X size={13} />
              </button>
            </div>
          ))}
        </div>
      )}

      <div ref={containerRef} className="flex-1 flex min-h-0 overflow-hidden">
        {!chatCollapsed && (
          <div style={{ width: `${splitRatio * 100}%` }} className="min-w-[280px] flex flex-col overflow-hidden">
            <ChatPanel
              ref={chatPanelRef}
              job={job}
              resume={resume}
              onResumeSaved={handleResumeSaved}
              sourceHtml={sourceHtml}
              onSourceHtmlChange={handleSourceHtmlChange}
            />
          </div>
        )}

        {!chatCollapsed && (
          <div
            onMouseDown={handleMouseDown}
            className={`split-handle shrink-0 ${dragging ? 'split-handle-active' : ''}`}
          />
        )}

        <div className="flex-1 min-w-[300px] min-h-0 flex flex-col overflow-hidden relative z-0">
          <BrowserPreview
            ref={browserPreviewRef}
            resume={resume}
            job={job}
            onSaved={handleResumeSaved}
            onInsertTag={handleInsertTag}
            sourceHtml={sourceHtml}
            onSourceHtmlChange={handleSourceHtmlChange}
            onRestyle={() => setRestyleModalOpen(true)}
            sidebarCollapsed={chatCollapsed}
            onToggleSidebar={() => setChatCollapsed(c => !c)}

          />
          <GenerateResumeInline
            job={job}
            onGenerated={(r) => {
              setResume(r);
              setResumeTick(t => t + 1);
              if (r.rendered_html) setSourceHtml(r.rendered_html);
              setGeneratePanelOpen(false);
            }}
            visible={generatePanelOpen}
            onClose={() => setGeneratePanelOpen(false)}
          />
        </div>
      </div>

      <RestyleResumeModal
        open={restyleModalOpen}
        onClose={() => setRestyleModalOpen(false)}
        resume={resume}
        job={job}
        onConfirm={handleRestyleConfirm}
      />

      {restyleProgress && (
        <RestyleProgressDialog
          state={restyleProgress}
          onDismiss={handleRestyleDismiss}
          onRetry={restyleProgress.status === 'error' ? handleRestyleRetry : undefined}
        />
      )}
    </div>
  );
}
