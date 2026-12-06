import type { ProgressEvent } from '@/types/api';

export function progressTime(event: ProgressEvent): string {
  const value = event.at ?? event.time;
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleTimeString('zh-CN', { hour12: false });
}
