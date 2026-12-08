import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { mutateJob, normalizeError } from '@/api/tauri';
import { queryKeys } from '@/api/queries';
import {
  fileToBase64,
  useGenerateDraftStore,
  type CloudUrlSlot,
  type ReferenceSlot,
} from '@/stores/generateDraft';
import { useLayoutStore } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';
import type { JobDetail } from '@/types/api';
import { useGenerationModels } from './generationModels';

const VIEW_LABELS: Record<CloudUrlSlot, string> = {
  front: '正面', left: '左侧', back: '背面', right: '右侧', left_front: '左前侧',
};

function requireNumber(value: string, label: string, min: number, max: number): number {
  const number = value.trim() ? Number(value) : NaN;
  if (!Number.isFinite(number) || number < min || number > max) {
    throw new Error(`${label}须在 ${min} 至 ${max} mm 之间。`);
  }
  return number;
}

export function useSubmitGenerateTask() {
  const qc = useQueryClient();
  const { config, activeLocalModel, activeCloudModel } = useGenerationModels();
  const draft = useGenerateDraftStore();
  const setSelectedJobId = useLayoutStore((s) => s.setSelectedJobId);
  const setGenerateTab = useLayoutStore((s) => s.setGenerateTab);
  const pushToast = useLayoutStore((s) => s.pushToast);
  const autoSwitchLiveTab = usePreferencesStore((s) => s.autoSwitchLiveTab);

  const [submitting, setSubmitting] = useState(false);
  const [submissionIssue, setSubmissionIssue] = useState<{ message: string; settings?: 'local' | 'tools' } | null>(null);
  const setSubmitError = (message: string | null) => setSubmissionIssue(message ? { message } : null);

  const cloudProviders = config?.cloud_catalog?.providers ?? {};
  const enabledProviders = usePreferencesStore((s) => s.enabledProviders);
  const providerPreferenceRevision = usePreferencesStore((s) => s.providerPreferenceRevision);

  const maxViews =
    draft.mode === 'local'
      ? activeLocalModel?.max_views ?? 4
      : activeCloudModel?.max_views ?? 4;

  const showExtraViews = draft.kind === 'figurine' && maxViews > 1;
  const showCloudDelivery = draft.mode === 'cloud_api' && draft.kind === 'figurine';
  const urlMode = draft.mode === 'cloud_api' && draft.kind === 'figurine' ? activeCloudModel?.url_mode : undefined;
  const supportsOriginalMaterial = Boolean(activeCloudModel?.source_material);
  const activeProviderMeta = activeCloudModel ? cloudProviders[activeCloudModel.provider] : undefined;

  const slots: ReferenceSlot[] = showExtraViews ? ['front', 'left', 'back', 'right'] : ['front'];
  const imageSlots = slots.filter((slot) => draft.images[slot]);
  const urlSlots: CloudUrlSlot[] = urlMode === 'sides' ? ['left', 'back', 'right']
    : urlMode === 'optional' ? ['front', 'left', 'back', 'right']
    : urlMode === 'required' ? ['front', 'left', 'back', 'right', 'left_front'] : [];
  const cloudViews = Object.fromEntries(urlSlots.filter((slot) => draft.cloudUrls[slot].trim())
    .map((slot) => [slot, draft.cloudUrls[slot].trim()])) as Partial<Record<CloudUrlSlot, string>>;
  const cloudSlots = urlSlots.filter((slot) => cloudViews[slot]);
  const planningProvider = activeCloudModel?.local_planning && draft.kind === 'figurine' ? 'ollama' : 'dashscope';
  const revision = config?.cloud_settings_revision;
  const cloudUnavailable = !revision ? '正在等待引擎返回云端配置。'
    : draft.kind === 'figurine' && !activeCloudModel ? '请选择一个已启用的云端模型。'
    : planningProvider === 'dashscope' && enabledProviders.dashscope === false ? '请先启用阿里云百炼。'
    : planningProvider === 'dashscope' && !cloudProviders.dashscope?.configured ? '请先配置阿里云百炼凭据。'
    : draft.kind === 'figurine' && !activeCloudModel?.configured ? '请先配置所选模型的云端服务凭据。' : null;
  const localViews = imageSlots.map((slot) => VIEW_LABELS[slot]).join('、');
  const providerLabel = activeProviderMeta?.label ?? activeCloudModel?.provider;
  const geometryInputs = cloudSlots.length
    ? `${cloudSlots.map((slot) => VIEW_LABELS[slot]).join('、')}图的 HTTPS 地址${urlMode === 'sides' ? '及本地正面图' : ''}`
    : `${localViews || '所选'}参考图文件`;
  const planningDisclosure = planningProvider === 'ollama' ? '本机 Ollama 读取任务参数和要求。'
    : `阿里云百炼接收任务参数、要求${localViews ? `和本地${localViews}参考图` : ''}。`;
  const cloudDisclosure = cloudUnavailable ?? (draft.kind === 'dimension'
    ? `${planningDisclosure}本机 FreeCAD 生成模型。可能产生百炼费用。`
    : `${planningDisclosure}${providerLabel}接收${geometryInputs}（${activeCloudModel?.label}，${activeCloudModel?.cost ?? '按服务商计费'}）。`);
  const confirmationKey = cloudUnavailable ? null : JSON.stringify([
    revision, planningProvider, activeCloudModel?.id, draft.kind, providerPreferenceRevision,
  ]);
  const cloudConfirmed = confirmationKey !== null && draft.cloudConfirmation === confirmationKey;

  const submitTask = async () => {
    if (submitting) return;
    setSubmitError(null);

    if (!draft.title.trim()) {
      setSubmitError('请在右侧填写「任务名称」。');
      setGenerateTab('compose');
      return;
    }
    if (!draft.description.trim()) {
      setSubmitError('请在右侧填写「质量要求」。');
      setGenerateTab('compose');
      return;
    }
    if (draft.kind === 'figurine' && !draft.images.front) {
      setSubmitError('请先添加正面参考图。');
      return;
    }
    if (draft.mode === 'cloud_api' && !cloudConfirmed) {
      setSubmitError(cloudUnavailable ?? '提交云端 API 任务前请勾选外发与计费确认。');
      return;
    }

    setSubmitting(true);
    try {
      const payload: Record<string, unknown> = {
        mode: draft.mode,
        kind: draft.kind,
        pipeline: 'asset',
        title: draft.title.trim(),
        description: draft.description.trim(),
        height_mm: requireNumber(draft.heightMm, '高度', 2, 10000),
        tolerance_mm: requireNumber(draft.toleranceMm, '公差', 0.01, 10),
      };

      if (draft.kind === 'dimension') {
        const length = requireNumber(draft.lengthMm, '长度', 1, 10000);
        const width = requireNumber(draft.widthMm, '宽度', 1, 10000);
        const hole = draft.holeMm.trim() ? requireNumber(draft.holeMm, '孔径', 0, Math.min(length, width)) : 0;
        if (hole >= Math.min(length, width)) throw new Error('孔径必须小于尺寸件的长和宽。');
        Object.assign(payload, { length_mm: length, width_mm: width, hole_mm: hole });
      } else {
        if (draft.lengthMm.trim()) payload.length_mm = requireNumber(draft.lengthMm, '长度', 1, 10000);
        if (draft.widthMm.trim()) payload.width_mm = requireNumber(draft.widthMm, '宽度', 1, 10000);
      }

      if (draft.mode === 'local') {
        if (draft.kind === 'figurine') {
          if (!activeLocalModel) throw new Error('请选择可用的本地几何模型。');
          payload.local_model = activeLocalModel.id;
        }
      } else {
        if (draft.kind === 'figurine' && activeCloudModel) {
          payload.cloud_model = activeCloudModel.id;
          payload.confirmed_provider = activeCloudModel.provider;
        }
        payload.confirmed_planner = planningProvider;
        payload.confirmed_settings_revision = revision;
        payload.cloud_confirmed = true;
        if (showCloudDelivery) {
          payload.delivery = draft.delivery;
          if (draft.delivery === 'digital') {
            payload.material_mode =
              draft.materialMode === 'original' && !supportsOriginalMaterial ? 'reference' : draft.materialMode;
            payload.bind_rig = draft.bindRig;
          }
        }
        if (urlMode === 'sides' && !cloudSlots.length) throw new Error('请填写至少一个侧背图 HTTPS 地址。');
        if ((urlMode === 'required' || (urlMode === 'optional' && cloudSlots.length)) && !cloudViews.front) {
          throw new Error('请填写正面图 HTTPS 地址。');
        }
        if (urlMode === 'optional' && cloudSlots.length === 1) throw new Error('请同时填写至少一个侧背图 HTTPS 地址。');
        if (cloudSlots.length) payload.cloud_views = cloudViews;
      }

      const encodedImages: Record<string, string> = {};
      for (const slot of imageSlots) {
        const entry = draft.images[slot];
        if (entry) encodedImages[slot] = await fileToBase64(entry.file);
      }
      payload.images = encodedImages;
      if (useGenerateDraftStore.getState() !== draft || usePreferencesStore.getState().enabledProviders !== enabledProviders) {
        throw new Error('任务参数或服务设置已变化，请核对后重新提交。');
      }

      const created = await mutateJob<JobDetail>('/api/jobs', payload);
      qc.setQueryData(queryKeys.jobDetail(created.id), created);
      await qc.invalidateQueries({ queryKey: ['jobs'] });
      setSelectedJobId(created.id);
      setGenerateTab(autoSwitchLiveTab ? 'live' : 'assets');
      pushToast({ kind: 'success', title: '生成任务已提交', detail: created.request?.title ?? draft.title });
    } catch (rawErr) {
      const err = normalizeError(rawErr);
      if (err.code === 'settings_mismatch' || err.message.startsWith('云端模型设置已更新')) {
        draft.setField('cloudConfirmation', null);
        qc.invalidateQueries({ queryKey: queryKeys.config });
      }
      if (err.code === 'operation_reconciled') void qc.invalidateQueries({ queryKey: ['jobs'] });
      const destination = err.details?.settings_section;
      setSubmissionIssue({ message: err.message, settings: destination === 'local' || destination === 'tools' ? destination : undefined });
    } finally {
      setSubmitting(false);
    }
  };

  return {
    submitting,
    submitError: submissionIssue?.message,
    submitSettings: submissionIssue?.settings,
    setSubmitError,
    submitTask,
    activeLocalModel,
    activeCloudModel,
    maxViews,
    showExtraViews,
    showCloudDelivery,
    urlMode,
    supportsOriginalMaterial,
    cloudDisclosure,
    cloudConfirmed,
    cloudUnavailable,
    setCloudConfirmed: (confirmed: boolean) => draft.setField('cloudConfirmation', confirmed ? confirmationKey : null),
  };
}
