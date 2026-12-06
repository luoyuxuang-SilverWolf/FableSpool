import { useEffect, useState } from 'react';
import { FolderSearch, Loader2, Stethoscope, Wrench } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { desktopCommands, normalizeError, workbenchRequest } from '@/api/tauri';
import { queryKeys } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { BrandAvatar } from '@/components/ui/BrandAvatar';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { StatusBadge } from '@/components/ui/StatusBadge';
import type { DiagnosticsResponse, ExecutionMode, TaskKind } from '@/types/api';
import { useGenerationModels } from '@/features/generate/generationModels';
import { useGenerateDraftStore } from '@/stores/generateDraft';

interface ToolInstallProgress {
  tool: 'ollama' | 'comfy' | 'blender';
  phase: 'checking' | 'downloading' | 'unpacking' | 'configuring';
  downloaded: number;
  total: number;
}

const TOOL_NAMES = { ollama: 'Ollama', comfy: 'ComfyUI', blender: 'Blender' };
const INSTALL_PHASE = { checking: '核对下载信息', downloading: '下载中', unpacking: '解压中', configuring: '配置中' };

export function EnvironmentSection() {
  const qc = useQueryClient();
  const { config, localModels, cloudModels, activeLocalModel, activeCloudModel } = useGenerationModels();
  const pushToast = useLayoutStore((s) => s.pushToast);
  const openSettings = useLayoutStore((s) => s.openSettings);

  const [mode, setMode] = useState<ExecutionMode>(() => useGenerateDraftStore.getState().mode);
  const [kind, setKind] = useState<TaskKind>(() => useGenerateDraftStore.getState().kind);
  const [localModel, setLocalModel] = useState('');
  const [cloudModel, setCloudModel] = useState('');
  const [checking, setChecking] = useState(false);
  const [repairing, setRepairing] = useState(false);
  const [pickingTools, setPickingTools] = useState(false);
  const [comfyPackage, setComfyPackage] = useState('nvidia_cu126');
  const [toolProgress, setToolProgress] = useState<ToolInstallProgress | null>(null);
  const [candidates, setCandidates] = useState<Record<string, string>>({});
  const [result, setResult] = useState<DiagnosticsResponse | null>(null);
  const selectedLocal = localModel || activeLocalModel?.id || '';
  const selectedCloud = cloudModel || activeCloudModel?.id || '';
  const busy = checking || repairing || pickingTools;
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

  const runDiagnostics = async () => {
    setChecking(true);
    setResult(null);
    setCandidates({});
    try {
      setResult(await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics?${scenario}`));
    } catch (err) {
      pushToast({ kind: 'error', title: '环境诊断失败', detail: normalizeError(err).message });
    } finally {
      setChecking(false);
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
        setResult(next);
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
  }, [busy, downloading, qc, scenario]);

  useEffect(() => {
    if (!repairing) return;
    const controller = new AbortController();
    let timer: number;
    const refresh = async () => {
      try {
        const progress = await workbenchRequest<ToolInstallProgress | null>(
          '/api/diagnostics/tool-install', undefined, controller.signal);
        if (!controller.signal.aborted) setToolProgress(progress);
      } catch {
        if (!controller.signal.aborted) setToolProgress(null);
      }
      if (!controller.signal.aborted) timer = window.setTimeout(refresh, 1000);
    };
    void refresh();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [repairing]);

  const repair = async (actions: string[], checked = result) => {
    setRepairing(true);
    try {
      const currentPaths = Object.fromEntries((checked?.checks ?? []).flatMap((item) =>
        item.candidates?.includes(candidates[item.id]) ? [[item.id, candidates[item.id]]] : []));
      const updated = await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics/repair?${scenario}`, {
        actions, candidates: currentPaths, comfy_package: comfyPackage,
      });
      setResult(updated);
      await qc.invalidateQueries({ queryKey: queryKeys.config });
      await qc.invalidateQueries({ queryKey: queryKeys.localModels });
      for (const [id, message] of Object.entries(updated.repair_errors ?? {})) {
        pushToast({ kind: 'error', title: updated.checks.find((item) => item.id === id)?.label ?? '修复失败', detail: message });
      }
    } catch (error) {
      pushToast({ kind: 'error', title: '环境修复失败', detail: normalizeError(error).message });
    } finally {
      setToolProgress(null);
      setRepairing(false);
    }
  };

  const configureTools = async (blenderOnly = false) => {
    setChecking(true);
    try {
      const checked = await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics?` + scenario);
      setResult(checked);
      const ids = blenderOnly ? ['blender'] : ['blender', 'ollama', 'comfy'];
      const actions = checked.checks.flatMap((item) =>
        ids.includes(item.id) && item.repair_action && !pathRequired(item) &&
        (!blenderOnly || item.repair_action === 'blender') ? [item.repair_action] : []);
      if (actions.length > 0) await repair(actions, checked);
    } catch (error) {
      pushToast({ kind: 'error', title: '工具配置失败', detail: normalizeError(error).message });
    } finally {
      setChecking(false);
    }
  };

  const chooseBlender = async () => {
    setPickingTools(true);
    try {
      if (await desktopCommands.chooseBlender()) {
        setResult(await workbenchRequest<DiagnosticsResponse>(`/api/diagnostics?` + scenario));
        await qc.invalidateQueries({ queryKey: queryKeys.config });
        pushToast({ kind: 'success', title: 'Blender 已配置' });
      }
    } catch (error) {
      pushToast({ kind: 'error', title: 'Blender 配置失败', detail: normalizeError(error).message });
    } finally {
      setPickingTools(false);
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
    setPickingTools(true);
    try {
      const picked = await desktopCommands.chooseTools();
      if (picked?.path) {
        setResult(null);
        await qc.invalidateQueries({ queryKey: queryKeys.config });
        await qc.invalidateQueries({ queryKey: queryKeys.localModels });
        await qc.invalidateQueries({ queryKey: queryKeys.migrationStatus });
        pushToast({ kind: 'success', title: '工具目录已更新', detail: picked.path });
      }
    } catch (err) {
      pushToast({ kind: 'error', title: '选择工具目录失败', detail: normalizeError(err).message });
    } finally {
      setPickingTools(false);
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
              onChange={(value) => { if (!busy) { setMode(value); setResult(null); } }}
              options={[
                { value: 'local', label: '本地模式' },
                { value: 'cloud_api', label: 'API 模式' },
              ]}
            />
            <SegmentedControl<TaskKind>
              value={kind}
              onChange={(value) => { if (!busy) { setKind(value); setResult(null); } }}
              options={[
                { value: 'figurine', label: '手办' },
                { value: 'dimension', label: '尺寸件' },
              ]}
            />
            <button
              type="button"
              disabled={busy || (mode === 'cloud_api' && kind === 'figurine' && !selectedCloud)}
              onClick={runDiagnostics}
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
              disabled={busy} value={comfyPackage} onChange={(event) => setComfyPackage(event.target.value)}>
              <option value="nvidia_cu126">NVIDIA · CUDA 12.6</option>
              <option value="nvidia">NVIDIA · CUDA 13</option>
              <option value="amd">AMD</option>
              <option value="intel">Intel</option>
            </select>}
            <button type="button" className="studio-btn py-1.5 px-3 text-xs" disabled={busy}
              onClick={() => void configureTools()}>{busy ? '处理中…' : '一键配置（按需下载）'}</button>
          </div>
        </div>}

        {toolProgress && <div className="settings-row" role="status">
          <span className="text-xs text-[var(--ink)]">{TOOL_NAMES[toolProgress.tool]} · {INSTALL_PHASE[toolProgress.phase]}</span>
          {toolProgress.phase === 'downloading' && toolProgress.total > 0 && <div className="flex items-center gap-2 text-xs">
            <progress aria-label="工具下载进度" value={toolProgress.downloaded} max={toolProgress.total} />
            <span>{Math.floor(toolProgress.downloaded * 100 / toolProgress.total)}%</span>
          </div>}
        </div>}

        {kind === 'figurine' && <div className="settings-row">
          <label htmlFor="diagnostic-model" className="text-[13.5px] text-[var(--ink)]">诊断模型</label>
          <select id="diagnostic-model" className="studio-select max-w-72 px-2 py-1.5 text-xs" disabled={busy}
            value={mode === 'local' ? selectedLocal : selectedCloud} onChange={(event) => {
              (mode === 'local' ? setLocalModel : setCloudModel)(event.target.value);
              setResult(null);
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
              <div className="text-xs text-[var(--muted)]">要求 Blender 4.3+，可识别本机安装或手动选择路径。</div>
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <StatusBadge status={result?.checks.find((check) => check.id === 'blender')?.status ?? (config?.blender ? 'ready' : 'missing_config')}
              customLabel={!result?.checks.some((check) => check.id === 'blender') && config?.blender ? '已找到工具' : undefined} />
            <button type="button" className="studio-btn py-1 px-2 text-xs" disabled={busy}
              onClick={() => void configureTools(true)}>自动配置</button>
            <button type="button" className="studio-btn py-1 px-2 text-xs" disabled={busy}
              onClick={() => void chooseBlender()}>选择 Blender</button>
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
                {(chk.candidates?.length ?? 0) > 1 && (
                  <select className="studio-select mt-2 w-full text-xs" aria-label={`选择 ${chk.label} 路径`}
                    disabled={busy} value={candidates[chk.id] ?? ''} onChange={(event) => {
                      setCandidates((old) => ({ ...old, [chk.id]: event.target.value }));
                    }}>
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
