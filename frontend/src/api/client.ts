/** 后端 REST/WebSocket 客户端封装。 */
// 开发环境（Vite dev server）使用相对路径走 proxy，避免系统代理拦截 localhost 请求
// 生产环境（Electron）使用 preload 注入的绝对路径
import { authHeaders, withTokenQuery } from './common';

const isDev = location.port === '5173';
const isElectron = !!(window as any).autoresume?.apiBase;
const API_BASE = isDev ? '' : (isElectron ? (window as any).autoresume.apiBase : '');

export type TaskStatus =
  | 'idle' | 'launching' | 'awaiting_login' | 'logged_in' | 'running'
  | 'paused' | 'stopped' | 'finished' | 'error';

/** 招聘平台；老数据无该字段时按 'boss' 处理 */
export type PlatformKey = 'boss' | 'zhilian' | 'job51' | 'liepin';
export type ExecMode = 'parallel' | 'serial';

export interface JobFilter {
  keyword: string;
  city?: string;
  /** BOSS 城市码（与智联城市分开保存，互不覆盖） */
  city_boss?: string;
  /** 智联城市名（与 BOSS 城市码分开保存，互不覆盖） */
  city_zhilian?: string;
  salary?: string;
  experience?: string;
  degree?: string;
  scale?: string;
  exclude_keywords: string[];
  /** 跳过不活跃 HR（详情页活跃度含「年」「半年」） */
  filter_dead_hr?: boolean;
  /** 自定义不活跃文案关键词；空=默认 */
  dead_hr_keywords?: string[];
  /** 期望最低月薪（K）；岗位月薪下限低于该值则跳过 */
  min_salary_k?: number | null;
}

export interface SubTask {
  filter: JobFilter;
  limit: number;
}

export interface AIConfig {
  enabled: boolean;
  /** 独立的 AI 匹配筛选开关：判断 JD 是否匹配并跳过不匹配岗位，与生成招呼语无关 */
  match_enabled?: boolean;
  provider: string;
  api_key: string;
  base_url: string;
  model: string;
  resume: string;
  expect_jd: string;
}

/** 多平台计划中的一个平台目标配置 */
export interface PlatformTarget {
  platform: PlatformKey;
  enabled: boolean;
  daily_limit: number;
  sub_tasks: SubTask[];
  resume_name?: string | null;
  greet_image?: string | null;
  greetings?: string[];
  ai_config?: AIConfig | null;
  interval_seconds?: number | null;
}

export interface TargetState {
  platform: string;
  status: TaskStatus;
  sent_today: number;
  daily_limit: number;
  last_msg?: string;
  has_login?: boolean;
}

export interface TaskInfo {
  id: string;
  platform: PlatformKey;
  name: string;
  status: TaskStatus;
  sub_tasks: SubTask[];
  /** 兼容老字段：单子任务情况下等价于 sub_tasks[0].filter */
  filter?: JobFilter | null;
  greetings: string[];
  interval_seconds: number;
  daily_limit: number;
  click_delay_seconds: number;
  sent_today: number;
  /** 各子任务今日已发数（与 sub_tasks 同序） */
  sub_sent_today: number[];
  current_sub_index: number;
  has_login: boolean;
  last_msg?: string | null;
  created_at: string;
  ai_config?: AIConfig | null;
  /** AI 招呼语发送成功后自动追加发送的固定图片（greet_images 目录下的文件名） */
  greet_image?: string | null;
  /** 智联/51job/猎聘投递使用的简历名称；空=使用账号默认简历 */
  resume_name?: string | null;
  /** 多平台投递目标列表；空表示老单平台任务 */
  platforms?: PlatformTarget[];
  exec_mode?: ExecMode;
  target_states?: Record<string, TargetState>;
  running?: boolean;
}

export interface ResumeItem {
  name: string;
  /** file=附件简历；online=在线简历 */
  type: 'file' | 'online' | 'unknown';
}

export interface ResumeCatalog {
  items: ResumeItem[];
  fetched_at?: string | null;
  source?: string | null;
  hint?: string | null;
}

export interface TaskCreatePayload {
  platform: PlatformKey;
  name: string;
  sub_tasks: SubTask[];
  greetings: string[];
  interval_seconds: number;
  daily_limit: number;
  click_delay_seconds: number;
  ai_config?: AIConfig | null;
  greet_image?: string | null;
  resume_name?: string | null;
  platforms?: PlatformTarget[];
  exec_mode?: ExecMode;
}

export interface PlatformAccountStatus {
  platform: PlatformKey;
  meta: Record<string, unknown>;
  has_login: boolean;
  login_running: boolean;
  login_state?: { status: string; last_msg?: string } | null;
  running_plans: { task_id: string; name: string; status: string }[];
  resumes: ResumeItem[];
  fetched_at?: string | null;
  hint?: string | null;
}

async function http<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
  });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json();
}

export const api = {
  list: () => http<{ items: TaskInfo[] }>('/api/tasks'),
  create: (p: TaskCreatePayload) =>
    http<TaskInfo>('/api/tasks', { method: 'POST', body: JSON.stringify(p) }),
  update: (id: string, p: TaskCreatePayload) =>
    http<TaskInfo>(`/api/tasks/${id}`, { method: 'PUT', body: JSON.stringify(p) }),
  remove: (id: string) =>
    http<{ ok: boolean }>(`/api/tasks/${id}`, { method: 'DELETE' }),
  start: (id: string, platform?: PlatformKey) =>
    http<TaskInfo>(`/api/tasks/${id}/start${platform ? `?platform=${encodeURIComponent(platform)}` : ''}`, { method: 'POST' }),
  login: (id: string, platform?: PlatformKey) =>
    http<TaskInfo>(`/api/tasks/${id}/login${platform ? `?platform=${encodeURIComponent(platform)}` : ''}`, { method: 'POST' }),
  pause: (id: string) => http<{ ok: boolean }>(`/api/tasks/${id}/pause`, { method: 'POST' }),
  resume: (id: string) => http<{ ok: boolean }>(`/api/tasks/${id}/resume`, { method: 'POST' }),
  stop: (id: string) => http<{ ok: boolean }>(`/api/tasks/${id}/stop`, { method: 'POST' }),
  stopPlatform: (id: string, platform: PlatformKey) =>
    http<{ ok: boolean }>(`/api/tasks/${id}/stop-platform/${encodeURIComponent(platform)}`, { method: 'POST' }),
  logs: (id: string, n = 200) =>
    http<{ items: { ts: string; level: string; msg: string }[] }>(
      `/api/tasks/${id}/logs?n=${n}`
    ),
  greeted: (id: string, limit = 100) =>
    http<{ items: { job_key: string; greeted_at: string; title: string; company: string }[] }>(
      `/api/tasks/${id}/greeted?limit=${limit}`
    ),
  resetAiJudged: (id: string) =>
    http<{ ok: boolean; deleted: number }>(`/api/tasks/${id}/reset-ai-judged`, { method: 'POST' }),
  /** 读取该平台账号的简历缓存（不触发抓取） */
  getResumes: (id: string, platform?: PlatformKey) =>
    http<ResumeCatalog>(`/api/tasks/${id}/resumes${platform ? `?platform=${encodeURIComponent(platform)}` : ''}`),
  /** 抓取该平台账号下的简历列表 */
  refreshResumes: (id: string, platform?: PlatformKey) =>
    http<ResumeCatalog>(`/api/tasks/${id}/resumes/refresh${platform ? `?platform=${encodeURIComponent(platform)}` : ''}`, { method: 'POST' }),
  /** 上传打招呼固定图片 → 保存到后端 data/greet_images，返回文件名 */
  uploadGreetImage: async (file: File): Promise<{ filename: string }> => {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch(`${API_BASE}/api/tasks/upload-greet-image`, {
      method: 'POST',
      headers: authHeaders(),
      body: fd,
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  /** 图片预览 URL：<img> 无法携带请求头，令牌走查询参数（与头像预览一致） */
  greetImagePreviewUrl(filename: string): string {
    const base = isDev ? 'http://127.0.0.1:8765' : API_BASE;
    return withTokenQuery(`${base}/api/tasks/greet-image/${encodeURIComponent(filename)}`);
  },
};

/** 平台账号与简历中心 API（不依赖任务 id，直接按平台共享登录态操作） */
export const platformApi = {
  status: (p: PlatformKey) => http<PlatformAccountStatus>(`/api/platforms/${p}/status`),
  login: (p: PlatformKey) => http<{ ok: boolean }>(`/api/platforms/${p}/login`, { method: 'POST' }),
  logout: (p: PlatformKey) => http<{ ok: boolean }>(`/api/platforms/${p}/logout`, { method: 'POST' }),
  resumes: (p: PlatformKey) => http<ResumeCatalog>(`/api/platforms/${p}/resumes`),
  refreshResumes: (p: PlatformKey) => http<ResumeCatalog>(`/api/platforms/${p}/resumes/refresh`, { method: 'POST' }),
};

export function openTaskWS(taskId: string, onMessage: (m: any) => void): WebSocket {
  // 纯浏览器开发模式下 API_BASE 为空（走 vite proxy），WebSocket 构造器不接受空 host，
  // 需要用当前页面的 host 拼出绝对地址；vite 已为 /api 开启 ws 代理
  const wsBase = API_BASE
    ? API_BASE.replace(/^http/, 'ws')
    : `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}`;
  const wsUrl = withTokenQuery(`${wsBase}/api/tasks/ws/${taskId}`);
  const ws = new WebSocket(wsUrl);
  ws.onmessage = (ev) => {
    try { onMessage(JSON.parse(ev.data)); } catch { /* ignore */ }
  };
  return ws;
}
