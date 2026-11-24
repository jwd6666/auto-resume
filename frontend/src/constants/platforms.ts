/**
 * 平台元数据（前端硬编码，与后端 registry 的 PLATFORM_META 保持一致）。
 * - label：展示名
 * - action：动作词（已招呼 / 已投递）
 * - supportsGreeting：是否有招呼语 / AI 招呼 / 发图
 * - bossOnlyFilters：仅 BOSS 支持的筛选项（智联只支持关键词 + 城市 + 黑名单）
 */
import type { PlatformKey } from '../api/client';

export interface PlatformMeta {
  label: string;
  action: string;
  supportsGreeting: boolean;
  bossOnlyFilters: boolean;
}

export const PLATFORM_META: Record<PlatformKey, PlatformMeta> = {
  boss: {
    label: 'BOSS直聘',
    action: '打招呼',
    supportsGreeting: true,
    bossOnlyFilters: true,
  },
  zhilian: {
    label: '智联招聘',
    action: '投递',
    supportsGreeting: false,
    bossOnlyFilters: false,
  },
};

/** 兜底：老数据/异常值统一按 BOSS 展示 */
export function platformMeta(platform?: string | null): PlatformMeta {
  return PLATFORM_META[(platform || 'boss') as PlatformKey] || PLATFORM_META.boss;
}

export function platformLabel(platform?: string | null): string {
  return platformMeta(platform).label;
}
