import { useIsMutating, useQuery } from '@tanstack/react-query';
import { desktopCommands, isTauriRuntime, workbenchRequest } from '@/api/tauri';
import type {
  AppConfig,
  CloudHistoryEntry,
  CloudSettingsPublic,
  ExportLocationInfo,
  JobDetail,
  JobFilter,
  JobListResponse,
  JobLiveState,
  LegacyEngineStatus,
  LocalModelsStatus,
  MigrationStatus,
  PlanningModelStatus,
  RepairOperationState,
  RepairProjectDetail,
  RepairProjectSummary,
} from '@/types/api';

export const queryKeys = {
  config: ['config'] as const,
  jobs: (filter: JobFilter, q: string) => ['jobs', filter, q] as const,
  jobDetail: (id: string) => ['job', id] as const,
  jobLive: (id: string) => ['job-live', id] as const,
  repairs: ['repairs'] as const,
  repairDetail: (id: string) => ['repair', id] as const,
  repairProgress: (id: string) => ['repair-progress', id] as const,
  repairRun: (id: string) => ['repair-run', id] as const,
  cloudSettings: ['cloud-settings'] as const,
  cloudHistory: ['cloud-history'] as const,
  localModels: ['local-models'] as const,
  planningModel: ['planning-model'] as const,
  exportLocation: ['export-location'] as const,
  migrationStatus: ['migration-status'] as const,
  legacyImportStatus: ['legacy-import-status'] as const,
  printableJobs: ['jobs', 'printable'] as const,
};

export function isActiveJobStatus(status?: string): boolean {
  return status === 'queued' || status === 'running' || status === 'pausing';
}

const FALLBACK_CONFIG: AppConfig = {
  local: {
    planning: 'qwen2.5:3b',
    default_model: 'hunyuan-2mv-turbo',
    models: [
      { id: 'hunyuan-2mv-turbo', label: 'Hunyuan3D-2mv Turbo', max_views: 4, precision_supported: true },
      { id: 'hunyuan-2mv-standard', label: 'Hunyuan3D-2mv 标准版', max_views: 4, precision_supported: true },
    ],
  },
  cloud_api: { planning: 'qwen3.7-plus' },
  cloud_catalog: {
    providers: {
      tokenhub: { label: '腾讯 TokenHub' },
      tripo: { label: 'Tripo 中国站' },
      meshy: { label: 'Meshy' },
      fal: { label: 'fal' },
      dashscope: { label: '阿里云百炼' },
    },
    models: [
      { id: 'hy-3d-3.6', provider: 'tokenhub', label: '混元 Hy3D 3.6 · 高细节白模', max_views: 1, cost: '25–75 TokenHub 积分' },
      { id: 'hy-3d-express', provider: 'tokenhub', label: '混元 3D Express · 快速白模', max_views: 1, cost: '15–25 TokenHub 积分' },
      { id: 'hy-3d-3.1-multiview', provider: 'tokenhub', label: 'HY-3D 3.1 原生多视角', max_views: 4, url_mode: 'sides', cost: '15–60 TokenHub 积分' },
      { id: 'rodin-gen-3d-2.5', provider: 'tokenhub', label: 'Rodin Gen-2.5 · 多视角白模', max_views: 5, url_mode: 'required' },
      { id: 'hi3d-3.0', provider: 'tokenhub', label: 'Hi3D 3.0 · 白模', max_views: 4, url_mode: 'optional', cost: '预计 30 积分' },
      { id: 'tripo-h3.1', provider: 'tripo', label: 'Tripo H3.1 高精度白模', max_views: 4, cost: '预计 40 Tripo 积分' },
      { id: 'tripo-p2', provider: 'tripo', label: 'Tripo P2 · 四边面 FBX', max_views: 4, cost: '预计 100 Tripo 积分' },
      { id: 'meshy-7.1', provider: 'meshy', label: 'Meshy 7.1 Ultra 2K', max_views: 4, cost: '预计 25 Meshy 积分' },
      { id: 'meshy-7.1-standard', provider: 'meshy', label: 'Meshy 7.1 · 标准档', max_views: 4, cost: '预计 20 Meshy 积分' },
      { id: 'meshy-6-lite', provider: 'meshy', label: 'Meshy 6 Lite · 低成本试稿', max_views: 4, cost: '预计 5 Meshy 积分' },
      { id: 'trellis-2', provider: 'fal', label: 'TRELLIS.2 · 带贴图 GLB', max_views: 1, source_material: true },
    ],
  },
};

export function useAppConfig() {
  return useQuery({
    queryKey: queryKeys.config,
    queryFn: ({ signal }) => workbenchRequest<AppConfig>('/api/config', undefined, signal),
    placeholderData: FALLBACK_CONFIG,
    enabled: isTauriRuntime(),
    staleTime: 30_000,
    retry: 1,
  });
}

export function useJobsList(filter: JobFilter, q: string, enabled = true) {
  return useQuery({
    queryKey: queryKeys.jobs(filter, q),
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({ view: 'summary', limit: '50', filter });
      if (q.trim()) params.set('q', q.trim());
      return workbenchRequest<JobListResponse>(`/api/jobs?${params.toString()}`, undefined, signal);
    },
    enabled: enabled && isTauriRuntime(),
    refetchOnWindowFocus: true,
    refetchInterval: (query) => {
      const data = query.state.data;
      if (query.state.error || (data && data.worker_online === false)) return 8000;
      if (data && (data.active_count ?? 0) > 0) return 3000;
      return false;
    },
  });
}

export function useJobDetail(id: string | null) {
  return useQuery({
    queryKey: queryKeys.jobDetail(id ?? ''),
    queryFn: ({ signal }) => workbenchRequest<JobDetail>(`/api/jobs/${id}`, undefined, signal),
    enabled: Boolean(id) && isTauriRuntime(),
    refetchOnWindowFocus: true,
    refetchInterval: (query) => {
      const job = query.state.data;
      return job && !job.migration?.held && isActiveJobStatus(job.status) ? 3000 : false;
    },
  });
}

export function useJobLive(id: string | null, active: boolean) {
  return useQuery({
    queryKey: queryKeys.jobLive(id ?? ''),
    queryFn: ({ signal }) => workbenchRequest<JobLiveState>(`/api/jobs/${id}/live`, undefined, signal),
    enabled: Boolean(id) && isTauriRuntime(),
    refetchOnWindowFocus: true,
    refetchInterval: (query) => active && (!query.state.data || isActiveJobStatus(query.state.data.status)) ? 1500 : false,
  });
}

export function useRepairProjects(enabled = true) {
  const waiting = useIsMutating({ mutationKey: ['repair-run'] }) > 0;
  return useQuery({
    queryKey: queryKeys.repairs,
    queryFn: ({ signal }) => workbenchRequest<RepairProjectSummary[]>('/api/repair', undefined, signal),
    enabled: enabled && isTauriRuntime(),
    refetchOnWindowFocus: true,
    refetchInterval: (query) => {
      const items = query.state.data;
      const hasRunning = items?.some((item) => item.operation?.state === 'running');
      return waiting || hasRunning ? 2000 : false;
    },
  });
}

export function useRepairDetail(id: string | null) {
  return useQuery({
    queryKey: queryKeys.repairDetail(id ?? ''),
    queryFn: ({ signal }) => workbenchRequest<RepairProjectDetail>(`/api/repair/${id}`, undefined, signal),
    enabled: Boolean(id) && isTauriRuntime(),
    refetchOnWindowFocus: true,
    refetchInterval: (query) => query.state.data?.operation?.state === 'running' ? 1500 : false,
  });
}

export function useRepairProgress(id: string | null, running: boolean) {
  return useQuery({
    queryKey: queryKeys.repairProgress(id ?? ''),
    queryFn: ({ signal }) => workbenchRequest<RepairOperationState | null>(`/api/repair/${id}/progress`, undefined, signal),
    enabled: Boolean(id) && isTauriRuntime(),
    refetchOnWindowFocus: true,
    refetchInterval: () => running ? 500 : false,
  });
}

export function useCloudSettings(enabled = true) {
  return useQuery({
    queryKey: queryKeys.cloudSettings,
    queryFn: ({ signal }) => workbenchRequest<CloudSettingsPublic>('/api/cloud-settings', undefined, signal),
    enabled: enabled && isTauriRuntime(),
  });
}

export function useCloudHistory(enabled = true) {
  return useQuery({
    queryKey: queryKeys.cloudHistory,
    queryFn: ({ signal }) => workbenchRequest<CloudHistoryEntry[]>('/api/cloud-settings/history', undefined, signal),
    enabled: enabled && isTauriRuntime(),
  });
}

export function useLocalModels(enabled = true) {
  return useQuery({
    queryKey: queryKeys.localModels,
    queryFn: ({ signal }) => workbenchRequest<LocalModelsStatus>('/api/local-models', undefined, signal),
    enabled: enabled && isTauriRuntime(),
    refetchOnWindowFocus: true,
    refetchInterval: (query) => {
      const models = query.state.data?.models;
      const busy = models?.some((m) => m.readiness?.phase || m.state === 'downloading' || m.state === 'pausing' || m.state === 'verifying');
      return busy ? 1000 : false;
    },
  });
}

export function usePlanningModel() {
  return useQuery({
    queryKey: queryKeys.planningModel,
    queryFn: ({ signal }) => workbenchRequest<PlanningModelStatus>('/api/local-models/planning', undefined, signal),
    enabled: isTauriRuntime(),
    refetchInterval: (query) => {
      const phase = query.state.data?.phase;
      return phase === 'starting' || phase === 'downloading' || phase === 'verifying' ? 1000 : false;
    },
  });
}

export function useExportLocation(enabled = true) {
  return useQuery<ExportLocationInfo>({
    queryKey: queryKeys.exportLocation,
    queryFn: () => desktopCommands.exportLocation(),
    enabled: enabled && isTauriRuntime(),
  });
}

export function useMigrationStatus(enabled = true) {
  return useQuery<MigrationStatus>({
    queryKey: queryKeys.migrationStatus,
    queryFn: () => desktopCommands.migrationAction<MigrationStatus>('status'),
    enabled: enabled && isTauriRuntime(),
    refetchOnWindowFocus: true,
    refetchInterval: (query) => query.state.data?.busy ? 1500 : false,
  });
}

export function useLegacyImportStatus(enabled = false) {
  return useQuery<LegacyEngineStatus>({
    queryKey: queryKeys.legacyImportStatus,
    queryFn: () => desktopCommands.legacyEngineStatus(),
    enabled: enabled && isTauriRuntime(),
  });
}

export function usePrintableJobs(enabled = false) {
  return useQuery({
    queryKey: queryKeys.printableJobs,
    queryFn: ({ signal }) =>
      workbenchRequest<JobListResponse>('/api/jobs?view=summary&filter=printable&limit=50', undefined, signal),
    enabled: enabled && isTauriRuntime(),
  });
}
