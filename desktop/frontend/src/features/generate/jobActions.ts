import { AppError } from '@/api/tauri';
import { useLayoutStore } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';
import type { JobAction, JobDetail } from '@/types/api';

const PROVIDERS: Record<string, string> = {
  tokenhub: '腾讯 TokenHub', tencent: '腾讯混元', tripo: 'Tripo', meshy: 'Meshy', fal: 'fal',
};

export function jobActionEnabled(action: JobAction, enabled: Record<string, boolean>): boolean {
  return !action.cloud || ((!action.cloud.provider || enabled[action.cloud.provider] !== false) &&
    (action.cloud.planner !== 'dashscope' || enabled.dashscope !== false));
}

export async function confirmCloudJobAction(action: JobAction, job: JobDetail, title: string) {
  const route = action.cloud;
  if (!jobActionEnabled(action, usePreferencesStore.getState().enabledProviders)) {
    throw new AppError('所需云端服务已停用，请先在模型服务设置中启用。', 'provider_disabled');
  }
  const info = route ? [
    route.planner === 'dashscope' ? '阿里云百炼可能接收任务参数、要求和所附本地参考图，用于规划。' : '规划在本机 Ollama 完成。',
    route.provider && `${PROVIDERS[route.provider] ?? route.provider}接收所需参考图文件${action.id === 'retry' && job.request.cloud_views?.length ? '或已保存的图片地址' : ''}（${route.label ?? '云端模型'}）。`,
    `可能产生新的费用${route.cost ? `（${route.cost}）` : ''}。`,
  ].filter(Boolean).join('\n') : null;

  const isRetry = action.id === 'retry';
  if (info || !isRetry || job.migration?.held || action.confirmation === 'paid') {
    const ok = await useLayoutStore.getState().confirm({
      title,
      message: info ?? (isRetry
        ? '将恢复迁移导入的挂起任务，并按原记录继续生产。'
        : '将复制任务的参考图和尺寸约束，创建一条新任务。'),
      confirmLabel: title,
      danger: Boolean(info),
    });
    if (!ok) return null;
  }
  if (!jobActionEnabled(action, usePreferencesStore.getState().enabledProviders)) {
    throw new AppError('所需云端服务已停用，请重新确认。', 'provider_disabled');
  }
  return {
    cloud_confirmed: Boolean(route) || (isRetry && job.request.mode === 'cloud_api'),
    ...(route ? { confirmed_provider: route.provider, confirmed_planner: route.planner,
      ...(route.revision ? { confirmed_settings_revision: route.revision } : {}) } : {}),
    ...(isRetry ? { confirm_paid: action.confirmation === 'paid', activate_import: Boolean(job.migration?.held) } : {}),
  };
}

export function jobFailureReason(job: JobDetail): string | undefined {
  if (job.execution_warning) return job.execution_warning;
  if (job.migration?.warnings?.length) return job.migration.warnings.join('。');
  return job.error || (typeof job.details.error === 'string' ? job.details.error : undefined)
    || (typeof job.details.message === 'string' ? job.details.message : undefined);
}
