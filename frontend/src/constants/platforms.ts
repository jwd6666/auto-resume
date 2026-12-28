/**
 * 平台元数据（与后端 registry.PLATFORM_META 保持一致）。
 * - label / shortLabel：展示名与短徽标名
 * - action：动作词（打招呼 / 投递）
 * - supportsGreeting / supportsImageResume / supportsAiMatch：BOSS 专属增强
 * - supportsResumeSelect：是否支持在平台账号内选择简历（智联 / 51job / 猎聘）
 * - supportsBossFilters：经验/学历/规模/薪资区间/不活跃 HR（BOSS 专属）
 * - supportsMinSalary：期望最低月薪本地过滤（四平台均支持）
 */
import type { PlatformKey } from '../api/client';
import { ZHILIAN_CITY_OPTIONS } from './cities';

export interface PlatformMeta {
  label: string;
  shortLabel: string;
  action: string;
  supportsGreeting: boolean;
  supportsResumeSelect: boolean;
  supportsImageResume: boolean;
  supportsAiMatch: boolean;
  bossOnlyFilters: boolean;
  supportsMinSalary: boolean;
  defaultDailyLimit: number;
  gradient: string;
  badgeClass: string;
  accentBorder: string;
}

export const PLATFORM_ORDER: PlatformKey[] = ['boss', 'zhilian', 'job51', 'liepin'];

export const PLATFORM_META: Record<PlatformKey, PlatformMeta> = {
  boss: {
    label: 'BOSS直聘',
    shortLabel: 'BOSS',
    action: '打招呼',
    supportsGreeting: true,
    supportsResumeSelect: false,
    supportsImageResume: true,
    supportsAiMatch: true,
    bossOnlyFilters: true,
    supportsMinSalary: true,
    defaultDailyLimit: 50,
    gradient: 'from-sky-500 to-cyan-400',
    badgeClass: 'bg-sky-500/15 text-sky-600 dark:text-sky-300',
    accentBorder: 'border-sky-500/40',
  },
  zhilian: {
    label: '智联招聘',
    shortLabel: '智联',
    action: '投递',
    supportsGreeting: false,
    supportsResumeSelect: true,
    supportsImageResume: false,
    supportsAiMatch: false,
    bossOnlyFilters: false,
    supportsMinSalary: true,
    defaultDailyLimit: 80,
    gradient: 'from-violet-500 to-indigo-500',
    badgeClass: 'bg-violet-500/15 text-violet-600 dark:text-violet-300',
    accentBorder: 'border-violet-500/40',
  },
  job51: {
    label: '前程无忧51job',
    shortLabel: '51job',
    action: '投递',
    supportsGreeting: false,
    supportsResumeSelect: true,
    supportsImageResume: false,
    supportsAiMatch: false,
    bossOnlyFilters: false,
    supportsMinSalary: true,
    defaultDailyLimit: 100,
    gradient: 'from-blue-500 to-indigo-400',
    badgeClass: 'bg-blue-500/15 text-blue-600 dark:text-blue-300',
    accentBorder: 'border-blue-500/40',
  },
  liepin: {
    label: '猎聘',
    shortLabel: '猎聘',
    action: '投递',
    supportsGreeting: false,
    supportsResumeSelect: true,
    supportsImageResume: false,
    supportsAiMatch: false,
    bossOnlyFilters: false,
    supportsMinSalary: true,
    defaultDailyLimit: 50,
    gradient: 'from-amber-500 to-orange-400',
    badgeClass: 'bg-amber-500/15 text-amber-600 dark:text-amber-300',
    accentBorder: 'border-amber-500/40',
  },
};

/** 兜底：老数据/异常值统一按 BOSS 展示 */
export function platformMeta(platform?: string | null): PlatformMeta {
  return PLATFORM_META[(platform || 'boss') as PlatformKey] || PLATFORM_META.boss;
}

export function platformLabel(platform?: string | null): string {
  return platformMeta(platform).label;
}

export function platformBadgeClass(platform?: string | null): string {
  return platformMeta(platform).badgeClass;
}

/** 四平台共有的中文城市选项（v 直接存中文名；各平台后端自行映射编码） */
export const COMMON_CITY_OPTIONS: { v: string; label: string }[] = [
  { v: '', label: '全国（不限城市）' },
  ...ZHILIAN_CITY_OPTIONS.filter((o) => o.v && o.v !== '全国'),
];

export function normalizePlatformKey(p?: string | null): PlatformKey {
  return PLATFORM_ORDER.includes(p as PlatformKey) ? (p as PlatformKey) : 'boss';
}
