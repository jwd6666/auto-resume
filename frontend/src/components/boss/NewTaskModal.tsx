import { useEffect, useRef, useState } from 'react';
import { X, Plus, Save, Trash2, Pencil, Settings, ChevronDown, Check, Cpu, Image as ImageIcon, User, RefreshCw, FileText } from 'lucide-react';
import { api, type AIConfig, type PlatformKey, type ResumeItem, type SubTask, type TaskCreatePayload, type TaskInfo } from '../../api/client';
import { agentApi, type SettingsInfo, type CustomModel } from '../../api/agentApi';
import { authApi } from '../../api/authApi';
import { CITY_OPTIONS, ZHILIAN_CITY_OPTIONS } from '../../constants/cities';
import { PLATFORM_META, platformMeta } from '../../constants/platforms';
import { PersonalInfoModal, loadPersonalInfo, buildPersonalInfoText } from './PersonalInfoModal';
import clsx from 'clsx';

interface Props {
  open: boolean;
  onClose: () => void;
  onCreated: (taskId: string) => Promise<void> | void;
  /** 编辑模式：传入要编辑的任务，标题/按钮文案会切换；保存走 PUT 而非 POST */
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
  name: string;
  name_cn: string;
  type: string;
  base_url?: string;
  env_key: string;
  models: { id: string; name: string; multimodal?: boolean }[];
  default_model: string;
}

interface ModelOption {
  providerKey: string;
  modelId: string;
  label: string;
  hasKey: boolean;
}

interface SubFormState {
  keyword: string;
  /** BOSS 城市码（如 100010000 = 全国）；与智联城市分开存，互不覆盖 */
  cityBoss: string;
  /** 智联城市（中文名，空 = 全国）；与 BOSS 城市码互不相干 */
  cityZhilian: string;
  salary: string;
  experience: string;
  degree: string;
  scale: string;
  exclude: string;
  limit: number;
}

const newSub = (): SubFormState => ({
  keyword: '',
  cityBoss: '100010000',
  cityZhilian: '',
  salary: '',
  experience: '',
  degree: '',
  scale: '',
  exclude: '',
  limit: 10,
});

export function NewTaskModal({ open, onClose, onCreated, editing }: Props) {
  const [platform, setPlatform] = useState<PlatformKey>('boss');
  const [name, setName] = useState('');
  const [subs, setSubs] = useState<SubFormState[]>([newSub()]);
  const [greetings, setGreetings] = useState('');
  const [interval, setInterval] = useState(5);
  const [dailyTotal, setDailyTotal] = useState(150);
  const [clickDelay, setClickDelay] = useState(5);
  const [aiEnabled, setAiEnabled] = useState(false);
  const [aiMatchEnabled, setAiMatchEnabled] = useState(false);
  const [aiProvider, setAiProvider] = useState('deepseek');
  const [aiModel, setAiModel] = useState('');
  const [aiResume, setAiResume] = useState('');
  const [aiExpectJd, setAiExpectJd] = useState('');
  const [greetImage, setGreetImage] = useState<string | null>(null);
  const [imageUploading, setImageUploading] = useState(false);
  const [imageError, setImageError] = useState<string | null>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);
  const [aiSettings, setAiSettings] = useState<SettingsInfo | null>(null);
  const [modelOptions, setModelOptions] = useState<ModelOption[]>([]);
  const [modelDropdownOpen, setModelDropdownOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [personalInfoOpen, setPersonalInfoOpen] = useState(false);
  // 智联投递简历：任务里选哪份，投递时就用哪份（空=账号默认简历）
  const [resumeName, setResumeName] = useState('');
  const [resumeItems, setResumeItems] = useState<ResumeItem[]>([]);
  const [resumeRefreshing, setResumeRefreshing] = useState(false);
  const [resumeHint, setResumeHint] = useState<string | null>(null);
  const [resumeFetchedAt, setResumeFetchedAt] = useState<string | null>(null);

  const reset = () => {
    setPlatform('boss');
    setName('');
    setSubs([newSub()]);
    setGreetings('');
    setInterval(5);
    setDailyTotal(150);
    setClickDelay(5);
    setAiEnabled(false);
    setAiMatchEnabled(false);
    setAiProvider('deepseek');
    setAiModel('');
    setAiResume('');
    setAiExpectJd('');
    setGreetImage(null);
    setImageUploading(false);
    setImageError(null);
    setSubmitting(false);
    setError(null);
    setPersonalInfoOpen(false);
    setResumeName('');
    setResumeItems([]);
    setResumeRefreshing(false);
    setResumeHint(null);
    setResumeFetchedAt(null);
  };

  // 进入编辑模式时把 task 的字段灌入表单
  const loadFromTask = (t: TaskInfo) => {
    setPlatform(t.platform || 'boss');
    setName(t.name);
    setGreetings((t.greetings || []).join('\n'));
    setInterval(t.interval_seconds);
    setDailyTotal(t.daily_limit);
    setClickDelay(t.click_delay_seconds ?? 5);
    const ai = t.ai_config;
    setAiEnabled(ai?.enabled ?? false);
    setAiMatchEnabled(ai?.match_enabled ?? false);
    setAiProvider(ai?.provider || 'deepseek');
    setAiModel(ai?.model || '');
    setAiResume(ai?.resume || '');
    setAiExpectJd(ai?.expect_jd || '');
    setGreetImage(t.greet_image || null);
    setImageUploading(false);
    setImageError(null);
    setResumeName(t.resume_name || '');
    setResumeItems([]);
    setResumeHint(null);
    setResumeFetchedAt(null);
    const list = (t.sub_tasks && t.sub_tasks.length > 0)
      ? t.sub_tasks
      : (t.filter ? [{ filter: t.filter, limit: t.daily_limit }] : []);
    setSubs(
      list.length > 0
        ? list.map((s) => ({
            keyword: s.filter.keyword || '',
            // 两个平台的城市分开存：BOSS 用 9 位城市码（100010000=全国），智联用中文名（空=全国）。
            // 老任务没有 city_boss/city_zhilian 时按现有 city 的类型推断，避免 BOSS 码流进智联
            cityBoss: s.filter.city_boss
              || ((s.filter.city && /^\d{6,}$/.test(s.filter.city)) ? s.filter.city : '100010000'),
            cityZhilian: s.filter.city_zhilian
              || ((s.filter.city && !/^\d{6,}$/.test(s.filter.city)) ? s.filter.city : ''),
            salary: s.filter.salary || '',
            experience: s.filter.experience || '',
            degree: s.filter.degree || '',
            scale: s.filter.scale || '',
            exclude: (s.filter.exclude_keywords || []).join(', '),
            limit: s.limit,
          }))
        : [newSub()]
    );
    setSubmitting(false);
    setError(null);
  };

  useEffect(() => {
    if (!open) { reset(); return; }
    if (editing) loadFromTask(editing);
    else reset();
  }, [open, editing]);

  // 加载 AI 设置和模型列表（任一 AI 开关启用都需要模型列表）
  useEffect(() => {
    if (!open || (!aiEnabled && !aiMatchEnabled)) return;
    agentApi.getSettings().then(s => {
      setAiSettings(s);
      const providers = s.providers as Record<string, ProviderConfig>;
      const customModels: CustomModel[] = s.custom_models || [];
      const opts: ModelOption[] = [];
      for (const [key, pconfig] of Object.entries(providers)) {
        const hasKey = !!s.api_keys_set[key];
        for (const m of pconfig.models || []) {
          opts.push({
            providerKey: key,
            modelId: m.id,
            label: `${pconfig.name_cn} · ${m.name}`,
            hasKey,
          });
        }
      }
      for (const cm of customModels) {
        opts.push({
          providerKey: `custom:${cm.id}`,
          modelId: cm.model_id,
          label: `自定义 · ${cm.display_name || cm.model_id}`,
          hasKey: true,
        });
      }
      authApi.cloudModels().then(templates => {
        for (const tpl of templates) {
          opts.push({
            providerKey: `cloud:${tpl.id}`,
            modelId: tpl.model_id,
            label: `官方 · ${tpl.display_name || tpl.model_id}`,
            hasKey: true,
          });
        }
        setModelOptions(opts.filter(o => o.hasKey));
      }).catch(() => {
        setModelOptions(opts.filter(o => o.hasKey));
      });
    }).catch(() => {});
  }, [open, aiEnabled, aiMatchEnabled]);

  const handleModelSelect = (opt: ModelOption) => {
    setAiProvider(opt.providerKey);
    setAiModel(opt.modelId);
    setModelDropdownOpen(false);
  };

  // 打开编辑（智联任务）时读缓存里的简历列表；创建模式没有 task_id，登录后才同步
  useEffect(() => {
    if (!open || !editing || editing.platform !== 'zhilian') return;
    let alive = true;
    api.getResumes(editing.id)
      .then((r) => {
        if (!alive) return;
        setResumeItems(r.items || []);
        setResumeHint(r.hint || null);
        setResumeFetchedAt(r.fetched_at || null);
      })
      .catch(() => { if (alive) setResumeHint('读取简历缓存失败，可点右上角刷新重试'); });
    return () => { alive = false; };
  }, [open, editing]);

  const handleRefreshResumes = async () => {
    if (!editing) return;
    setResumeRefreshing(true);
    setResumeHint(null);
    try {
      const r = await api.refreshResumes(editing.id);
      setResumeItems(r.items || []);
      setResumeFetchedAt(r.fetched_at || null);
      setResumeHint(r.hint || null);
      if ((r.items || []).length === 0) {
        setResumeHint(r.hint || '没抓到简历：请确认账号里已有简历，或直接在下方手动输入名称');
      }
    } catch (e: any) {
      const msg = String(e?.message || e);
      setResumeHint(
        msg.includes('409')
          ? '任务正在使用浏览器，请先暂停/停止任务后再点刷新'
          : `刷新失败：${msg}`,
      );
    } finally {
      setResumeRefreshing(false);
    }
  };

  const handleImagePick = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = ''; // 允许连续选择同一文件
    if (!file) return;
    setImageUploading(true);
    setImageError(null);
    try {
      const { filename } = await api.uploadGreetImage(file);
      setGreetImage(filename);
    } catch (err: any) {
      let msg = err?.message || '上传失败';
      try { msg = JSON.parse(msg).detail || msg; } catch { /* keep */ }
      setImageError(`图片上传失败：${msg}`);
    } finally {
      setImageUploading(false);
    }
  };

  if (!open) return null;

  const meta = platformMeta(platform);
  const cityOptions = platform === 'zhilian' ? ZHILIAN_CITY_OPTIONS : CITY_OPTIONS;

  const handlePlatformChange = (p: PlatformKey) => {
    if (p === platform) return;
    // 两个平台的城市/筛选各存各的：切换只换展示，绝不覆盖对方的值
    setPlatform(p);
  };

  const updateSub = (idx: number, patch: Partial<SubFormState>) => {
    setSubs((prev) => prev.map((s, i) => (i === idx ? { ...s, ...patch } : s)));
  };
  const addSub = () => setSubs((prev) => [...prev, newSub()]);
  const removeSub = (idx: number) => setSubs((prev) => prev.filter((_, i) => i !== idx));

  const buildPayload = (): TaskCreatePayload => {
    const sub_tasks: SubTask[] = subs.map((s) => ({
      filter: {
        keyword: s.keyword.trim(),
        // 只提交当前平台自己的城市：BOSS 提交 9 位码，智联提交中文名（空=全国）
        city: (platform === 'zhilian' ? s.cityZhilian : s.cityBoss).trim() || undefined,
        // 另一平台的取值也带上，切换平台再保存不会丢
        city_boss: s.cityBoss.trim() || undefined,
        city_zhilian: s.cityZhilian.trim() || undefined,
        salary: s.salary || undefined,
        experience: s.experience || undefined,
        degree: s.degree || undefined,
        scale: s.scale || undefined,
        exclude_keywords: s.exclude.split(/[,，\n]/).map((x) => x.trim()).filter(Boolean),
      },
      limit: Math.max(1, Math.min(200, s.limit)),
    }));
    const resumeText = aiResume.trim() || buildPersonalInfoText();
    return {
      platform,
      name: name.trim(),
      sub_tasks,
      greetings: meta.supportsGreeting
        ? greetings.split('\n').map((s) => s.trim()).filter(Boolean)
        : [],
      interval_seconds: Math.max(5, Math.min(600, interval)),
      daily_limit: Math.max(1, Math.min(2000, dailyTotal)),
      click_delay_seconds: Math.max(0, Math.min(30, clickDelay)),
      ai_config: meta.supportsGreeting
        ? {
            enabled: aiEnabled,
            match_enabled: aiMatchEnabled,
            provider: aiProvider,
            api_key: '',
            base_url: '',
            model: aiModel.trim(),
            resume: resumeText,
            expect_jd: aiExpectJd.trim(),
          }
        : null,
      greet_image: meta.supportsGreeting ? (greetImage || null) : null,
      resume_name: platform === 'zhilian' ? (resumeName.trim() || null) : null,
    };
  };

  const canSave =
    name.trim() && subs.length > 0 && subs.every((s) => s.keyword.trim());

  const handleSave = async () => {
    if (!canSave) return;
    setSubmitting(true);
    setError(null);
    try {
      const info = editing
        ? await api.update(editing.id, buildPayload())
        : await api.create(buildPayload());
      await onCreated(info.id);
      onClose();
    } catch (e: any) {
      setError(`${editing ? '保存' : '创建'}失败：${e.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
      <div className="w-[720px] max-h-[90vh] overflow-y-auto bg-slate-900 border border-slate-700 rounded-xl shadow-2xl">
        <div className="flex items-center justify-between px-5 py-3 border-b border-slate-700 sticky top-0 bg-slate-900 z-10">
          <h2 className="font-semibold text-slate-100 flex items-center gap-2">
            {editing ? <Pencil size={16} /> : <Plus size={16} />}
            {editing ? `编辑任务：${editing.name}` : '新建账号任务'}
          </h2>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-200">
            <X size={18} />
          </button>
        </div>

        <div className="px-5 py-4 space-y-4">
          <Field label="招聘平台 *">
            <div className="flex gap-2">
              {(Object.keys(PLATFORM_META) as PlatformKey[]).map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => handlePlatformChange(k)}
                  className={clsx(
                    'flex-1 px-3 py-2 rounded-lg border text-sm transition-colors',
                    platform === k
                      ? 'bg-brand-600/20 border-brand-500 text-brand-200'
                      : 'bg-slate-800/60 border-slate-700 text-slate-300 hover:bg-slate-700/60',
                  )}
                >
                  {PLATFORM_META[k].label}
                </button>
              ))}
            </div>
            {editing && (
              <span className="text-[11px] text-amber-400/80 mt-1 block">
                切换平台后需重新登录该账号
              </span>
            )}
          </Field>

          <Field label="任务/账号别名 *">
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="如：账号A"
              className="input"
            />
          </Field>

          {/* 子任务列表 */}
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-sm text-slate-300 font-medium">
                搜索子任务（按顺序执行，每个独立次数）
              </span>
              <button
                type="button"
                onClick={addSub}
                className="text-xs px-2 py-1 rounded bg-brand-600 hover:bg-brand-500 flex items-center gap-1"
              >
                <Plus size={12} /> 添加子任务
              </button>
            </div>

            {subs.map((s, idx) => (
              <div
                key={idx}
                className="border border-slate-700 rounded-lg p-3 bg-slate-800/40 space-y-3 relative"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs px-2 py-0.5 rounded bg-brand-600/30 border border-brand-500/40 text-brand-200">
                    子任务 {idx + 1}
                  </span>
                  {subs.length > 1 && (
                    <button
                      type="button"
                      onClick={() => removeSub(idx)}
                      className="text-slate-400 hover:text-red-400"
                      title="删除"
                    >
                      <Trash2 size={14} />
                    </button>
                  )}
                </div>

                <Field label="搜索关键词 *">
                  <input
                    value={s.keyword}
                    onChange={(e) => updateSub(idx, { keyword: e.target.value })}
                    placeholder="如：web 前端 / Java 后端"
                    className="input"
                  />
                </Field>

                <div className="grid grid-cols-2 gap-3">
                  <Field label={platform === 'zhilian' ? '城市（智联）' : '城市（BOSS）'}>
                    <Select
                      value={platform === 'zhilian' ? s.cityZhilian : s.cityBoss}
                      onChange={(v) => updateSub(idx, platform === 'zhilian' ? { cityZhilian: v } : { cityBoss: v })}
                      options={cityOptions}
                    />
                  </Field>
                  {meta.bossOnlyFilters && (
                    <>
                      <Field label="薪资">
                        <Select
                          value={s.salary}
                          onChange={(v) => updateSub(idx, { salary: v })}
                          options={SALARY_OPTIONS}
                        />
                      </Field>
                      <Field label="经验">
                        <Select
                          value={s.experience}
                          onChange={(v) => updateSub(idx, { experience: v })}
                          options={EXP_OPTIONS}
                        />
                      </Field>
                      <Field label="学历">
                        <Select
                          value={s.degree}
                          onChange={(v) => updateSub(idx, { degree: v })}
                          options={DEGREE_OPTIONS}
                        />
                      </Field>
                      <Field label="公司规模">
                        <Select
                          value={s.scale}
                          onChange={(v) => updateSub(idx, { scale: v })}
                          options={SCALE_OPTIONS}
                        />
                      </Field>
                    </>
                  )}
                  <Field label="本子任务次数（1-200）">
                    <input
                      type="number"
                      min={1}
                      max={200}
                      value={s.limit}
                      onChange={(e) => updateSub(idx, { limit: Number(e.target.value) })}
                      className="input"
                    />
                  </Field>
                </div>

                <Field label="黑名单关键词（命中跳过，可与其他子任务不同）">
                  <textarea
                    value={s.exclude}
                    onChange={(e) => updateSub(idx, { exclude: e.target.value })}
                    rows={2}
                    className="input"
                    placeholder="外包, 外派, 实习"
                  />
                </Field>
              </div>
            ))}
          </div>

          {platform === 'zhilian' && (
            <div className="border border-slate-700 rounded-lg p-3 bg-slate-800/40 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm text-slate-300 font-medium flex items-center gap-1.5">
                  <FileText size={14} /> 投递简历（智联）
                </span>
                <button
                  type="button"
                  onClick={handleRefreshResumes}
                  disabled={resumeRefreshing || !editing}
                  className="text-xs px-2 py-1 rounded bg-slate-700 hover:bg-slate-600 disabled:opacity-50 flex items-center gap-1"
                  title={editing ? '从智联账号抓取简历列表' : '创建并登录后自动同步'}
                >
                  <RefreshCw size={12} className={clsx(resumeRefreshing && 'animate-spin')} />
                  {resumeRefreshing ? '抓取中…' : '刷新简历列表'}
                </button>
              </div>

              <input
                value={resumeName}
                onChange={(e) => setResumeName(e.target.value)}
                list="zhilian-resume-options"
                placeholder="留空 = 用账号默认简历；可下拉选或手动输入名称"
                className="input"
              />
              <datalist id="zhilian-resume-options">
                {resumeItems.map((it) => (
                  <option key={`${it.type}-${it.name}`} value={it.name}>
                    {it.type === 'file' ? '附件简历' : '在线简历'}
                  </option>
                ))}
              </datalist>

              {resumeItems.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {resumeItems.map((it) => (
                    <button
                      key={`${it.type}-${it.name}`}
                      type="button"
                      onClick={() => setResumeName(it.name)}
                      className={clsx(
                        'text-[11px] px-2 py-0.5 rounded border transition-colors',
                        resumeName === it.name
                          ? 'bg-brand-600/25 border-brand-500 text-brand-200'
                          : 'bg-slate-800/60 border-slate-700 text-slate-300 hover:bg-slate-700/60',
                      )}
                    >
                      {it.type === 'file' ? '附件' : '在线'} · {it.name}
                    </button>
                  ))}
                </div>
              )}

              <div className="text-[11px] text-slate-500">
                {editing
                  ? (resumeFetchedAt ? `最近同步：${resumeFetchedAt}` : '尚未同步：点右上角刷新（登录状态下才能抓取）')
                  : '创建任务并登录后会自动同步简历列表；保存后可在「编辑任务」里选择'}
              </div>
              {resumeHint && <div className="text-[11px] text-amber-400/90">{resumeHint}</div>}
              <div className="text-[11px] text-slate-500">
                投递时按名称匹配工作流弹窗里的简历；匹配不到就跳过该岗位并在日志提示，不会用默认简历顶替。
              </div>
            </div>
          )}

          {meta.supportsGreeting && (
            <Field label="自定义招呼语（每行一条，所有子任务共享；留空使用 BOSS 默认）">
              <textarea
                value={greetings}
                onChange={(e) => setGreetings(e.target.value)}
                rows={3}
                className="input"
                placeholder="您好，我对贵司这个岗位很感兴趣，希望能进一步沟通。"
              />
            </Field>
          )}

          {/* AI 智能招呼语（仅 BOSS；智联为纯投递，无招呼语/发图） */}
          {meta.supportsGreeting && (
          <div className="border border-slate-700 rounded-lg p-3 bg-slate-800/40 space-y-3">
            <div className="space-y-2.5">
              <span className="block text-sm text-slate-300 font-medium">AI 智能招呼语</span>

              {/* 开关一：AI 匹配筛选（独立于生成招呼语） */}
              <label className="flex items-start gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={aiMatchEnabled}
                  onChange={(e) => setAiMatchEnabled(e.target.checked)}
                  className="w-4 h-4 mt-0.5 accent-emerald-500"
                />
                <span className="flex flex-col">
                  <span className="text-xs text-slate-300">AI 匹配筛选（判断 JD 是否匹配，跳过不匹配岗位）</span>
                  <span className="text-[11px] text-slate-500">勾选后只对匹配的岗位发起沟通；不匹配则跳过。即使不启用下面的“AI 生成招呼语”，匹配后也会发默认招呼语并自动发图。</span>
                </span>
              </label>

              {/* 开关二：AI 生成招呼语（独立于匹配筛选） */}
              <label className="flex items-start gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={aiEnabled}
                  onChange={(e) => setAiEnabled(e.target.checked)}
                  className="w-4 h-4 mt-0.5 accent-sky-500"
                />
                <span className="flex flex-col">
                  <span className="text-xs text-slate-300">AI 生成招呼语（根据 JD 自动生成个性化文案）</span>
                  <span className="text-[11px] text-slate-500">不勾选则使用默认招呼语（不影响自动发图）。</span>
                </span>
              </label>
            </div>

            {(aiEnabled || aiMatchEnabled) && (
              <>
                {/* 模型选择下拉框 */}
                <div className="space-y-2">
                  <label className="block text-xs text-slate-400">AI 模型</label>
                  <div className="relative">
                    <button
                      type="button"
                      onClick={() => setModelDropdownOpen(v => !v)}
                      className="w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-slate-800/60 border border-slate-700 text-sm text-slate-200 hover:bg-slate-700/60 transition-colors"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <Cpu size={14} className="shrink-0 text-slate-400" />
                        <span className="truncate">
                          {modelOptions.find(o => o.providerKey === aiProvider && o.modelId === aiModel)?.label || aiModel || '选择模型'}
                        </span>
                      </div>
                      <ChevronDown size={14} className={clsx('shrink-0 text-slate-400 transition-transform', modelDropdownOpen && 'rotate-180')} />
                    </button>
                    {modelDropdownOpen && (
                      <>
                        <div className="fixed inset-0 z-40" onClick={() => setModelDropdownOpen(false)} />
                        <div className="absolute left-0 right-0 top-full mt-1 max-h-64 overflow-y-auto scrollbar-thin bg-slate-800 border border-slate-700 rounded-lg shadow-xl z-50">
                          {modelOptions.length > 0 ? (
                            <div className="p-1">
                              {Object.entries(
                                modelOptions.reduce((acc, opt) => {
                                  const providerName = opt.label.split(' · ')[0];
                                  if (!acc[providerName]) acc[providerName] = [];
                                  acc[providerName].push(opt);
                                  return acc;
                                }, {} as Record<string, ModelOption[]>)
                              ).map(([providerName, opts]) => (
                                <div key={providerName}>
                                  <div className={`px-2 py-1 text-[10px] font-medium uppercase tracking-wider ${providerName === '官方' ? 'text-emerald-400/80' : 'text-slate-500'}`}>
                                    {providerName === '官方' ? '🛡 官方模型（云端代理）' : providerName}
                                  </div>
                                  {opts.map(opt => {
                                    const isActive = aiProvider === opt.providerKey && aiModel === opt.modelId;
                                    return (
                                      <button
                                        key={`${opt.providerKey}-${opt.modelId}`}
                                        type="button"
                                        onClick={() => handleModelSelect(opt)}
                                        className={clsx(
                                          'w-full text-left px-2 py-1.5 rounded text-xs flex items-center gap-1.5 transition-colors',
                                          opt.providerKey.startsWith('cloud:') && isActive ? 'bg-emerald-500/15 text-emerald-400' :
                                          isActive ? 'bg-sky-500/20 text-sky-400' : 'text-slate-300 hover:bg-slate-700/50',
                                        )}
                                      >
                                        {isActive && <Check size={11} className="shrink-0" />}
                                        <span className={clsx('truncate', !isActive && 'ml-3.5')}>
                                          {opt.label.split(' · ').slice(1).join(' · ') || opt.label}
                                        </span>
                                      </button>
                                    );
                                  })}
                                </div>
                              ))}
                            </div>
                          ) : (
                            <div className="p-3 text-xs text-slate-500 text-center">
                              暂无可用模型，请先在模型管理中配置
                            </div>
                          )}
                          <div className="p-2 border-t border-slate-700/50">
                            <button
                              type="button"
                              onClick={() => { setModelDropdownOpen(false); window.dispatchEvent(new CustomEvent('navigate-model-management')); }}
                              className="w-full flex items-center gap-1.5 px-2 py-1.5 text-xs text-slate-400 hover:text-slate-200 hover:bg-slate-700/50 rounded transition-colors"
                            >
                              <Settings size={11} />
                              前往模型管理
                            </button>
                          </div>
                        </div>
                      </>
                    )}
                  </div>
                </div>

                <div className="space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-slate-400">个人简介/技能摘要</span>
                    <button
                      type="button"
                      onClick={() => setPersonalInfoOpen(true)}
                      className="flex items-center gap-1 text-xs text-accent-blue hover:text-accent-blue/80 transition-colors"
                    >
                      <User size={11} />
                      填写个人信息
                    </button>
                  </div>
                  <textarea
                    value={aiResume}
                    onChange={(e) => setAiResume(e.target.value)}
                    rows={3}
                    className="input"
                    placeholder="如：3年Python后端开发经验，熟悉 Django/Flask 框架，有微服务架构和 MySQL 优化经验，了解 Docker/K8s 部署&#10;&#10;提示：点击上方「填写个人信息」可填写学校背景、项目经历等，系统会自动整合用于生成招呼语"
                  />
                  <span className="text-[11px] text-slate-500">留空则使用「个人信息」面板中填写的内容（学校、经历等），两者都填则优先使用此处</span>
                </div>
                <Field label="期望岗位描述（选填，AI 优先据此判断 JD 是否匹配；不填则根据搜索关键词判断）">
                  <textarea
                    value={aiExpectJd}
                    onChange={(e) => setAiExpectJd(e.target.value)}
                    rows={4}
                    className="input"
                    placeholder="如：AI 全栈工程师，负责大模型应用开发、Agent/RAG 系统构建、前后端开发。岗位必须使用编程语言做软件/模型工程开发，不包含 AI 内容创作（短剧/漫画/绘画）、AI 运营推广/直播/销售等非工程岗。&#10;&#10;描述你期望的岗位方向，AI 会严格按此判断匹配度"
                  />
                </Field>
                <div className="text-xs text-slate-500">
                  上述模型与背景信息同时用于"AI 匹配筛选"和"AI 生成招呼语"：只勾选匹配筛选时会用默认招呼语；勾选生成招呼语时才用 AI 文案（AI 失败时回退默认）。期望岗位描述优先用于判断匹配，未填写则按搜索关键词判断。
                </div>
              </>
            )}

            {/* 招呼后自动发送固定图片（独立于 AI 开关，始终可选） */}
            <div className="space-y-2 pt-3 border-t border-slate-700/50">
              <span className="block text-xs text-slate-400">发送招呼语后自动追加发送的固定图片（选填，无需启用 AI）</span>
              <div className="flex items-center gap-3">
                <input ref={imageInputRef} type="file" accept="image/*" className="hidden" onChange={handleImagePick} />
                {greetImage ? (
                  <>
                    <img
                      src={api.greetImagePreviewUrl(greetImage)}
                      alt="招呼图片"
                      className="w-16 h-16 rounded-lg object-cover border border-slate-600"
                    />
                    <div className="flex flex-col gap-1.5">
                      <span className="text-xs text-slate-400 max-w-[260px] truncate" title={greetImage}>{greetImage}</span>
                      <div className="flex gap-2">
                        <button
                          type="button"
                          onClick={() => imageInputRef.current?.click()}
                          disabled={imageUploading}
                          className="text-xs px-2 py-1 rounded bg-slate-700 hover:bg-slate-600 disabled:opacity-50"
                        >
                          更换图片
                        </button>
                        <button
                          type="button"
                          onClick={() => setGreetImage(null)}
                          className="text-xs px-2 py-1 rounded bg-slate-700 hover:bg-red-600/70"
                        >
                          清除
                        </button>
                      </div>
                    </div>
                  </>
                ) : (
                  <button
                    type="button"
                    onClick={() => imageInputRef.current?.click()}
                    disabled={imageUploading}
                    className="w-16 h-16 rounded-lg border border-dashed border-slate-600 hover:border-sky-500 flex flex-col items-center justify-center gap-1 text-slate-500 hover:text-sky-400 transition-colors disabled:opacity-50"
                  >
                    <ImageIcon size={18} />
                    <span className="text-[10px]">{imageUploading ? '上传中…' : '选图片'}</span>
                  </button>
                )}
              </div>
              {imageError && <div className="text-xs text-red-400">{imageError}</div>}
              <div className="text-xs text-slate-500">
                发送时机：招呼语（AI 生成或默认招呼语）发出后，自动在同一聊天里追加这张图（全程不弹系统文件选择框）。
              </div>
            </div>
          </div>
          )}

          <div className="grid grid-cols-3 gap-3">
            <Field label="间隔秒数（5-600）">
              <input
                type="number"
                min={5}
                max={600}
                value={interval}
                onChange={(e) => setInterval(Number(e.target.value))}
                className="input"
              />
            </Field>
            <Field label="每日总上限兜底">
              <input
                type="number"
                min={1}
                max={2000}
                value={dailyTotal}
                onChange={(e) => setDailyTotal(Number(e.target.value))}
                className="input"
              />
            </Field>
            <Field label="点开详情后等几秒（0-30）">
              <input
                type="number"
                min={0}
                max={30}
                value={clickDelay}
                onChange={(e) => setClickDelay(Number(e.target.value))}
                className="input"
              />
            </Field>
          </div>

          <div className="text-xs text-slate-500 px-1">
            提示：子任务按顺序执行，跑完第一个再跑第二个；每个子任务有独立次数；总上限是所有子任务合计的兜底。
          </div>

          {error && <div className="text-sm text-red-400 bg-red-500/10 px-3 py-2 rounded">{error}</div>}
        </div>

        <div className="flex justify-end gap-2 px-5 py-3 border-t border-slate-700 bg-slate-900/80 sticky bottom-0">
          <button onClick={onClose} className="px-3 py-1.5 text-sm rounded bg-slate-700 hover:bg-slate-600">
            取消
          </button>
          <button
            onClick={handleSave}
            disabled={submitting || !canSave}
            className="px-3 py-1.5 text-sm rounded bg-brand-600 hover:bg-brand-500 disabled:bg-slate-600 disabled:cursor-not-allowed flex items-center gap-1"
          >
            <Save size={14} /> {submitting ? '保存中...' : editing ? '保存修改' : '保存任务'}
          </button>
        </div>
      </div>

      <PersonalInfoModal open={personalInfoOpen} onClose={() => setPersonalInfoOpen(false)} />

      <style>{`
        .input {
          width: 100%;
          padding: 6px 10px;
          background: #0f172a;
          border: 1px solid #334155;
          border-radius: 6px;
          font-size: 13px;
          color: #e2e8f0;
          outline: none;
        }
        .input:focus { border-color: #0ea5e9; }
      `}</style>
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="block text-xs text-slate-400 mb-1">{label}</span>
      {children}
    </label>
  );
}

function Select({
  value,
  onChange,
  options,
}: {
  value: string;
  onChange: (v: string) => void;
  options: { v: string; label: string }[];
}) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} className="input">
      {options.map((o) => (
        <option key={o.v} value={o.v}>
          {o.label}
        </option>
      ))}
    </select>
  );
}
