import type {
  ActivityLogEntry,
  ExportLocationInfo,
  LegacyEngineStatus,
  LegacyImportedJob,
  LegacySourceSelection,
  MigrationScanResult,
  MigrationStatus,
  StructuredError,
} from '@/types/api';

interface TauriCore {
  invoke<T = unknown>(cmd: string, args?: Record<string, unknown>): Promise<T>;
  convertFileSrc(filePath: string, protocol?: string): string;
}

interface TauriWindowHandle {
  readonly label: string;
  minimize(): Promise<void>;
  toggleMaximize(): Promise<void>;
  close(): Promise<void>;
  isMaximized(): Promise<boolean>;
}

interface TauriWebviewHandle {
  setZoom(scaleFactor: number): Promise<void>;
}

interface GlobalTauri {
  core: TauriCore;
  window: { getCurrentWindow(): TauriWindowHandle };
  webview: { getCurrentWebview(): TauriWebviewHandle };
}

declare global {
  interface Window {
    __TAURI__?: GlobalTauri;
  }
}

export function isStartupWindow() {
  return window.__TAURI__?.window?.getCurrentWindow().label === 'startup';
}

export class AppError extends Error {
  readonly code: string;
  readonly retriable: boolean;
  readonly details?: Record<string, unknown>;

  constructor(message: string, code = 'unknown_error', retriable = false, details?: Record<string, unknown>) {
    super(message);
    this.name = 'AppError';
    this.code = code;
    this.retriable = retriable;
    this.details = details;
  }
}

export function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && Boolean(window.__TAURI__?.core?.invoke);
}

export function normalizeError(raw: unknown): AppError {
  if (raw instanceof AppError) return raw;
  if (raw instanceof DOMException && raw.name === 'AbortError') {
    return new AppError('请求已取消。', 'aborted', false);
  }
  if (typeof raw === 'string') {
    return new AppError(raw, 'ipc_error', false);
  }
  if (raw && typeof raw === 'object') {
    const obj = raw as Partial<StructuredError> & { message?: unknown; error?: unknown };
    const msg =
      (typeof obj.message === 'string' && obj.message) ||
      (typeof obj.error === 'string' && obj.error) ||
      '操作失败，请稍后重试。';
    const code = typeof obj.code === 'string' ? obj.code : 'ipc_error';
    const retriable = Boolean(obj.retriable);
    return new AppError(msg, code, retriable, obj.details);
  }
  return new AppError('未知错误。', 'unknown_error', false);
}

// Local route -> absolute disk path registry populated by workbench_request & operation_status
const assetPathMap = new Map<string, string>();

function registerAssets(assets?: Record<string, string> | null): void {
  if (!assets || typeof assets !== 'object') return;
  for (const [route, absPath] of Object.entries(assets)) {
    if (typeof route === 'string' && typeof absPath === 'string') {
      assetPathMap.set(route, absPath);
    }
  }
}

export function resolveMediaUrl(route: string | null | undefined): string | null {
  if (!route) return null;
  if (route.startsWith('blob:') || route.startsWith('data:') || route.startsWith('asset:') || route.startsWith('http://asset.localhost')) {
    return route;
  }
  const [cleanPath, query] = route.split('?');
  const filePath = assetPathMap.get(cleanPath);
  if (filePath && window.__TAURI__?.core?.convertFileSrc) {
    const src = window.__TAURI__.core.convertFileSrc(filePath);
    return query ? `${src}?${query}` : src;
  }
  return null;
}

export function resolveLocalFileSrc(absPath: string | null | undefined): string | null {
  if (!absPath) return null;
  if (window.__TAURI__?.core?.convertFileSrc) {
    return window.__TAURI__.core.convertFileSrc(absPath);
  }
  return null;
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new AppError('请求已取消。', 'aborted', false));
      return;
    }
    const timer = window.setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      window.clearTimeout(timer);
      reject(new AppError('请求已取消。', 'aborted', false));
    };
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

async function invokeTauri<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (!window.__TAURI__?.core?.invoke) {
    throw new AppError('当前未连接到 FableSpool Windows 客户端引擎。请通过桌面端启动应用。', 'engine_unavailable', false);
  }
  try {
    return await window.__TAURI__.core.invoke<T>(cmd, args);
  } catch (err) {
    throw normalizeError(err);
  }
}

interface OperationStartReply {
  operation_id?: string;
  value?: unknown;
  assets?: Record<string, string>;
}

interface OperationStatusReply {
  state: 'running' | 'completed';
  value?: unknown;
}

export async function waitForEngineOperation<T = unknown>(operationId: string, signal?: AbortSignal): Promise<T> {
  while (true) {
    if (signal?.aborted) {
      throw new AppError('请求已取消。', 'aborted', false);
    }
    let reply: OperationStatusReply;
    try {
      reply = await invokeTauri<OperationStatusReply>('engine_operation_status', { id: operationId });
    } catch (error) {
      if (normalizeError(error).code !== 'engine_busy') throw error;
      await sleep(750, signal);
      continue;
    }
    if (reply.state === 'completed') {
      const val = reply.value as { value?: T; assets?: Record<string, string> } | T;
      if (val && typeof val === 'object' && 'assets' in val && 'value' in val) {
        registerAssets((val as { assets?: Record<string, string> }).assets);
        return (val as { value: T }).value;
      }
      return val as T;
    }
    await sleep(400, signal);
  }
}

export async function workbenchRequest<T = unknown>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const args: Record<string, unknown> = { path, body: body === undefined ? null : body };
  const reply = await invokeTauri<OperationStartReply>('workbench_request', args);
  if (reply && typeof reply === 'object' && typeof reply.operation_id === 'string') {
    return await waitForEngineOperation<T>(reply.operation_id, signal);
  }
  if (reply && typeof reply === 'object') {
    registerAssets(reply.assets);
    if ('value' in reply) {
      return reply.value as T;
    }
  }
  return reply as T;
}

// ---------- Idempotent Job Mutations (operation_id + sessionStorage reconciliation) ----------

const inFlightMutations = new Set<string>();
const UNCERTAIN_CODES = new Set([
  'engine_busy',
  'engine_timeout',
  'engine_disconnected',
  'engine_unavailable',
  'engine_io',
  'operation_conflict',
]);

function generateHex32(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export async function mutateJob<T = unknown>(path: string, payload: Record<string, unknown>): Promise<T> {
  if (inFlightMutations.has(path)) {
    throw new AppError('该操作正在提交，请稍候。', 'operation_in_flight', false);
  }
  inFlightMutations.add(path);
  const storageKey = `fablespool.operation:${path}`;
  let operationId: string | null = null;
  let samePayload = false;

  try {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(payload)));
    const fingerprint = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
    const saved = sessionStorage.getItem(storageKey);
    const previous = saved ? (/^[a-f0-9]{32}$/.test(saved) ? { operationId: saved } :
      JSON.parse(saved) as { operationId: string; fingerprint?: string }) : null;
    operationId = previous?.operationId ?? null;
    samePayload = previous?.fingerprint === fingerprint;
    if (operationId) {
      try {
        const existing = await workbenchRequest<{ job_id: string }>(`/api/job-operations/${operationId}`);
        if (existing?.job_id) {
          sessionStorage.removeItem(storageKey);
          if (!samePayload) {
            throw new AppError(`上一次提交已建成任务 ${existing.job_id.slice(0, 8)}。请核对任务列表后再提交当前参数。`, 'operation_reconciled');
          }
          return await workbenchRequest<T>(`/api/jobs/${existing.job_id}`);
        }
      } catch (lookupErr) {
        const err = normalizeError(lookupErr);
        if (err.code !== 'not_found') {
          throw err;
        }
      }
    }
    if (!operationId || !samePayload) {
      operationId = generateHex32();
      sessionStorage.setItem(storageKey, JSON.stringify({ operationId, fingerprint }));
      samePayload = true;
    }

    const result = await workbenchRequest<T>(path, { ...payload, operation_id: operationId });
    sessionStorage.removeItem(storageKey);
    return result;
  } catch (rawErr) {
    const err = normalizeError(rawErr);
    if (operationId && samePayload && UNCERTAIN_CODES.has(err.code)) {
      try {
        const recovered = await workbenchRequest<{ job_id: string }>(`/api/job-operations/${operationId}`);
        if (recovered?.job_id) {
          sessionStorage.removeItem(storageKey);
          return await workbenchRequest<T>(`/api/jobs/${recovered.job_id}`);
        }
      } catch {
        // Keep operationId in sessionStorage so a manual retry can still reconcile safely
      }
    } else if (!UNCERTAIN_CODES.has(err.code)) {
      sessionStorage.removeItem(storageKey);
    }
    throw err;
  } finally {
    inFlightMutations.delete(path);
  }
}

// ---------- Native Tauri Commands ----------

export interface UpdateOffer {
  version: string;
  notes?: string | null;
  size?: number | null;
}

export interface UpdateProgress {
  phase: 'downloading' | 'verifying' | 'preparing';
  received?: number;
  total?: number | null;
}

export const desktopCommands = {
  checkUpdate(): Promise<{ current: string; available: UpdateOffer | null; enabled: boolean }> {
    return invokeTauri('check_update');
  },

  installUpdate(version: string): Promise<void> {
    return invokeTauri('install_update', { version });
  },

  updateProgress(): Promise<UpdateProgress | null> {
    return invokeTauri('update_progress');
  },

  async saveAsset(path: string, filename: string): Promise<{ name?: string; bytes?: number; path?: string } | null> {
    const reply = await invokeTauri<OperationStartReply | null>('save_asset', { path, filename });
    if (!reply) return null;
    if (reply.operation_id) {
      return await waitForEngineOperation(reply.operation_id);
    }
    return reply as { name?: string; bytes?: number; path?: string };
  },

  async chooseRepairModel(): Promise<{ id: string } | null> {
    const reply = await invokeTauri<OperationStartReply | null>('choose_repair_model');
    if (!reply) return null;
    if (reply.operation_id) {
      return await waitForEngineOperation<{ id: string }>(reply.operation_id);
    }
    return reply as { id: string };
  },

  async chooseTools(): Promise<{ path: string } | null> {
    return await invokeTauri<{ path: string } | null>('choose_tools');
  },

  async chooseToolArchive(): Promise<{ tool: 'ollama' | 'comfy' } | null> {
    const reply = await invokeTauri<OperationStartReply | null>('choose_tool_archive');
    return reply?.operation_id ? await waitForEngineOperation(reply.operation_id) : null;
  },

  recordActivity(events: { kind: string; area: string; section: string; action: string }[]): Promise<void> {
    return invokeTauri('record_activity', { events });
  },

  activityPreview(filters?: { component?: string; errorsOnly?: boolean; caseId?: string }): Promise<ActivityLogEntry[]> {
    return invokeTauri('activity_preview', filters);
  },

  async exportActivity(caseId?: string): Promise<{ files: number } | null> {
    const reply = await invokeTauri<OperationStartReply | null>('export_activity', { caseId });
    return reply?.operation_id ? await waitForEngineOperation(reply.operation_id) : null;
  },

  exportStartupFailure(code?: string): Promise<boolean> {
    return invokeTauri<boolean>('export_startup_failure', { code });
  },

  finishStartup(): Promise<void> {
    return invokeTauri('finish_startup');
  },

  chooseStartupFolder(tool: 'freecad' | 'ollama_models'): Promise<{ path: string } | null> {
    return invokeTauri('choose_startup_folder', { tool });
  },

  async chooseBlender(folder = false) {
    return await invokeTauri<{ path: string } | null>('choose_blender', { folder });
  },

  async openProvider(url: string): Promise<void> {
    await invokeTauri<void>('open_provider', { url });
  },

  async exportLocation(): Promise<ExportLocationInfo> {
    return await invokeTauri<ExportLocationInfo>('export_location');
  },

  async openExportLocation(): Promise<void> {
    await invokeTauri<void>('open_export_location');
  },

  async configureExportLocation(reset = false): Promise<ExportLocationInfo | null> {
    return await invokeTauri<ExportLocationInfo | null>('configure_export_location', { reset });
  },

  async migrationSource(): Promise<MigrationScanResult | null> {
    const reply = await invokeTauri<OperationStartReply | MigrationScanResult | null>('migration_source');
    return reply && 'operation_id' in reply && reply.operation_id
      ? await waitForEngineOperation<MigrationScanResult>(reply.operation_id) : reply as MigrationScanResult | null;
  },

  async migrationAction<T = MigrationStatus>(
    action: 'status' | 'start' | 'resume' | 'rollback' | 'discard',
    args?: Record<string, unknown>,
  ): Promise<T> {
    const reply = await invokeTauri<OperationStartReply | T>('migration_action', { action, args: args ?? null });
    if (reply && typeof reply === 'object' && 'operation_id' in reply && typeof reply.operation_id === 'string') {
      return await waitForEngineOperation<T>(reply.operation_id);
    }
    return reply as T;
  },

  // Legacy single-job importer commands
  async legacyEngineStatus(): Promise<LegacyEngineStatus> {
    return await invokeTauri<LegacyEngineStatus>('engine_status');
  },

  async legacyChooseSource(): Promise<LegacySourceSelection | null> {
    const reply = await invokeTauri<OperationStartReply | LegacySourceSelection | null>('choose_source');
    return reply && 'operation_id' in reply && reply.operation_id
      ? await waitForEngineOperation<LegacySourceSelection>(reply.operation_id) : reply as LegacySourceSelection | null;
  },

  async legacyImportJob(id: string): Promise<LegacyImportedJob> {
    return await invokeTauri<LegacyImportedJob>('import_job', { id });
  },

  async legacyExportZip(id: string, filename: string): Promise<{ path?: string } | null> {
    const reply = await invokeTauri<OperationStartReply | null>('export_zip', { id, filename });
    if (!reply) return null;
    if (reply.operation_id) {
      return await waitForEngineOperation<{ path?: string }>(reply.operation_id);
    }
    return reply as { path?: string };
  },

  // Window & WebView controls
  async minimizeWindow(): Promise<void> {
    await window.__TAURI__?.window?.getCurrentWindow()?.minimize();
  },
  async toggleMaximizeWindow(): Promise<void> {
    await window.__TAURI__?.window?.getCurrentWindow()?.toggleMaximize();
  },
  async closeWindow(): Promise<void> {
    await window.__TAURI__?.window?.getCurrentWindow()?.close();
  },
  async isWindowMaximized(): Promise<boolean> {
    return (await window.__TAURI__?.window?.getCurrentWindow()?.isMaximized()) ?? false;
  },
  async setWebviewZoom(zoom: number): Promise<void> {
    await window.__TAURI__?.webview?.getCurrentWebview()?.setZoom(zoom);
  },
};
