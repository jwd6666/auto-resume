/** BOSS 企业招聘端（HR 简历筛选助手）API 封装。 */
import { authHeaders, withTokenQuery } from './common';

const isDev = location.port === '5173';
const isElectron = !!(window as any).autoresume?.apiBase;
export const RECRUIT_API_BASE = isDev ? '' : isElectron ? (window as any).autoresume.apiBase : '';

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${RECRUIT_API_BASE}/api/recruit${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
  });
  if (!res.ok) {
    let msg = `${res.status}`;
    try {
      const body = await res.json();
      msg = typeof body?.detail === 'string' ? body.detail : JSON.stringify(body?.detail ?? body);
    } catch {
      msg = await res.text().catch(() => String(res.status));
    }
    throw new Error(msg);
  }
  return res.json();
}

const qs = (params: Record<string, any>) => {
  const u = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '' && v !== false) u.set(k, String(v));
  });
  const s = u.toString();
  return s ? `?${s}` : '';
};

export interface MustRule {
  enabled: boolean;
  min_degree: string;
  degree_relaxable: boolean;
  degree_relax_deduction: number;
  min_years: number;
  cities: string[];
  max_salary_k: number | null;
  salary_float_ratio: number;
  salary_gate_basis: 'min' | 'max';
  exclude_keywords: string[];
  required_directions: string[];
  exclude_status: string[];
  manual_review_keywords: string[];
  skip_already_contacted: boolean;
}

export interface RecruitDimension {
  key: string;
  name: string;
  weight: number;
  description?: string;
}

export interface RecruitThresholds {
  s_min: number;
  a_min: number;
  b_min: number;
  c_min: number;
}

export interface RecruitJob {
  id: string;
  boss_job_id: string;
  name: string;
  city: string;
  salary_desc: string;
  jd_text: string;
  must: MustRule;
  dimensions: RecruitDimension[];
  thresholds: RecruitThresholds;
  short_stint_penalty: number;
  conflict_penalty: number;
  greeting_template: string;
  auto_greeting: boolean;
  source: string;
}

export type SourceMode = 'recommend' | 'search' | 'greeting';
export type ExecMode = 'dry_run' | 'auto_greet';

export interface RecruitTaskConfig {
  name?: string;
  job_ref: string;
  source_mode: SourceMode;
  keywords?: string;
  city_code?: string;
  experience?: string;
  degree?: string;
  salary?: string;
  activeness?: number;
  max_list_count: number;
  round_candidate_limit: number;
  exec_mode: ExecMode;
  enable_llm_score: boolean;
  auto_contact_min_score: number;
  max_resume_reads: number;
  max_greets: number;
  daily_greet_limit: number;
  interval_seconds: number;
  cooldown_every: number;
  cooldown_minutes: number;
  daily_search_limit: number;
  vision_provider?: string;
  vision_model?: string;
  allow_mark_read_in_greeting: boolean;
  ai_config?: { enabled: boolean; provider: string; model: string; api_key: string; base_url: string; resume: string; expect_jd: string } | null;
}

export interface RecruitTaskRow {
  id: string;
  name: string;
  job_ref: string;
  job_name?: string;
  source_mode: SourceMode;
  status: string;
  stats: Record<string, number>;
  last_msg: string;
  breaker_reason?: string;
  is_running?: boolean;
  created_at: string;
  updated_at?: string;
  config?: RecruitTaskConfig;
}

export interface CandidateRow {
  job_ref: string;
  cand_key: string;
  encrypt_geek_id: string;
  expect_id: string;
  friend_id: string;
  name: string;
  source_mode: SourceMode;
  pipeline_status: string;
  action_msg: string;
  score: number;
  stars: number;
  tier: string;
  degree: string;
  salary: string;
  experience_text: string;
  expect_position: string;
  expect_city: string;
  job_status: string;
  card: Record<string, any>;
  result: Record<string, any> | null;
  stage1: Record<string, any> | null;
  updated_at: string;
}

export interface BatchResult {
  batch_id: string;
  status: string;
  total: number;
  done: number;
  results: { job_ref: string; cand_key: string; action: string; status: string; message: string }[];
  message: string;
}

export interface ModelItem {
  provider: string;
  model: string;
  label: string;
  multimodal: boolean;
  group: string;
}

export interface LatchInfo {
  open?: boolean;
  reason?: string;
  code?: number;
  triggered_at?: string;
}

export interface OverviewData {
  total: number;
  today_new: number;
  tiers: Record<string, number>;
  pipeline: Record<string, number>;
  greeted_total: number;
  resume_received_total: number;
  resume_cached_total: number;
  daily_greet_count?: number;
  daily_search_count?: number;
  runtime: { busy: boolean; busy_by: string; active_task_ids: string[]; latch: LatchInfo };
  login: LoginStatus;
}

export interface LoginStatus {
  has_login_session: boolean;
  session_state: string;
  message: string;
  last_success_at: string;
  browser_busy_by: string;
  latch: LatchInfo;
}

export const recruitApi = {
  constants: () => req<any>('/constants'),
  models: () => req<{ text_models: ModelItem[]; vision_models: ModelItem[]; logged_in: boolean; current_provider: string }>('/models'),
  overview: (jobRef = '') => req<OverviewData>(`/overview${qs({ job_ref: jobRef })}`),

  jobs: () => req<RecruitJob[]>('/jobs'),
  createJob: (body: Partial<RecruitJob> & { name: string }) =>
    req<RecruitJob>('/jobs', { method: 'POST', body: JSON.stringify(body) }),
  updateJob: (id: string, body: Partial<RecruitJob>) =>
    req<RecruitJob>(`/jobs/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteJob: (id: string) => req<{ ok: boolean }>(`/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  syncJobs: () => req<{ ok: boolean; message: string; jobs: RecruitJob[] }>('/jobs/sync', { method: 'POST' }),
  aiProfile: (jdText: string, jobName = '') =>
    req<{ job_kind: string; must_suggestion: { min_degree?: string; min_years?: number; required_directions?: string[] }; dimensions: RecruitDimension[] }>(
      '/jobs/ai-profile',
      { method: 'POST', body: JSON.stringify({ jd_text: jdText, job_name: jobName }) }
    ),

  tasks: () => req<RecruitTaskRow[]>('/tasks'),
  createTask: (body: Partial<RecruitTaskConfig> & { job_ref: string; auto_start?: boolean; confirm_auto_greet?: boolean }) =>
    req<RecruitTaskRow>('/tasks', { method: 'POST', body: JSON.stringify(body) }),
  startTask: (id: string, confirmAutoGreet = false) =>
    req<RecruitTaskRow>(`/tasks/${encodeURIComponent(id)}/start`, { method: 'POST', body: JSON.stringify({ confirm_auto_greet: confirmAutoGreet }) }),
  controlTask: (id: string, action: 'pause' | 'resume' | 'stop') =>
    req<RecruitTaskRow>(`/tasks/${encodeURIComponent(id)}/${action}`, { method: 'POST' }),
  taskLogs: (id: string, n = 200) => req<{ items: { ts: string; level: string; msg: string }[] }>(`/tasks/${encodeURIComponent(id)}/logs${qs({ n })}`),

  candidates: (params: Record<string, any>) =>
    req<{ total: number; page: number; page_size: number; items: CandidateRow[] }>(`/candidates${qs(params)}`),
  candidateDetail: (jobRef: string, candKey: string) =>
    req<any>(`/candidates/detail${qs({ job_ref: jobRef, cand_key: candKey })}`),
  batchAction: (body: { action: string; job_ref?: string; cand_keys?: string[]; items?: any[]; message?: string; force?: boolean }) =>
    req<BatchResult>('/candidates/batch-action', { method: 'POST', body: JSON.stringify(body) }),
  batchStatus: (id: string) => req<BatchResult>(`/candidates/batches/${encodeURIComponent(id)}`),
  exportUrl: (params: Record<string, any>, format: 'csv' | 'md') =>
    withTokenQuery(`${RECRUIT_API_BASE || (isDev ? '' : '')}/api/recruit/candidates/export${qs({ ...params, format })}`),

  loginStatus: () => req<LoginStatus>('/login/status'),
  loginStart: () => req<LoginStatus>('/login/start', { method: 'POST' }),
  loginStop: () => req<LoginStatus>('/login/stop', { method: 'POST' }),
  loginLogout: () => req<any>('/login/logout', { method: 'POST' }),
  latch: () => req<{ open: boolean; latch: LatchInfo }>('/latch'),
  clearLatch: (note = '') => req<{ ok: boolean }>('/latch/clear', { method: 'POST', body: JSON.stringify({ confirm: true, note }) }),
};
