import { useEffect, useRef, useState } from 'react';
import {
  X, Plus, Save, Trash2, Settings, ChevronDown, ChevronUp, Check, Cpu,
  Image as ImageIcon, User, RefreshCw, FileText, LogIn, Layers, ArrowUpDown,
} from 'lucide-react';
import {
  api, platformApi,
  type AIConfig, type ExecMode, type JobFilter, type PlatformAccountStatus,
  type PlatformKey, type PlatformTarget, type ResumeItem, type SubTask,
  type TaskCreatePayload, type TaskInfo,
} from '../../api/client';
import { agentApi, type SettingsInfo, type CustomModel } from '../../api/agentApi';
import { authApi } from '../../api/authApi';
import { CITY_OPTIONS } from '../../constants/cities';
import {
  COMMON_CITY_OPTIONS, PLATFORM_META, PLATFORM_ORDER, normalizePlatformKey, platformBadgeClass,
} from '../../constants/platforms';
import { PersonalInfoModal, buildPersonalInfoText } from './PersonalInfoModal';
import clsx from 'clsx';

interface Props {
  open: boolean;
  onClose: () => void;
  onCreated: (taskId: string) => Promise<void> | void;
  editing?: TaskInfo | null;
}

const SALARY_OPTIONS = [
  { v: '', label: '不限' },
  { v: '402', label: '3K 以下' },
  { v: '403', label: '3-5K' },
  { v: '404', label: '5-10K' },
  { v: '405', label: '10-20K' },
  { v: '406', label: '20-50K' },
  { v: '407', label: '50K 以上' },
];
const EXP_OPTIONS = [
  { v: '', label: '不限' },
  { v: '102', label: '在校生' },
  { v: '108', label: '应届' },
  { v: '101', label: '经验不限' },
  { v: '103', label: '1 年以内' },
  { v: '104', label: '1-3 年' },
  { v: '105', label: '3-5 年' },
  { v: '106', label: '5-10 年' },
  { v: '107', label: '10 年以上' },
];
const DEGREE_OPTIONS = [
  { v: '', label: '不限' },
  { v: '209', label: '初中及以下' },
  { v: '208', label: '中专/中技' },
  { v: '206', label: '高中' },
  { v: '202', label: '大专' },
  { v: '203', label: '本科' },
  { v: '204', label: '硕士' },
  { v: '205', label: '博士' },
];
const SCALE_OPTIONS = [
  { v: '', label: '不限' },
  { v: '301', label: '0-20 人' },
  { v: '302', label: '20-99 人' },
  { v: '303', label: '100-499 人' },
  { v: '304', label: '500-999 人' },
  { v: '305', label: '1000-9999 人' },
  { v: '306', label: '10000+ 人' },
];

interface ProviderConfig {
  name: string; name_cn: string; type: string; base_url?: string; env_key: string;
  models: { id: string; name: string; multimodal?: boolean }[]; default_model: string;
}
interface ModelOption { providerKey: string; modelId: string; label: string; hasKey: boolean; }

interface SubFormState {
  keyword: string;
  /** 统一中文城市名（空=全国），后端各平台自动映射编码 */
  city: string;
  salary: string;
  experience: string;
  degree: string;
  scale: string;
  exclude: string;
  filterDeadHr: boolean;
  minSalary: string;
  limit: number;
}

interface PlatformFormState {
  dailyLimit: number;
  subs: SubFormState[];
  resumeName: string;
  greetImage: string | null;
  greetings: string;
  aiEnabled: boolean;
  aiMatchEnabled: boolean;
  aiProvider: string;
  aiModel: string;
  aiResume: string;
  aiExpectJd: string;
}

const newSub = (limit = 10): SubFormState => ({
  keyword: '', city: '', salary: '', experience: '', degree: '', scale: '',
  exclude: '', filterDeadHr: false, minSalary: '', limit,
});

const newPlatformForm = (p: PlatformKey): PlatformFormState => ({
  dailyLimit: PLATFORM_META[p].defaultDailyLimit,
  subs: [newSub(Math.min(20, PLATFORM_META[p].defaultDailyLimit))],
  resumeName: '',
  greetImage: null,
  greetings: '',
  aiEnabled: false,
  aiMatchEnabled: false,
  aiProvider: 'deepseek',
  aiModel: '',
  aiResume: '',
  aiExpectJd: '',
});

const defaultForms = (): Record<PlatformKey, PlatformFormState> => ({
  boss: newPlatformForm('boss'),
  zhilian: newPlatformForm('zhilian'),
  job51: newPlatformForm('job51'),
  liepin: newPlatformForm('liepin'),
});

function filterToSubForm(f: JobFilter, limit: number): SubFormState {
  const raw = f.city_boss || f.city || f.city_zhilian || '';
  const city = raw
    ? (/^\d{6,}$/.test(raw) ? (CITY_OPTIONS.find((o) => o.v === raw)?.label || '') : raw)
    : '';
  return {
    keyword: f.keyword || '',
    city,
    salary: f.salary || '',
    experience: f.experience || '',
    degree: f.degree || '',
    scale: f.scale || '',
    exclude: (f.exclude_keywords || []).join(', '),
    filterDeadHr: !!f.filter_dead_hr,
    minSalary: f.min_salary_k != null ? String(f.min_salary_k) : '',
    limit: limit || 10,
  };
}

export function NewTaskModal({ open, onClose, onCreated, editing }: Props) {
  const [name, setName] = useState('');
  const [execMode, setExecMode] = useState<ExecMode>('parallel');
  const [selected, setSelected] = useState<PlatformKey[]>(['boss']);
  const [forms, setForms] = useState<Record<PlatformKey, PlatformFormState>>(defaultForms);
  const [expanded, setExpanded] = useState<Record<PlatformKey, boolean>>({
    boss: true, zhilian: true, job51: true, liepin: true,
  });
  const [interval, setIntervalSec] = useState(5);
  const [clickDelay, setClickDelay] = useState(5);

  const [resumesByP, setResumesByP] = useState<Record<string, ResumeItem[]>>({});
  const [resumeHintByP, setResumeHintByP] = useState<Record<string, string>>({});
  const [resumeFetchedAtByP, setResumeFetchedAtByP] = useState<Record<string, string | null>>({});
  const [resumeLoadingP, setResumeLoadingP] = useState<Record<string, boolean>>({});
  const [loginStatusByP, setLoginStatusByP] = useState<Partial<Record<PlatformKey, PlatformAccountStatus>>>({});
  const [loginStartingP, setLoginStartingP] = useState<Partial<Record<PlatformKey, boolean>>>({});

  const [imageUploading, setImageUploading] = useState(false);
  const [imageError, setImageError] = useState<string | null>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);

  const [, setAiSettings] = useState<SettingsInfo | null>(null);
  const [modelOptions, setModelOptions] = useState<ModelOption[]>([]);
  const [modelDropdownOpen, setModelDropdownOpen] = useState(false);
  const modelDropdownRef = useRef<HTMLDivElement>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [personalInfoOpen, setPersonalInfoOpen] = useState(false);

  const reset = () => {
    setName('');
    setExecMode('parallel');
    setSelected(['boss']);
    setForms(defaultForms());
    setExpanded({ boss: true, zhilian: true, job51: true, liepin: true });
    setIntervalSec(5);
    setClickDelay(5);
    setImageUploading(false);
    setImageError(null);
    setSubmitting(false);
    setError(null);
    setPersonalInfoOpen(false);
  };

  const loadFromTask = (t: TaskInfo) => {
    const next = defaultForms();
    let sel: PlatformKey[] = [];
    const applyTarget = (p: PlatformKey, target: Partial<PlatformTarget>) => {
      const base = newPlatformForm(p);
      const list = (target.sub_tasks && target.sub_tasks.length > 0)
        ? target.sub_tasks
        : (t.sub_tasks && t.sub_tasks.length > 0 ? t.sub_tasks : []);
      next[p] = {
        ...base,
        dailyLimit: target.daily_limit || base.dailyLimit,
        subs: list.length > 0 ? list.map((s) => filterToSubForm(s.filter, s.limit)) : base.subs,
        resumeName: target.resume_name ?? (p === t.platform ? (t.resume_name || '') : ''),
        greetImage: p === 'boss' ? (target.greet_image ?? (t.greet_image || null)) : null,
        greetings: p === 'boss'
          ? ((target.greetings && target.greetings.length > 0) ? target.greetings : (t.greetings || [])).join('\n')
          : '',
        aiEnabled: (target.ai_config ?? (p === 'boss' ? t.ai_config : null))?.enabled ?? false,
        aiMatchEnabled: (target.ai_config ?? (p === 'boss' ? t.ai_config : null))?.match_enabled ?? false,
        aiProvider: (target.ai_config ?? (p === 'boss' ? t.ai_config : null))?.provider || 'deepseek',
        aiModel: (target.ai_config ?? (p === 'boss' ? t.ai_config : null))?.model || '',
        aiResume: (target.ai_config ?? (p === 'boss' ? t.ai_config : null))?.resume || '',
        aiExpectJd: (target.ai_config ?? (p === 'boss' ? t.ai_config : null))?.expect_jd || '',
      };
    };

    if (t.platforms && t.platforms.length > 0) {
      for (const target of t.platforms) {
        const p = normalizePlatformKey(target.platform);
        applyTarget(p, target);
        if (target.enabled !== false) sel.push(p);
      }
      sel = PLATFORM_ORDER.filter((p) => sel.includes(p));
      if (sel.length === 0) sel = ['boss'];
    } else {
      const p = normalizePlatformKey(t.platform);
      applyTarget(p, { sub_tasks: t.sub_tasks, daily_limit: t.daily_limit });
      sel = [p];
    }
    setForms(next);
    setSelected(sel);
    setName(t.name);
    setExecMode(t.exec_mode || 'parallel');
    setIntervalSec(t.interval_seconds || 5);
    setClickDelay(t.click_delay_seconds ?? 5);
    setImageUploading(false);
    setImageError(null);
    setSubmitting(false);
    setError(null);
    setPersonalInfoOpen(false);
  };

  useEffect(() => {
    if (!open) { reset(); return; }
    if (editing) loadFromTask(editing); else reset();
  }, [open, editing]);

  // 弹窗打开期间：读取各平台简历缓存 + 轮询平台登录态
  useEffect(() => {
    if (!open) return;
    let alive = true;
    for (const p of PLATFORM_ORDER) {
      if (PLATFORM_META[p].supportsResumeSelect) {
        platformApi.resumes(p).then((r) => {
          if (!alive) return;
          setResumesByP((prev) => ({ ...prev, [p]: r.items || [] }));
          setResumeHintByP((prev) => ({ ...prev, [p]: r.hint || '' }));
          setResumeFetchedAtByP((prev) => ({ ...prev, [p]: r.fetched_at || null }));
        }).catch(() => {});
      }
    }
    const refreshStatus = () => {
      for (const p of PLATFORM_ORDER) {
        platformApi.status(p).then((s) => {
          if (alive) setLoginStatusByP((prev) => ({ ...prev, [p]: s }));
        }).catch(() => {});
      }
    };
    refreshStatus();
    const timer = window.setInterval(refreshStatus, 5000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [open]);

  // BOSS AI 开关打开时加载可用模型列表
  useEffect(() => {
    if (!open || (!forms.boss.aiEnabled && !forms.boss.aiMatchEnabled)) return;    agentApi.getSettings().then((s) => {
      setAiSettings(s);
      const providers = s.providers as Record<string, ProviderConfig>;
      const customModels: CustomModel[] = s.custom_models || [];
      const opts: ModelOption[] = [];
      for (const [key, pconfig] of Object.entries(providers)) {
        const hasKey = !!s.api_keys_set[key];
        for (const m of pconfig.models || []) {
          opts.push({ providerKey: key, modelId: m.id, label: `${pconfig.name_cn} · ${m.name}`, hasKey });
        }
      }
      for (const cm of customModels) {
        opts.push({
          providerKey: `custom:${cm.id}`, modelId: cm.model_id,
          label: `自定义 · ${cm.display_name || cm.model_id}`, hasKey: true,
        });
      }
      authApi.cloudModels().then((templates) => {
        for (const tpl of templates) {
          opts.push({
            providerKey: `cloud:${tpl.id}`, modelId: tpl.model_id,
            label: `官方 · ${tpl.display_name || tpl.model_id}`, hasKey: true,
          });
        }
        setModelOptions(opts.filter((o) => o.hasKey));
      }).catch(() => setModelOptions(opts.filter((o) => o.hasKey)));
    }).catch(() => {});
  }, [open, forms.boss.aiEnabled, forms.boss.aiMatchEnabled]);

  // 模型下拉打开时：点击菜单外部关闭。用 document 监听而非全屏透明遮罩，
  // 避免遮罩吃掉第一次点击导致输入框无法聚焦
  useEffect(() => {
    if (!modelDropdownOpen) return;
    const onDocMouseDown = (e: MouseEvent) => {
      if (modelDropdownRef.current && !modelDropdownRef.current.contains(e.target as Node)) {
        setModelDropdownOpen(false);
      }
    };
    document.addEventListener('mousedown', onDocMouseDown);
    return () => document.removeEventListener('mousedown', onDocMouseDown);
  }, [modelDropdownOpen]);

  if (!open) return null;

  const selectedOrdered = execMode === 'serial'
    ? selected // 轮投按用户勾选顺序执行
    : PLATFORM_ORDER.filter((p) => selected.includes(p));

  const togglePlatform = (p: PlatformKey) => {
    setSelected((prev) => {
      if (prev.includes(p)) return prev.filter((x) => x !== p);
      // 新勾选的平台排在后面：串行轮投时即按勾选顺序依次执行
      return [...prev, p];
    });
    setError(null);
  };

  const updatePF = (p: PlatformKey, patch: Partial<PlatformFormState>) => {
    setForms((prev) => ({ ...prev, [p]: { ...prev[p], ...patch } }));
  };
  const updateSub = (p: PlatformKey, idx: number, patch: Partial<SubFormState>) => {
    setForms((prev) => ({
      ...prev,
      [p]: { ...prev[p], subs: prev[p].subs.map((s, i) => (i === idx ? { ...s, ...patch } : s)) },
    }));
  };

  const handleRefreshResumes = async (p: PlatformKey) => {
    setResumeLoadingP((prev) => ({ ...prev, [p]: true }));
    setResumeHintByP((prev) => ({ ...prev, [p]: '' }));
    try {
      const r = await platformApi.refreshResumes(p);
      setResumesByP((prev) => ({ ...prev, [p]: r.items || [] }));
      setResumeFetchedAtByP((prev) => ({ ...prev, [p]: r.fetched_at || null }));
      setResumeHintByP((prev) => ({ ...prev, [p]: r.hint || '' }));
    } catch (e: any) {
      setResumeHintByP((prev) => ({ ...prev, [p]: `同步失败：${e?.message || e}` }));
    } finally {
      setResumeLoadingP((prev) => ({ ...prev, [p]: false }));
    }
  };

  const handleQuickLogin = async (p: PlatformKey) => {
    setLoginStartingP((prev) => ({ ...prev, [p]: true }));
    try {
      await platformApi.login(p);
      const s = await platformApi.status(p);
      setLoginStatusByP((prev) => ({ ...prev, [p]: s }));
    } catch (e: any) {
      setError(`打开 ${PLATFORM_META[p].label} 登录窗口失败：${e?.message || e}`);
    } finally {
      setLoginStartingP((prev) => ({ ...prev, [p]: false }));
    }
  };

  const handleImagePick = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setImageUploading(true);
    setImageError(null);
    try {
      const { filename } = await api.uploadGreetImage(file);
      updatePF('boss', { greetImage: filename });
    } catch (err: any) {
      let msg = err?.message || '上传失败';
      try { msg = JSON.parse(msg).detail || msg; } catch { /* keep */ }
      setImageError(`图片上传失败：${msg}`);
    } finally {
      setImageUploading(false);
    }
  };

  const canSave =
    !!name.trim() &&
    selected.length > 0 &&
    selected.every((p) => forms[p].subs.length > 0 && forms[p].subs.every((s) => s.keyword.trim()));

  const buildPayload = (): TaskCreatePayload => {
    const bossForm = forms.boss;
    const targets: PlatformTarget[] = selectedOrdered.map((p) => {
      const pf = forms[p];
      const meta = PLATFORM_META[p];
      const sub_tasks: SubTask[] = pf.subs.map((s) => ({
        filter: {
          keyword: s.keyword.trim(),
          city: s.city.trim() || undefined,
          salary: meta.bossOnlyFilters ? (s.salary || undefined) : undefined,
          experience: meta.bossOnlyFilters ? (s.experience || undefined) : undefined,
          degree: meta.bossOnlyFilters ? (s.degree || undefined) : undefined,
          scale: meta.bossOnlyFilters ? (s.scale || undefined) : undefined,
          exclude_keywords: s.exclude.split(/[,，\n]/).map((x) => x.trim()).filter(Boolean),
          filter_dead_hr: meta.bossOnlyFilters ? s.filterDeadHr : false,
          min_salary_k: s.minSalary.trim() ? Math.max(0, Math.min(500, Number(s.minSalary))) : null,
        },
        limit: Math.max(1, Math.min(200, Number(s.limit) || 1)),
      }));
      const aiCfg: AIConfig | null = p === 'boss'
        ? {
            enabled: bossForm.aiEnabled,
            match_enabled: bossForm.aiMatchEnabled,
            provider: bossForm.aiProvider,
            api_key: '',
            base_url: '',
            model: bossForm.aiModel.trim(),
            resume: bossForm.aiResume.trim() || buildPersonalInfoText(),
            expect_jd: bossForm.aiExpectJd.trim(),
          }
        : null;
      return {
        platform: p,
        enabled: true,
        daily_limit: Math.max(1, Math.min(2000, Number(pf.dailyLimit) || meta.defaultDailyLimit)),
        sub_tasks,
        resume_name: meta.supportsResumeSelect ? (pf.resumeName.trim() || null) : null,
        greet_image: meta.supportsImageResume ? (pf.greetImage || null) : null,
        greetings: meta.supportsGreeting ? pf.greetings.split('\n').map((x) => x.trim()).filter(Boolean) : [],
        ai_config: aiCfg,
        interval_seconds: Math.max(5, Math.min(600, interval)),
      };
    });
    const first = targets[0];
    return {
      platform: first.platform,
      name: name.trim(),
      sub_tasks: first.sub_tasks,
      greetings: first.greetings || [],
      interval_seconds: Math.max(5, Math.min(600, interval)),
      daily_limit: Math.min(2000, targets.reduce((acc, t) => acc + t.daily_limit, 0)),
      click_delay_seconds: Math.max(0, Math.min(30, clickDelay)),
      ai_config: first.ai_config || null,
      greet_image: first.greet_image || null,
      resume_name: first.resume_name || null,
      platforms: targets,
      exec_mode: execMode,
    };
  };

  const handleSave = async () => {
    if (!canSave) return;
    setSubmitting(true);
    setError(null);
    try {
      const info = editing ? await api.update(editing.id, buildPayload()) : await api.create(buildPayload());
      await onCreated(info.id);
      onClose();
    } catch (e: any) {
      let msg = e?.message || '';
      try { const parsed = JSON.parse(msg.replace(/^\d+\s/, '')); msg = parsed.detail || msg; } catch { /* ignore */ }
      setError(`${editing ? '保存' : '创建'}失败：${msg}`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 backdrop-blur-sm p-4">
      <div className="w-[880px] max-w-full max-h-[92vh] flex flex-col bg-slate-900 border border-slate-700 rounded-2xl shadow-2xl overflow-hidden">
        {/* 头部 */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 shrink-0">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-indigo-500 to-sky-500 text-white flex items-center justify-center shadow-sm">
              <Layers size={19} />
            </div>
            <div>
              <h2 className="font-semibold text-slate-100 text-base">
                {editing ? `编辑投递计划：${editing.name}` : '新建多平台投递计划'}
              </h2>
              <p className="text-xs text-slate-500">可一次勾选多个平台同时投递简历，每个平台可指定不同简历与搜索条件</p>
            </div>
          </div>
          <button onClick={onClose} className="p-1.5 rounded-lg text-slate-400 hover:text-slate-200 hover:bg-slate-800">
            <X size={18} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto scrollbar-thin px-6 py-5 space-y-5">
          {/* 任务名 + 执行方式 */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <Field label="投递计划名称 *">
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="如：Python 后端多平台海投"
                className="input"
              />
            </Field>
            <Field label="多平台执行方式（影响同时打开的浏览器数量）">
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setExecMode('parallel')}
                  className={clsx(
                    'px-3 py-2 rounded-xl border text-xs font-medium transition-all flex items-center justify-center gap-1.5',
                    execMode === 'parallel'
                      ? 'bg-indigo-500/15 border-indigo-500/50 text-indigo-600 dark:text-indigo-300'
                      : 'bg-slate-800/50 border-slate-700 text-slate-500 hover:text-slate-300',
                  )}
                >
                  <Layers size={13} /> 同时并行投递
                </button>
                <button
                  type="button"
                  onClick={() => setExecMode('serial')}
                  className={clsx(
                    'px-3 py-2 rounded-xl border text-xs font-medium transition-all flex items-center justify-center gap-1.5',
                    execMode === 'serial'
                      ? 'bg-teal-500/15 border-teal-500/50 text-teal-600 dark:text-teal-300'
                      : 'bg-slate-800/50 border-slate-700 text-slate-500 hover:text-slate-300',
                  )}
                >
                  <ArrowUpDown size={13} /> 按勾选顺序轮投
                </button>
              </div>
            </Field>
          </div>

          {/* 平台勾选卡片 */}
          <Field label={`选择要投递的平台（已选 ${selected.length} 个）*`}>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-2">
              {PLATFORM_ORDER.map((p) => {
                const meta = PLATFORM_META[p];
                const isSel = selected.includes(p);
          const ls = loginStatusByP[p];
                const logged = !!ls?.has_login;
                const loggingNow = !!ls?.login_running;
                const loginQueued = loggingNow && ls?.login_state?.status === 'queued';
                return (
                  <div
                    key={p}
                    onClick={() => togglePlatform(p)}
                    className={clsx(
                      'rounded-2xl border p-3.5 cursor-pointer transition-all select-none',
                      isSel
                        ? `${meta.accentBorder} bg-slate-800/70 ring-1 ring-indigo-500/20 shadow-sm`
                        : 'border-slate-800 bg-slate-800/25 hover:border-slate-600',
                    )}
                  >
                    <div className="flex items-center justify-between">
                      <div className={clsx('w-9 h-9 rounded-xl bg-gradient-to-br text-white flex items-center justify-center font-bold text-xs shadow-sm', meta.gradient)}>
                        {meta.shortLabel}
                      </div>
                      <span className={clsx(
                        'w-5 h-5 rounded-full border flex items-center justify-center transition-colors',
                        isSel ? 'bg-indigo-500 border-indigo-500 text-white' : 'border-slate-600 bg-transparent',
                      )}>
                        {isSel && <Check size={12} strokeWidth={3} />}
                      </span>
                    </div>
                    <div className="mt-2.5 text-sm font-semibold text-slate-100">{meta.label}</div>
                    <div className="mt-0.5 text-[11px] text-slate-500">{meta.action}{meta.supportsResumeSelect ? '简历' : ''}</div>
                    <div
                      className="mt-2.5 pt-2 border-t border-slate-800 flex items-center justify-between gap-1"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <span className="flex items-center gap-1 text-[10px]">
                        <span className={clsx(
                          'w-1.5 h-1.5 rounded-full',
                          logged ? 'bg-emerald-500' : loggingNow ? 'bg-sky-500 animate-pulse' : 'bg-amber-400',
                        )} />
                        <span className={clsx(logged ? 'text-emerald-600 dark:text-emerald-300' : 'text-slate-500')}>
                          {logged ? '已登录' : loginQueued ? '排队中' : loggingNow ? '登录中' : '未登录'}
                        </span>
                      </span>
                      {!logged && (
                        <button
                          type="button"
                          disabled={loggingNow || loginStartingP[p]}
                          onClick={() => handleQuickLogin(p)}
                          className="text-[10px] px-1.5 py-0.5 rounded-md bg-indigo-500/15 text-indigo-600 dark:text-indigo-300 hover:bg-indigo-500/25 flex items-center gap-0.5 disabled:opacity-50"
                          title="打开登录浏览器扫码，登录一次本平台所有计划通用"
                        >
                          <LogIn size={9} /> 登录
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </Field>

          {selected.length === 0 && (
            <div className="rounded-xl bg-amber-500/10 border border-amber-500/30 px-3.5 py-2.5 text-xs text-amber-600 dark:text-amber-300">
              请至少勾选一个平台。登录态按平台共享，未登录的平台在投递启动时也会打开浏览器引导扫码。
            </div>
          )}

          {/* 各选中平台专属配置卡 */}
          {selectedOrdered.map((p, orderIdx) => {
            const meta = PLATFORM_META[p];
            const pf = forms[p];
            const isOpen = expanded[p];
            const resumes = resumesByP[p] || [];
            return (
              <div key={p} className="rounded-2xl border border-slate-700/80 bg-slate-800/20 overflow-hidden">
                {/* 卡头 */}
                <div
                  className="flex items-center justify-between px-4 py-3 bg-slate-800/40 cursor-pointer"
                  onClick={() => setExpanded((prev) => ({ ...prev, [p]: !prev[p] }))}
                >
                  <div className="flex items-center gap-2.5 flex-wrap">
                    <div className={clsx('w-7 h-7 rounded-lg bg-gradient-to-br text-white flex items-center justify-center font-bold text-[10px]', meta.gradient)}>
                      {meta.shortLabel}
                    </div>
                    <span className="font-semibold text-slate-100 text-sm">{meta.label} 配置</span>
                    <span className={clsx('px-2 py-0.5 rounded-full text-[10px] font-medium', platformBadgeClass(p))}>
                      {meta.action}{meta.supportsResumeSelect ? '简历' : ''}
                    </span>
                    {execMode === 'serial' && (
                      <span className="text-[11px] text-slate-500">第 {orderIdx + 1} 顺位</span>
                    )}
                    <span className="text-[11px] text-slate-400">
                      今日上限 {pf.dailyLimit} · 共 {pf.subs.length} 条搜索条件
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <div className="flex items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
                      <span className="text-xs text-slate-400">今日上限</span>
                      <input
                        type="number" min={1} max={2000} value={pf.dailyLimit}
                        onChange={(e) => updatePF(p, { dailyLimit: Number(e.target.value) })}
                        className="input !w-20 !py-1 !px-2 text-center"
                      />
                    </div>
                    <button type="button" className="p-1 text-slate-400 hover:text-slate-200">
                      {isOpen ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
                    </button>
                  </div>
                </div>

                {isOpen && (
                  <div className="px-4 py-4 space-y-4 border-t border-slate-800">
                    {/* 简历选择（智联 / 51job / 猎聘） */}
                    {meta.supportsResumeSelect && (
                      <div className="rounded-xl border border-slate-700/70 bg-slate-800/30 p-3.5 space-y-2.5">
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          <span className="text-xs font-medium text-slate-200 flex items-center gap-1.5">
                            <FileText size={14} className="text-indigo-500" />
                            投递哪份简历（{meta.label} 账号内简历）
                          </span>
                          <button
                            type="button"
                            onClick={() => handleRefreshResumes(p)}
                            disabled={!!resumeLoadingP[p]}
                            className="text-[11px] px-2.5 py-1 rounded-lg bg-indigo-500/15 text-indigo-600 dark:text-indigo-300 hover:bg-indigo-500/25 flex items-center gap-1 disabled:opacity-50"
                            title="从该平台账号同步在线简历与附件简历名称（需已登录）"
                          >
                            <RefreshCw size={11} className={clsx(resumeLoadingP[p] && 'animate-spin')} />
                            {resumeLoadingP[p] ? '同步中…' : '同步简历列表'}
                          </button>
                        </div>
                        <div className="flex flex-wrap gap-1.5 items-center">
                          <button
                            type="button"
                            onClick={() => updatePF(p, { resumeName: '' })}
                            className={clsx(
                              'text-[11px] px-2.5 py-1 rounded-lg border transition-colors',
                              !pf.resumeName
                                ? 'bg-indigo-500/20 border-indigo-500 text-indigo-600 dark:text-indigo-300 font-medium'
                                : 'bg-slate-800/50 border-slate-700 text-slate-400 hover:text-slate-200',
                            )}
                          >
                            账号默认简历（推荐）
                          </button>
                          {resumes.map((it) => (
                            <button
                              key={`${it.type}-${it.name}`}
                              type="button"
                              onClick={() => updatePF(p, { resumeName: it.name })}
                              title={`${it.type === 'file' ? '附件简历' : '在线简历'}：${it.name}`}
                              className={clsx(
                                'text-[11px] px-2.5 py-1 rounded-lg border transition-colors max-w-[240px] truncate',
                                pf.resumeName === it.name
                                  ? 'bg-indigo-500/20 border-indigo-500 text-indigo-600 dark:text-indigo-300 font-medium'
                                  : 'bg-slate-800/50 border-slate-700 text-slate-300 hover:bg-slate-700/50',
                              )}
                            >
                              {it.type === 'file' ? '附件' : '在线'} · {it.name}
                            </button>
                          ))}
                        </div>
                        <input
                          value={pf.resumeName}
                          onChange={(e) => updatePF(p, { resumeName: e.target.value })}
                          list={`resume-dl-${p}`}
                          placeholder="留空 = 用平台默认简历；也可从上面点选或手动输入简历名称"
                          className="input !text-xs"
                        />
                        <datalist id={`resume-dl-${p}`}>
                          {resumes.map((it) => <option key={`${it.type}-${it.name}`} value={it.name} />)}
                        </datalist>
                        <div className="text-[11px] text-slate-500">
                          {resumeFetchedAtByP[p] ? `最近同步：${resumeFetchedAtByP[p]} · ` : ''}
                          {resumeHintByP[p] || '匹配不到指定简历时会跳过岗位并记日志，绝不拿默认简历顶替。'}
                        </div>
                      </div>
                    )}

                    {/* 搜索子任务 */}
                    <div className="space-y-3">
                      <div className="flex items-center justify-between">
                        <span className="text-xs text-slate-400">搜索条件（按顺序执行，各自独立今日目标）</span>
                        <button
                          type="button"
                          onClick={() => updatePF(p, { subs: [...pf.subs, newSub(pf.dailyLimit)] })}
                          className="pill-btn pill-soft !py-1 !px-2.5 !text-[11px]"
                        >
                          <Plus size={11} /> 添加条件
                        </button>
                      </div>
                      {pf.subs.map((s, idx) => (
                        <div key={idx} className="rounded-xl border border-slate-800 bg-slate-800/30 p-3.5 space-y-3">
                          <div className="flex items-center justify-between">
                            <span className="text-[11px] px-2 py-0.5 rounded-full bg-indigo-500/15 text-indigo-600 dark:text-indigo-300 font-medium">
                              条件 {idx + 1}
                            </span>
                            {pf.subs.length > 1 && (
                              <button
                                type="button"
                                onClick={() => updatePF(p, { subs: pf.subs.filter((_, i) => i !== idx) })}
                                className="text-slate-400 hover:text-red-400"
                                title="删除条件"
                              >
                                <Trash2 size={14} />
                              </button>
                            )}
                          </div>
                          <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
                            <Field label="搜索关键词 *">
                              <input
                                value={s.keyword}
                                onChange={(e) => updateSub(p, idx, { keyword: e.target.value })}
                                placeholder="如：Python 后端 / Java"
                                className="input"
                              />
                            </Field>
                            <Field label="工作城市（四平台通用）">
                              <Select value={s.city} onChange={(v) => updateSub(p, idx, { city: v })} options={COMMON_CITY_OPTIONS} />
                            </Field>
                            {meta.bossOnlyFilters && (
                              <Field label="薪资区间">
                                <Select value={s.salary} onChange={(v) => updateSub(p, idx, { salary: v })} options={SALARY_OPTIONS} />
                              </Field>
                            )}
                            {meta.bossOnlyFilters && (
                              <>
                                <Field label="经验要求">
                                  <Select value={s.experience} onChange={(v) => updateSub(p, idx, { experience: v })} options={EXP_OPTIONS} />
                                </Field>
                                <Field label="学历要求">
                                  <Select value={s.degree} onChange={(v) => updateSub(p, idx, { degree: v })} options={DEGREE_OPTIONS} />
                                </Field>
                                <Field label="公司规模">
                                  <Select value={s.scale} onChange={(v) => updateSub(p, idx, { scale: v })} options={SCALE_OPTIONS} />
                                </Field>
                              </>
                            )}
                            <Field label="最低月薪下限（K）">
                              <input
                                type="number" min={0} max={500} value={s.minSalary}
                                onChange={(e) => updateSub(p, idx, { minSalary: e.target.value })}
                                placeholder="不限，如 15"
                                className="input"
                              />
                            </Field>
                            <Field label="本条件今日次数">
                              <input
                                type="number" min={1} max={200} value={s.limit}
                                onChange={(e) => updateSub(p, idx, { limit: Number(e.target.value) })}
                                className="input"
                              />
                            </Field>
                          </div>
                          <Field label="黑名单关键词（命中跳过，逗号分隔）">
                            <input
                              value={s.exclude}
                              onChange={(e) => updateSub(p, idx, { exclude: e.target.value })}
                              className="input"
                              placeholder="外包, 外派, 实习, 催收"
                            />
                          </Field>
                          {meta.bossOnlyFilters && (
                            <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer select-none">
                              <input
                                type="checkbox" checked={s.filterDeadHr}
                                onChange={(e) => updateSub(p, idx, { filterDeadHr: e.target.checked })}
                                className="accent-indigo-500"
                              />
                              跳过不活跃 HR（半年内/年前活跃等）
                            </label>
                          )}
                        </div>
                      ))}
                    </div>

                    {/* BOSS 专属：招呼语、AI、图片简历 */}
                    {meta.supportsGreeting && (
                      <div className="rounded-xl border border-sky-500/20 bg-sky-500/5 p-3.5 space-y-3">
                        <div className="text-xs font-semibold text-sky-600 dark:text-sky-300">BOSS 专属：招呼语 / AI / 图片简历</div>
                        <Field label="自定义招呼语（每行一条，留空用默认）">
                          <textarea
                            value={pf.greetings}
                            onChange={(e) => updatePF(p, { greetings: e.target.value })}
                            rows={2} className="input"
                            placeholder="您好，我对贵司这个岗位很感兴趣，希望能进一步沟通。"
                          />
                        </Field>
                        <div className="space-y-2">
                          <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                            <input type="checkbox" checked={pf.aiMatchEnabled} onChange={(e) => updatePF(p, { aiMatchEnabled: e.target.checked })} className="accent-emerald-500" />
                            AI 匹配筛选（判断 JD 是否匹配，跳过不匹配岗位，消耗 Token）
                          </label>
                          <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                            <input type="checkbox" checked={pf.aiEnabled} onChange={(e) => updatePF(p, { aiEnabled: e.target.checked })} className="accent-sky-500" />
                            AI 生成招呼语（根据 JD 自动生成个性化文案，消耗 Token）
                          </label>
                        </div>
                        {(pf.aiEnabled || pf.aiMatchEnabled) && (
                          <div className="space-y-3 pt-2 border-t border-slate-700/40">
                            <div className="relative" ref={modelDropdownRef}>
                              <button
                                type="button"
                                onClick={() => setModelDropdownOpen((v) => !v)}
                                className="w-full flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-slate-900 border border-slate-700 text-xs text-slate-200 hover:bg-slate-800"
                              >
                                <span className="flex items-center gap-1.5 truncate">
                                  <Cpu size={13} className="text-slate-400 shrink-0" />
                                  <span className="truncate">
                                    {modelOptions.find((o) => o.providerKey === pf.aiProvider && o.modelId === pf.aiModel)?.label || pf.aiModel || '选择 AI 模型'}
                                  </span>
                                </span>
                                <ChevronDown size={13} className={clsx('text-slate-400 transition-transform', modelDropdownOpen && 'rotate-180')} />
                              </button>
                              {modelDropdownOpen && (
                                <div className="absolute left-0 right-0 top-full mt-1 max-h-56 overflow-y-auto scrollbar-thin bg-slate-900 border border-slate-700 rounded-xl shadow-xl z-50 p-1">
                                    {modelOptions.length > 0 ? modelOptions.map((opt) => (
                                      <button
                                        key={`${opt.providerKey}-${opt.modelId}`}
                                        type="button"
                                        onClick={() => {
                                          updatePF('boss', { aiProvider: opt.providerKey, aiModel: opt.modelId });
                                          setModelDropdownOpen(false);
                                        }}
                                        className="w-full text-left px-2.5 py-1.5 rounded-lg text-xs text-slate-300 hover:bg-indigo-500/15 flex items-center justify-between"
                                      >
                                        <span>{opt.label}</span>
                                        {pf.aiProvider === opt.providerKey && pf.aiModel === opt.modelId && <Check size={12} />}
                                      </button>
                                    )) : <div className="p-3 text-xs text-slate-500 text-center">暂无可用模型，请先配置</div>}
                                    <div className="p-1 border-t border-slate-800 mt-1">
                                      <button
                                        type="button"
                                        onClick={() => { setModelDropdownOpen(false); window.dispatchEvent(new CustomEvent('navigate-model-management')); }}
                                        className="w-full flex items-center gap-1 px-2 py-1.5 text-xs text-slate-400 hover:text-slate-200"
                                      >
                                        <Settings size={11} /> 前往模型管理
                                      </button>
                                    </div>
                                  </div>

                              )}
                            </div>
                            <div className="space-y-1">
                              <div className="flex items-center justify-between">
                                <span className="text-xs text-slate-400">个人简介/技能摘要</span>
                                <button type="button" onClick={() => setPersonalInfoOpen(true)} className="text-xs text-indigo-500 flex items-center gap-1">
                                  <User size={11} /> 填写个人信息
                                </button>
                              </div>
                              <textarea value={pf.aiResume} onChange={(e) => updatePF('boss', { aiResume: e.target.value })} rows={2} className="input" placeholder="如：熟悉 Python/FastAPI/React，有微服务经验" />
                            </div>
                            <Field label="期望岗位描述（选填，AI 据此判断匹配度）">
                              <textarea value={pf.aiExpectJd} onChange={(e) => updatePF('boss', { aiExpectJd: e.target.value })} rows={3} className="input" placeholder="如：AI 应用开发工程师，负责 RAG/Agent 系统，不含纯内容创作岗" />
                            </Field>
                          </div>
                        )}
                        <div className="pt-2 border-t border-slate-700/40 flex items-center gap-3">
                          <input ref={imageInputRef} type="file" accept="image/*" className="hidden" onChange={handleImagePick} />
                          {pf.greetImage ? (
                            <>
                              <img src={api.greetImagePreviewUrl(pf.greetImage)} alt="图片简历" className="w-14 h-14 rounded-lg object-cover border border-slate-600" />
                              <div className="flex flex-col gap-1">
                                <span className="text-xs text-slate-400 max-w-[260px] truncate">已选图片简历：{pf.greetImage}</span>
                                <div className="flex gap-2">
                                  <button type="button" onClick={() => imageInputRef.current?.click()} className="text-xs px-2 py-1 rounded-lg bg-slate-800 text-slate-200 hover:bg-slate-700">更换</button>
                                  <button type="button" onClick={() => updatePF('boss', { greetImage: null })} className="text-xs px-2 py-1 rounded-lg bg-slate-800 text-red-500 hover:bg-red-500/10">清除</button>
                                </div>
                              </div>
                            </>
                          ) : (
                            <button
                              type="button"
                              onClick={() => imageInputRef.current?.click()}
                              disabled={imageUploading}
                              className="flex items-center gap-2 px-3 py-2 rounded-xl border border-dashed border-slate-600 text-xs text-slate-400 hover:border-sky-500 hover:text-sky-500 transition-colors"
                            >
                              <ImageIcon size={14} /> {imageUploading ? '上传中…' : '上传图片简历（招呼后自动发送，选填）'}
                            </button>
                          )}
                        </div>
                        {imageError && <div className="text-xs text-red-400">{imageError}</div>}
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}

          {/* 全局运行参数 */}
          <div className="rounded-2xl border border-slate-800 p-4 space-y-3">
            <div className="text-xs font-medium text-slate-300">全局节奏参数</div>
            <div className="grid grid-cols-2 gap-3 max-w-md">
              <Field label="两次投递/招呼间隔秒数（5-600）">
                <input type="number" min={5} max={600} value={interval} onChange={(e) => setIntervalSec(Number(e.target.value))} className="input" />
              </Field>
              <Field label="点开详情等待秒数（0-30，BOSS 生效）">
                <input type="number" min={0} max={30} value={clickDelay} onChange={(e) => setClickDelay(Number(e.target.value))} className="input" />
              </Field>
            </div>
            <div className="text-[11px] text-slate-500 leading-relaxed">
              {execMode === 'serial'
                ? '顺序轮投：按勾选顺序先跑第 1 个平台直到完成，再切下一个平台，同一时刻只开一个平台浏览器。'
                : '同时并行：勾选的平台同时打开各自独立浏览器投递，若不同计划同时抢占同一平台会自动排队。'}
            </div>
          </div>

          {error && <div className="text-sm text-red-500 bg-red-500/10 border border-red-500/20 px-3 py-2 rounded-xl">{error}</div>}
        </div>

        <div className="flex items-center justify-between gap-2 px-6 py-4 border-t border-slate-800 shrink-0 bg-slate-900">
          <span className="text-xs text-slate-500">
            {selected.length > 0 ? `将投递 ${selectedOrdered.map((p) => PLATFORM_META[p].shortLabel).join(' + ')}` : '尚未选择平台'}
          </span>
          <div className="flex items-center gap-2">
            <button onClick={onClose} className="pill-btn pill-soft">取消</button>
            <button onClick={handleSave} disabled={submitting || !canSave} className="pill-btn pill-blue disabled:opacity-50 disabled:cursor-not-allowed">
              <Save size={14} /> {submitting ? '保存中...' : editing ? '保存修改' : '保存投递计划'}
            </button>
          </div>
        </div>
      </div>

      <PersonalInfoModal open={personalInfoOpen} onClose={() => setPersonalInfoOpen(false)} />

      <style>{`
        .input {
          width: 100%;
          padding: 7px 10px;
          background: var(--color-input-bg);
          border: 1px solid rgb(var(--slate-700));
          border-radius: 10px;
          font-size: 13px;
          color: rgb(var(--slate-200));
          outline: none;
        }
        .input:focus { border-color: #6366f1; }
      `}</style>
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="block">
      <span className="block text-xs text-slate-400 mb-1.5">{label}</span>
      {children}
    </div>
  );
}

function Select({ value, onChange, options }: { value: string; onChange: (v: string) => void; options: { v: string; label: string }[] }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} className="input">
      {options.map((o) => <option key={o.v} value={o.v}>{o.label}</option>)}
    </select>
  );
}
