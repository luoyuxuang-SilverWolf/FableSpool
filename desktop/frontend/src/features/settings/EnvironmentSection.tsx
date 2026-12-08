import { useEffect } from 'react';
import { FileArchive, FolderSearch, Loader2, Stethoscope, Wrench } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { create } from 'zustand';
import { desktopCommands, isTauriRuntime, normalizeError, workbenchRequest } from '@/api/tauri';
import { queryKeys } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { BrandAvatar } from '@/components/ui/BrandAvatar';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { DiagnosticActions } from '@/components/ui/DiagnosticActions';
import type { DiagnosticsResponse, ExecutionMode, TaskKind } from '@/types/api';
import { useGenerationModels } from '@/features/generate/generationModels';
import { useGenerateDraftStore } from '@/stores/generateDraft';

interface ToolInstallProgress {
  tool: 'ollama' | 'comfy' | 'blender';
  phase: 'checking' | 'downloading' | 'verifying' | 'unpacking' | 'recovering' | 'configuring' | 'starting' | 'completed' | 'failed';
  downloaded: number;
  total: number;
  error?: string;
  diagnostic_id?: string;
}

const TOOL_NAMES = { ollama: 'Ollama', comfy: 'ComfyUI', blender: 'Blender' };
const INSTALL_PHASE = {
  checking: '核对工具包', downloading: '下载中', verifying: '校验中', unpacking: '解压中',
  recovering: '备份不完整的工具目录', configuring: '配置中', starting: '已安装 · 服务启动中', completed: '配置完成', failed: '配置未完成',
};

const useEnvironmentState = create(() => ({
  mode: null as ExecutionMode | null, kind: null as TaskKind | null,
  localModel: '', cloudModel: '', checking: false, repairing: false, pickingTools: false, importing: false,
  comfyPackage: 'nvidia_cu126', toolProgress: null as ToolInstallProgress | null,
  candidates: {} as Record<string, string>, result: null as DiagnosticsResponse | null, error: '', errorDiagnostic: null as string | null,
}));

function installing(progress: ToolInstallProgress | null) {
  return !!progress && progress.phase !== 'completed' && progress.phase !== 'failed';
}

export function EnvironmentSection() {
  const qc = useQueryClient();
  const { config, localModels, cloudModels, activeLocalModel, activeCloudModel } = useGenerationModels();
  const pushToast = useLayoutStore((s) => s.pushToast);
  const openSettings = useLayoutStore((s) => s.openSettings);

  const state = useEnvironmentState();
  const { localModel, cloudModel, checking, repairing, pickingTools, importing, comfyPackage, toolProgress,
    candidates, result, error, errorDiagnostic } = state;
  const mode = state.mode ?? useGenerateDraftStore.getState().mode;
  const kind = state.kind ?? useGenerateDraftStore.getState().kind;
  const update = useEnvironmentState.setState;
  const selectedLocal = localModel || activeLocalModel?.id || '';
  const selectedCloud = cloudModel || activeCloudModel?.id || '';
  const busy = checking || repairing || pickingTools || importing || installing(toolProgress);
  const params = new URLSearchParams({ mode, kind });
  if (kind === 'figurine') {
    if (mode === 'local' && selectedLocal) params.set('local_model', selectedLocal);
    if (mode === 'cloud_api' && selectedCloud) params.set('cloud_model', selectedCloud);
  }
  const scenario = params.toString();
  const downloading = result?.checks.some((item) => item.model_download) ?? false;
  const pathRequired = (item: DiagnosticsResponse['checks'][number]) =>
    (item.candidates?.length ?? 0) > 1 && !item.candidates?.includes(candidates[item.id]);
  const repairActions = result?.checks.flatMap((item) =>
    item.repair_action && !item.repair_label && !pathRequired(item) ? [item.repair_action] : []) ?? [];

  const reportError = (title: string, err: unknown) => {
    const normalized = normalizeError(err);
    const message = normalized.message;
    const caseId = normalized.details?.diagnostic_id;
    update({ error: message, errorDiagnostic: typeof caseId === 'string' ? caseId : null });
    pushToast({ kind: 'error', title, detail: message });
  };

  const runDiagnostics = async () => {
    update({ checking: true, error: '', mode, kind,
      ...(mode === 'local' ? { localModel: selectedLocal } : { cloudModel: selectedCloud }) });
    try {
      update({ result: await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics?${scenario}`) });
    } catch (err) {
      reportError('环境诊断失败', err);
    } finally {
      update({ checking: false });
    }
  };

  useEffect(() => {
    if (!downloading || busy) return;
    const request = new AbortController();
    let timer: number;
    const refresh = async () => {
      try {
        const next = await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics?${scenario}`, undefined, request.signal);
        if (request.signal.aborted) return;
        update({ result: next });
        if (next.checks.some((item) => item.model_download)) timer = window.setTimeout(refresh, 1800);
        else {
          void qc.invalidateQueries({ queryKey: queryKeys.localModels });
          void qc.invalidateQueries({ queryKey: queryKeys.config });
        }
      } catch {
        if (!request.signal.aborted) timer = window.setTimeout(refresh, 4000);
      }
    };
    timer = window.setTimeout(refresh, 1800);
    return () => {
      request.abort();
      window.clearTimeout(timer);
    };
  }, [busy, downloading, qc, scenario, update]);

  useEffect(() => {
    if (!isTauriRuntime()) return;
    const controller = new AbortController();
    let timer: number;
    const refresh = async () => {
      try {
        const progress = await workbenchRequest<ToolInstallProgress | null>(
          '/api/diagnostics/tool-install', undefined, controller.signal);
        if (controller.signal.aborted) return;
        const previous = useEnvironmentState.getState();
        update({ toolProgress: progress });
        if (progress?.phase === 'completed' && installing(previous.toolProgress) &&
            !previous.checking && !previous.repairing && !previous.importing) {
          const next = await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics?${scenario}`, undefined, controller.signal);
          if (!controller.signal.aborted && !useEnvironmentState.getState().checking) update({ result: next });
        }
      } catch {
        // Keep the latest known progress if an IPC poll temporarily fails.
      }
      if (!controller.signal.aborted) timer = window.setTimeout(refresh, 1000);
    };
    void refresh();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [scenario, update]);

  const repair = async (actions: string[], checked = result) => {
    update({ repairing: true, error: '' });
    try {
      const currentPaths = Object.fromEntries((checked?.checks ?? []).flatMap((item) =>
        item.candidates?.includes(candidates[item.id]) ? [[item.id, candidates[item.id]]] : []));
      const updated = await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics/repair?${scenario}`, {
        actions, candidates: currentPaths, comfy_package: comfyPackage,
      });
      update({ result: updated });
      await qc.invalidateQueries({ queryKey: queryKeys.config });
      await qc.invalidateQueries({ queryKey: queryKeys.localModels });
      await qc.invalidateQueries({ queryKey: queryKeys.planningModel });
      for (const [id, message] of Object.entries(updated.repair_errors ?? {})) {
        pushToast({ kind: 'error', title: updated.checks.find((item) => item.id === id)?.label ?? '修复失败', detail: message });
      }
    } catch (error) {
      reportError('环境修复失败', error);
    } finally {
      update({ repairing: false });
    }
  };

  const configureTools = async (blenderOnly = false) => {
    update({ checking: true, error: '', mode, kind,
      ...(mode === 'local' ? { localModel: selectedLocal } : { cloudModel: selectedCloud }) });
    try {
      const checked = await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics?` + scenario);
      update({ result: checked });
      const ids = blenderOnly ? ['blender'] : ['blender', 'ollama', 'comfy'];
      const actions = checked.checks.flatMap((item) =>
        ids.includes(item.id) && item.repair_action && !pathRequired(item) &&
        (!blenderOnly || item.repair_action === 'blender') ? [item.repair_action] : []);
      if (actions.length > 0) {
        await repair(actions, checked);
      } else if (blenderOnly) {
        const blender = checked.checks.find((item) => item.id === 'blender');
        if ((blender?.candidates?.length ?? 0) > 1) {
          pushToast({ kind: 'info', title: '找到多个 Blender，请在诊断结果中选择版本' });
        } else if (blender?.status === 'ready') {
          pushToast({ kind: 'success', title: '当前 Blender 已通过检查' });
        } else {
          pushToast({ kind: 'info', title: '未找到可用的 Blender，请选择安装文件夹' });
        }
      }
    } catch (error) {
      reportError('工具配置失败', error);
    } finally {
      update({ checking: false });
    }
  };

  const importToolArchive = async () => {
    update({ importing: true, error: '' });
    try {
      const imported = await desktopCommands.chooseToolArchive();
      if (!imported) return;
      update({ result: await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics?${scenario}`) });
      await Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.config }), qc.invalidateQueries({ queryKey: queryKeys.localModels }),
      ]);
      pushToast({ kind: 'success', title: `${TOOL_NAMES[imported.tool]} 工具包已配置` });
    } catch (err) {
      reportError('工具包导入失败', err);
    } finally {
      update({ importing: false });
    }
  };

  const chooseBlender = async (folder: boolean) => {
    update({ pickingTools: true, error: '' });
    try {
      if (await desktopCommands.chooseBlender(folder)) {
        update({ result: await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics?${scenario}`) });
        await qc.invalidateQueries({ queryKey: queryKeys.config });
        pushToast({ kind: 'success', title: 'Blender 已配置' });
      }
    } catch (error) {
      reportError('Blender 配置失败', error);
    } finally {
      update({ pickingTools: false });
    }
  };

  const pauseDownload = async (id: string) => {
    try {
      await workbenchRequest(`/api/local-models/${id}/pause`, {});
    } catch (error) {
      pushToast({ kind: 'error', title: '暂停下载失败', detail: normalizeError(error).message });
    }
  };

  const showGuide = async (url: string) => {
    try {
      await desktopCommands.openProvider(url);
    } catch (error) {
      pushToast({ kind: 'error', title: '无法打开安装说明', detail: normalizeError(error).message });
    }
  };

  const handleChooseTools = async () => {
    update({ pickingTools: true, error: '' });
    try {
      const picked = await desktopCommands.chooseTools();
      if (picked?.path) {
        update({ result: null, candidates: {}, toolProgress: null });
        await qc.invalidateQueries({ queryKey: queryKeys.config });
        await qc.invalidateQueries({ queryKey: queryKeys.localModels });
        await qc.invalidateQueries({ queryKey: queryKeys.migrationStatus });
        pushToast({ kind: 'success', title: '工具目录已更新', detail: picked.path });
      }
    } catch (err) {
      reportError('选择工具目录失败', err);
    } finally {
      update({ pickingTools: false });
    }
  };

  const openToolArchive = async (tool: string) => {
    try {
      await workbenchRequest('/api/diagnostics/tool-archive', { tool, comfy_package: comfyPackage });
    } catch (err) {
      reportError('无法打开官方下载', err);
    }
  };

  return (
    <div className="space-y-5">
      <section className="settings-group-card">
        <div className="settings-group-title flex items-center justify-between">
          <span>内置工具与本机环境</span>
          <button
            type="button"
            disabled={busy}
            onClick={handleChooseTools}
            data-log-action="select-tools"
            className="studio-btn py-1 px-3 text-xs font-normal"
          >
            {pickingTools ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FolderSearch className="w-3.5 h-3.5" />}
            <span>选择 tools 目录</span>
          </button>
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">诊断目标场景</span>
          <div className="flex items-center gap-2">
            <SegmentedControl<ExecutionMode>
              value={mode}
              onChange={(value) => { if (!busy) update({ mode: value, result: null, candidates: {}, error: '' }); }}
              options={[
                { value: 'local', label: '本地模式' },
                { value: 'cloud_api', label: 'API 模式' },
              ]}
            />
            <SegmentedControl<TaskKind>
              value={kind}
              onChange={(value) => { if (!busy) update({ kind: value, result: null, candidates: {}, error: '' }); }}
              options={[
                { value: 'figurine', label: '手办' },
                { value: 'dimension', label: '尺寸件' },
              ]}
            />
            <button
              type="button"
              disabled={busy || (mode === 'cloud_api' && kind === 'figurine' && !selectedCloud)}
              onClick={runDiagnostics}
              data-log-action="check-environment"
              className="studio-btn studio-btn-primary py-1.5 px-3.5 text-xs"
            >
              {checking ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Stethoscope className="w-3.5 h-3.5" />}
              <span>{checking ? '检测中…' : result ? '重新检测' : '检测环境'}</span>
            </button>
          </div>
        </div>

        {mode === 'local' && <div className="settings-row">
          <div>
            <div className="text-[13px] font-medium text-[var(--ink)]">一键配置本地工具</div>
            <div className="text-xs text-[var(--muted)]">复用已检测到的工具，按需下载缺少的运行环境。模型权重可在本地模型页下载。</div>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-2">
            {kind === 'figurine' && <select aria-label="ComfyUI 下载版本" className="studio-select px-2 py-1.5 text-xs"
              disabled={busy} value={comfyPackage} onChange={(event) => update({ comfyPackage: event.target.value })}>
              <option value="nvidia_cu126">NVIDIA · CUDA 12.6</option>
              <option value="nvidia">NVIDIA · CUDA 13</option>
              <option value="amd">AMD</option>
              <option value="intel">Intel</option>
            </select>}
            <button type="button" className="studio-btn py-1.5 px-3 text-xs" disabled={busy}
              data-log-action="configure-tools" onClick={() => void configureTools()}>{busy ? '处理中…' : '一键配置（按需下载）'}</button>
            <button type="button" className="studio-btn py-1.5 px-3 text-xs" disabled={busy}
              data-log-action="import-tool-archive" onClick={() => void importToolArchive()}>
              {importing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FileArchive className="w-3.5 h-3.5" />}
              {importing ? '导入中…' : '导入安装包'}
            </button>
          </div>
        </div>}

        {toolProgress && <div className="settings-row" role="status">
          <span className="text-xs text-[var(--ink)]">{TOOL_NAMES[toolProgress.tool]} · {INSTALL_PHASE[toolProgress.phase]}</span>
          {(toolProgress.phase === 'downloading' || toolProgress.phase === 'verifying') && toolProgress.total > 0 && <div className="flex items-center gap-2 text-xs">
            <progress aria-label="工具下载进度" value={toolProgress.downloaded} max={toolProgress.total} />
            <span>{Math.floor(toolProgress.downloaded * 100 / toolProgress.total)}%</span>
          </div>}
          {toolProgress.error && <span className="text-xs text-[var(--danger)]">{toolProgress.error}</span>}
          {toolProgress.phase === 'failed' && toolProgress.diagnostic_id && <DiagnosticActions caseId={toolProgress.diagnostic_id} />}
        </div>}
        {error && <div role="alert" className="settings-row text-xs text-[var(--danger)]">
          <span>{error}</span>
          {errorDiagnostic && <DiagnosticActions caseId={errorDiagnostic} />}
        </div>}

        {kind === 'figurine' && <div className="settings-row">
          <label htmlFor="diagnostic-model" className="text-[13.5px] text-[var(--ink)]">诊断模型</label>
          <select id="diagnostic-model" className="studio-select max-w-72 px-2 py-1.5 text-xs" disabled={busy}
            value={mode === 'local' ? selectedLocal : selectedCloud} onChange={(event) => {
              update({ [mode === 'local' ? 'localModel' : 'cloudModel']: event.target.value,
                result: null, candidates: {}, error: '' });
            }}>
            <option value="" disabled>请选择模型</option>
            {(mode === 'local' ? localModels : cloudModels).map((model) => <option key={model.id} value={model.id}>{model.label}</option>)}
          </select>
        </div>}

        <div className="settings-row">
          <div className="flex items-center gap-2.5">
            <BrandAvatar brand="blender" size="sm" />
            <div>
              <div className="text-[13px] font-medium text-[var(--ink)]">Blender 网格处理与打印修复引擎</div>
              <div className="text-xs text-[var(--muted)]">要求 Blender 4.3+，支持 Steam 安装和手动选择安装文件夹。</div>
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <StatusBadge status={result?.checks.find((check) => check.id === 'blender')?.status ?? (config?.blender ? 'ready' : 'missing_config')}
              customLabel={!result?.checks.some((check) => check.id === 'blender') && config?.blender ? '已找到工具' : undefined} />
            <button type="button" className="studio-btn py-1 px-2 text-xs" disabled={busy}
              onClick={() => void configureTools(true)}>自动配置</button>
            <button type="button" className="studio-btn py-1 px-2 text-xs" disabled={busy}
              data-log-action="select-blender" onClick={() => void chooseBlender(true)}>选择安装文件夹</button>
            <button type="button" className="studio-btn py-1 px-2 text-xs" disabled={busy}
              data-log-action="select-blender" onClick={() => void chooseBlender(false)}>选择 blender.exe</button>
          </div>
        </div>

        <div className="settings-row">
          <div className="flex items-center gap-2.5">
            <BrandAvatar brand="freecad" size="sm" />
            <div>
              <div className="text-[13px] font-medium text-[var(--ink)]">FreeCAD 参数化尺寸件引擎</div>
              <div className="text-xs text-[var(--muted)]">用于生成精确通孔与工程尺寸件 STEP / STL</div>
            </div>
          </div>
          <StatusBadge status={result?.checks.find((check) => check.id === 'freecad')?.status ?? (config?.freecad ? 'ready' : 'missing_config')}
            customLabel={!result?.checks.some((check) => check.id === 'freecad') && config?.freecad ? '已找到工具' : undefined} />
        </div>
      </section>

      {result?.environment && (
        <section className="settings-group-card">
          <div className="settings-group-title">当前生效路径与服务地址</div>
          {[
            { label: '工作区目录', val: result.environment.workspace },
            { label: '工具目录 (tools)', val: result.environment.tools },
            { label: 'Ollama 服务', val: result.environment.ollama },
            { label: 'ComfyUI 服务', val: result.environment.comfy },
            { label: 'Blender 程序', val: result.environment.blender ?? '未配置' },
          ].map((row) => (
            <div key={row.label} className="settings-row">
              <span className="text-xs text-[var(--muted)] shrink-0">{row.label}</span>
              <span className="text-xs font-mono-num text-[var(--ink)] break-all text-right">{row.val}</span>
            </div>
          ))}
        </section>
      )}

      {result?.checks && (
        <section className="settings-group-card">
          <div className="settings-group-title flex items-center justify-between gap-2">
            <span>诊断与修复</span>
            {repairActions.length > 0 && (
              <button type="button" className="studio-btn py-1 px-3 text-xs" disabled={busy}
                onClick={() => void repair(repairActions)}>
                {repairing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Wrench className="w-3.5 h-3.5" />}
                {repairing ? '修复中…' : '修复可处理项'}
              </button>
            )}
          </div>
          {result.checks.map((chk) => (
            <div key={chk.id} className="settings-row">
              <div className="min-w-0">
                <div className="text-[13px] font-medium text-[var(--ink)]">{chk.label}</div>
                <div className="text-xs text-[var(--muted)] mt-0.5">{chk.message}</div>
                {result.repair_errors?.[chk.id] && <div className="text-xs text-[var(--danger)] mt-1">{result.repair_errors[chk.id]}</div>}
                {chk.diagnostic_id && <div className="mt-1.5"><DiagnosticActions caseId={chk.diagnostic_id} /></div>}
                {(chk.candidates?.length ?? 0) > 1 && (
                  <select className="studio-select mt-2 w-full text-xs" aria-label={`选择 ${chk.label} 路径`}
                    disabled={busy} value={candidates[chk.id] ?? ''} onChange={(event) =>
                      update({ candidates: { ...candidates, [chk.id]: event.target.value } })}>
                    <option value="">选择要使用的安装路径</option>
                    {chk.candidates?.map((path) => <option key={path} value={path}>{path}</option>)}
                  </select>
                )}
                {chk.model_download && Boolean(chk.total) && (
                  <progress className="mt-1.5 w-full" aria-label="模型权重下载进度" value={chk.downloaded ?? 0} max={chk.total} />
                )}
              </div>
              <div className="shrink-0 flex items-center gap-2">
                <StatusBadge status={chk.status} />
                {chk.repair_action && <button type="button" className="studio-btn py-1 px-2 text-xs"
                  disabled={busy || pathRequired(chk)} onClick={() => void repair([chk.repair_action!])}>{chk.repair_label ?? '修复'}</button>}
                {chk.model_download && <button type="button" className="studio-btn py-1 px-2 text-xs"
                  onClick={() => void pauseDownload(chk.model_download!)}>暂停下载</button>}
                {chk.guide && <button type="button" className="studio-btn py-1 px-2 text-xs"
                  onClick={() => void showGuide(chk.guide!)}>安装说明</button>}
                {(chk.repair_action === 'install_ollama' || chk.repair_action === 'install_comfy') &&
                  <button type="button" className="studio-btn py-1 px-2 text-xs"
                    data-log-action="download-tool-archive" onClick={() => void openToolArchive(chk.id)}>下载原包</button>}
                {chk.status === 'missing_config' && ['dashscope', 'tokenhub', 'tripo', 'meshy', 'fal'].includes(chk.id) && (
                  <button type="button" className="studio-btn py-1 px-2 text-xs" onClick={() => openSettings('providers')}>配置凭据</button>
                )}
              </div>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
