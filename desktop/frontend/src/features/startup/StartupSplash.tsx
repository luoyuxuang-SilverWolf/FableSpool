import { useEffect, useRef, useState, type CSSProperties, type FormEvent } from 'react';
import { ArrowLeft, Download, RotateCcw, Settings2 } from 'lucide-react';
import { desktopCommands, normalizeError, workbenchRequest } from '@/api/tauri';
import { usePreferencesStore } from '@/stores/preferences';
import './startup-splash.css';

interface StartupState {
  phase: 'checking' | 'configuring' | 'ready' | 'failed';
  title: string;
  case_id?: string;
  check_id?: string;
  label?: string;
  message?: string;
  error_code?: string;
  guide?: string;
  modeling_guides?: Partial<Record<'blender' | 'freecad', string>>;
  completed_checks?: number;
  total_checks?: number;
  inspected_groups?: number;
  total_groups?: number;
  downloaded?: number;
  total?: number;
  step?: string;
}

type ToolArchiveStatus = {
  tool: 'ollama' | 'comfy';
  phase: string;
  source: string;
  diagnostic_id: string;
  downloaded: number;
  total: number;
};

const checking: StartupState = { phase: 'checking', title: '正在检查运行环境' };
const temporaryErrors = new Set(['engine_busy', 'engine_timeout', 'engine_disconnected', 'engine_io']);
const archiveStages: Record<string, string> = {
  checking: '正在核对安装包', verifying: '正在校验文件', unpacking: '正在解压',
  recovering: '正在恢复工具目录', configuring: '正在配置工具', starting: '正在启动服务', completed: '正在复检',
};
const cloudFields: Record<string, [string, string, boolean][]> = {
  dashscope: [['ali_key', 'API Key', true], ['ali_url', 'HTTPS 接口地址', false], ['ali_model', '规划模型 ID', false]],
  tokenhub: [['tokenhub_key', 'API Key', true]],
  tencent: [['tencent_id', 'SecretId', true], ['tencent_key', 'SecretKey', true], ['tencent_region', '地域', false]],
  tripo: [['tripo_key', 'API Key', true]],
  meshy: [['meshy_key', 'API Key', true]],
  fal: [['fal_key', 'API Key', true]],
};

function formatSize(value: number) {
  const mb = value / 1024 ** 2;
  return mb >= 1024 ? `${(mb / 1024).toFixed(2)} GB` : `${Math.round(mb)} MB`;
}

function Progress({ state }: { state: StartupState }) {
  const total = state.step === 'downloading' ? state.total : undefined;
  const downloaded = state.downloaded ?? 0;
  const checks = state.step !== 'connecting' ? state.total_checks : undefined;
  const groups = state.phase === 'checking' ? state.total_groups : undefined;
  const fraction = state.phase === 'ready' ? 1 : total ? Math.min(1, downloaded / total)
    : groups ? (state.inspected_groups ?? 0) / groups
    : checks && (state.phase === 'checking' || state.phase === 'failed')
      ? (state.completed_checks ?? 0) / checks : undefined;
  const percent = fraction === undefined ? undefined : Math.round(fraction * 100);

  return (
    <div className="startup-splash__progress">
      <div className="startup-splash__track" role="progressbar" aria-label={state.title} aria-valuenow={percent}>
        <div className="startup-splash__bar" data-indeterminate={fraction === undefined && state.phase !== 'failed'}
          style={{ '--startup-progress': fraction ?? 0 } as CSSProperties} />
      </div>
      <div className="startup-splash__progress-text">
        {total ? <><span>{formatSize(downloaded)} / {formatSize(total)}</span><span>{percent}%</span></>
          : groups ? <span>已检查 {state.inspected_groups ?? 0} / {groups} 组</span>
          : checks && (state.phase === 'checking' || state.phase === 'failed')
            ? <span>已通过 {state.completed_checks ?? 0} / {checks} 项</span>
            : state.step === 'downloading' && downloaded > 0 ? <span>已下载 {formatSize(downloaded)}</span> : null}
      </div>
    </div>
  );
}

export function StartupSplash() {
  const dialog = useRef<HTMLElement>(null);
  const recovery = useRef<HTMLDivElement>(null);
  const [state, setState] = useState(checking);
  const [attempt, setAttempt] = useState({ count: 0, comfyPackage: '' });
  const [manual, setManual] = useState(false);
  const [busy, setBusy] = useState<'manual' | 'archive' | 'export' | null>(null);
  const [manualProgress, setManualProgress] = useState<StartupState | null>(null);
  const [result, setResult] = useState<{ message: string; caseId?: string }>();
  const [variant, setVariant] = useState('nvidia_cu126');
  const { phase, title } = manualProgress ?? state;
  const failed = state.phase === 'failed';
  const fields = cloudFields[state.check_id ?? ''];

  useEffect(() => { dialog.current?.focus(); }, []);
  useEffect(() => { if (manual) recovery.current?.focus(); }, [manual]);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    let transient = 0;
    const prefs = usePreferencesStore.getState();
    const request = {
      mode: prefs.defaultMode, kind: prefs.defaultKind, retry: attempt.count > 0,
      local_model: prefs.defaultLocalModel || null, cloud_model: prefs.defaultCloudModel || null,
      comfy_package: attempt.comfyPackage || null,
    };

    async function refresh(begin = false) {
      try {
        const next = await workbenchRequest<StartupState>('/api/startup', begin ? request : undefined);
        if (!active) return;
        transient = 0;
        setState(next);
        if (next.phase === 'ready') {
          const delay = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 140;
          timer = window.setTimeout(() => {
            void desktopCommands.finishStartup().catch((error) => {
              if (!active) return;
              const failure = normalizeError(error);
              setState({ ...next, phase: 'failed', title: '启动未完成', message: failure.message, error_code: failure.code });
            });
          }, delay);
        } else if (next.phase !== 'failed') {
          timer = window.setTimeout(() => void refresh(), 500);
        }
      } catch (error) {
        if (!active) return;
        const failure = normalizeError(error);
        if (++transient <= 3 && temporaryErrors.has(failure.code)) {
          timer = window.setTimeout(() => void refresh(begin), 800);
        } else {
          setState((previous) => ({ ...previous, phase: 'failed', title: '启动未完成',
            message: failure.message, error_code: failure.code }));
        }
      }
    }

    timer = window.setTimeout(() => void refresh(true), 0);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [attempt]);

  useEffect(() => {
    if (busy !== 'archive') return;
    let active = true;
    let timer: number | undefined;
    async function poll() {
      try {
        const progress = await workbenchRequest<ToolArchiveStatus | null>('/api/diagnostics/tool-install');
        if (active && progress?.source === 'import' && archiveStages[progress.phase] && progress.phase !== 'completed') {
          setManualProgress({
            phase: 'configuring', title: archiveStages[progress.phase],
            step: progress.phase, downloaded: progress.downloaded, total: progress.total,
          });
        }
      } catch {
        // The import command reports the final error and its diagnostic ID.
      }
      if (active) timer = window.setTimeout(() => void poll(), 500);
    }
    timer = window.setTimeout(() => void poll(), 500);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [busy]);

  function retry(comfyPackage = attempt.comfyPackage) {
    setManual(false);
    setManualProgress(null);
    setResult(undefined);
    setState(checking);
    setAttempt((current) => ({ count: current.count + 1, comfyPackage }));
  }

  function reportError(error: unknown) {
    const failure = normalizeError(error);
    const id = failure.details?.diagnostic_id;
    setResult({ message: failure.message, caseId: typeof id === 'string' ? id : undefined });
  }

  async function configure(action: () => Promise<unknown>, kind: 'manual' | 'archive' = 'manual') {
    setBusy(kind);
    setResult(undefined);
    try {
      if (await action()) retry();
    } catch (error) {
      reportError(error);
    } finally {
      setManualProgress(null);
      setBusy(null);
    }
  }

  function saveCloud(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = Object.fromEntries([...new FormData(event.currentTarget)].filter(([, value]) => String(value).trim()));
    if (!Object.keys(values).length) return;
    void configure(() => workbenchRequest('/api/cloud-settings', { provider: state.check_id, values }));
  }

  async function exportLogs() {
    setBusy('export');
    const caseId = result?.caseId ?? state.case_id;
    setResult(undefined);
    try {
      let saved;
      if (caseId) {
        try {
          saved = await desktopCommands.exportActivity(caseId);
        } catch (error) {
          const failure = normalizeError(error);
          if (!temporaryErrors.has(failure.code) && failure.code !== 'engine_unavailable') throw error;
          saved = await desktopCommands.exportStartupFailure(failure.code);
        }
      } else {
        saved = await desktopCommands.exportStartupFailure(state.error_code);
      }
      if (saved) setResult({ message: '日志已导出', caseId });
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(null);
    }
  }

  const check = state.check_id;
  const modelingTool = check === 'blender' || check === 'freecad';
  const comfy = check === 'comfy' || check === 'comfy_model' || check === 'workflow';
  const archive = check === 'tools' || check === 'ollama' || comfy;

  return (
    <section ref={dialog} className="startup-splash" data-phase={phase} data-manual={manual}
      aria-labelledby="startup-wordmark" tabIndex={-1}
      onKeyDown={(event) => { if (event.key === 'Escape' && manual && !busy) setManual(false); }}>
      <div className="startup-splash__light" aria-hidden="true" />
      <div className="startup-splash__content">
        <h1 id="startup-wordmark" className="startup-splash__wordmark">FableSpool</h1>
        <div className="startup-splash__status" role="status">
          <h2>{manual && !manualProgress ? state.label ?? '手动配置' : title}</h2>
          {failed && !manualProgress && <p>{state.message}</p>}
        </div>
        <Progress state={manualProgress ?? state} />
        {failed && (
          <div className="startup-splash__recovery" ref={recovery} tabIndex={-1}>
            {manual && (
              <div className="startup-splash__options">
                {fields ? (
                  <form onSubmit={saveCloud} className="startup-splash__form">
                    {fields.map(([key, label, secret]) => (
                      <input key={key} name={key} type={secret ? 'password' : 'text'}
                        aria-label={label} placeholder={label} autoComplete="off" maxLength={512} disabled={!!busy} />
                    ))}
                    <button type="submit" data-primary disabled={!!busy}>保存并复检</button>
                  </form>
                ) : (
                  <>
                    {state.error_code === 'startup_gpu_selection' && (
                      <div className="startup-splash__form">
                        <select aria-label="ComfyUI 显卡版本" value={variant} disabled={!!busy}
                          onChange={(event) => setVariant(event.target.value)}>
                          <option value="nvidia_cu126">NVIDIA · CUDA 12.6</option>
                          <option value="nvidia">NVIDIA · 默认版</option>
                          <option value="amd">AMD</option>
                          <option value="intel">Intel</option>
                        </select>
                        <button type="button" data-primary disabled={!!busy} onClick={() => retry(variant)}>下载并配置</button>
                      </div>
                    )}
                    <div className="startup-splash__actions">
                      {modelingTool && <button type="button" data-primary disabled={!!busy}
                        onClick={() => void configure(() => desktopCommands.chooseBlender(true))}>选择 Blender 文件夹</button>}
                      {modelingTool && <button type="button" disabled={!!busy}
                        onClick={() => void configure(() => desktopCommands.chooseStartupFolder('freecad'))}>选择 FreeCAD 文件夹</button>}
                      {check === 'ollama_model' && <button type="button" disabled={!!busy}
                        onClick={() => void configure(() => desktopCommands.chooseStartupFolder('ollama_models'))}>选择模型文件夹</button>}
                      {(archive || check === 'ollama_model' || !check) && <button type="button" disabled={!!busy}
                        onClick={() => void configure(desktopCommands.chooseTools)}>选择工具目录</button>}
                      {archive && <button type="button" disabled={!!busy}
                        onClick={() => void configure(desktopCommands.chooseToolArchive, 'archive')}>导入官方安装包</button>}
                      {!modelingTool && state.guide && <button type="button" disabled={!!busy} onClick={() =>
                        void configure(() => desktopCommands.openProvider(state.guide!))}>安装说明</button>}
                    </div>
                    {modelingTool && <div className="startup-splash__actions startup-splash__guides">
                      {(['blender', 'freecad'] as const).map((tool) => {
                        const guide = state.modeling_guides?.[tool];
                        return guide && <button key={tool} type="button" disabled={!!busy}
                          onClick={() => void configure(() => desktopCommands.openProvider(guide))}>
                          {tool === 'blender' ? 'Blender' : 'FreeCAD'} 安装说明
                        </button>;
                      })}
                    </div>}
                  </>
                )}
              </div>
            )}
            <div className="startup-splash__actions">
              {manual ? <button type="button" disabled={!!busy} onClick={() => setManual(false)}>
                <ArrowLeft size={13} />返回</button>
                : <button type="button" data-primary disabled={!!busy} onClick={() => setManual(true)}>
                  <Settings2 size={13} />手动配置</button>}
              <button type="button" disabled={!!busy} onClick={() => void exportLogs()}>
                <Download size={13} />{busy === 'export' ? '正在导出…' : '导出日志'}</button>
              <button type="button" disabled={!!busy} onClick={() => retry()}>
                <RotateCcw size={13} />重新检查</button>
            </div>
            {result && <p role="status">{result.message}</p>}
          </div>
        )}
      </div>
    </section>
  );
}
