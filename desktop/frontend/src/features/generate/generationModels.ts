import { useAppConfig } from '@/api/queries';
import { useGenerateDraftStore } from '@/stores/generateDraft';
import { usePreferencesStore } from '@/stores/preferences';
import type { CloudModelOption } from '@/types/api';

export function cloudModelEnabled(model: CloudModelOption, enabled: Record<string, boolean>): boolean {
  return enabled[model.provider] !== false && (Boolean(model.local_planning) || enabled.dashscope !== false);
}

export function useGenerationModels() {
  const { data: config } = useAppConfig();
  const localChoice = useGenerateDraftStore((s) => s.localModel);
  const cloudChoice = useGenerateDraftStore((s) => s.cloudModel);
  const defaultLocal = usePreferencesStore((s) => s.defaultLocalModel);
  const defaultCloud = usePreferencesStore((s) => s.defaultCloudModel);
  const enabled = usePreferencesStore((s) => s.enabledProviders);
  const localModels = config?.local?.models ?? [];
  const cloudModels = (config?.cloud_catalog?.models ?? []).filter((model) => cloudModelEnabled(model, enabled));
  const activeLocalModel = localChoice
    ? localModels.find((model) => model.id === localChoice)
    : localModels.find((model) => model.id === defaultLocal)
      ?? localModels.find((model) => model.id === config?.local?.default_model) ?? localModels[0];
  const activeCloudModel = cloudChoice
    ? cloudModels.find((model) => model.id === cloudChoice)
    : cloudModels.find((model) => model.id === defaultCloud)
      ?? cloudModels.find((model) => model.id === config?.cloud_catalog?.default_model && model.configured)
      ?? cloudModels.find((model) => model.configured) ?? cloudModels[0];
  return { config, localModels, cloudModels, activeLocalModel, activeCloudModel };
}
