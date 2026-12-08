import { useEffect, useState } from 'react';
import {
  Boxes,
  CheckCircle2,
  Cpu,
  Download,
  FlaskConical,
  HelpCircle,
  Loader2,
  Pause,
  SearchCheck,
  Trash2,
} from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { normalizeError, workbenchRequest } from '@/api/tauri';
import { queryKeys, useLocalModels, usePlanningModel } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';
import { Switch } from '@/components/ui/Switch';
import { DiagnosticActions } from '@/components/ui/DiagnosticActions';
import { StatusBadge } from '@/components/ui/StatusBadge';
import type { LocalModelRecord, PlanningModelStatus } from '@/types/api';

function formatBytes(bytes?: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let val = bytes;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i += 1;
  }
  return `${val.toFixed(i >= 2 ? 2 : 0)} ${units[i]}`;
}

function modelRepoSubtitle(id: string, fallback?: string): string {
  if (id.includes('turbo')) return 'Comfy-Org/Hunyuan-3D-2.0 · Turbo 20-step';
  if (id.includes('hunyuan') || id.includes('standard')) return 'Comfy-Org/Hunyuan-3D-2.0 · Standard 50-step';
  if (id.includes('triposr')) return 'stabilityai/TripoSR · CUDA PyTorch';
  if (id.includes('triposg')) return 'VAST-AI-Research/TripoSG · Experimental';
  return fallback ?? id;
}

function PlanningModelCard() {
  const qc = useQueryClient();
  const openSettings = useLayoutStore((s) => s.openSettings);
  const { data, error, isFetching, refetch } = usePlanningModel();
  const [submitting, setSubmitting] = useState(false);
  const [failure, setFailure] = useState('');
  const active = data?.phase === 'starting' || data?.phase === 'downloading' || data?.phase === 'verifying';
  const status = data?.installed && !active ? 'ready' : active ? data.phase! : data?.phase === 'failed' ? 'failed' : data?.service === 'ready' ? 'missing' : 'unmeasured';
  const message = failure || (error ? normalizeError(error).message : data?.error);

  const download = async () => {
    setSubmitting(true);
    setFailure('');
    try {
      const state = await workbenchRequest<PlanningModelStatus>('/api/local-models/planning', { action: 'download' });
      qc.setQueryData(queryKeys.planningModel, state);
    } catch (error) {
      setFailure(normalizeError(error).message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section aria-label="本地规划模型" className="lg:col-span-2 rounded-[16px] bg-[var(--surface-1)] border border-[var(--border)] p-5 flex flex-col gap-4">
      <div className="flex items-start gap-3.5">
        <div className="w-11 h-11 rounded-[12px] bg-[var(--surface-2)] flex items-center justify-center shrink-0 text-[var(--ink-soft)]">
          <Cpu className="w-4 h-4" aria-hidden="true" />
        </div>
        <div className="min-w-0 flex-1">
          <h3 className="font-semibold text-[var(--ink)]">本地规划模型</h3>
          {data && <p className="mt-1 text-xs text-[var(--muted)] break-all">{data.model} · Ollama 官方模型库</p>}
          <div className="mt-2 flex items-center gap-2 text-xs text-[var(--muted)]">
            Ollama 服务 <StatusBadge status={data?.service ?? 'unmeasured'} />
          </div>
        </div>
        <StatusBadge status={status} customLabel={data?.installed && !active ? '模型已安装' : undefined} />
      </div>
      {active && (
        <div className="flex flex-col gap-1.5 text-xs text-[var(--muted)]" aria-live="polite">
          {data.source === 'official_fallback' && <span>正在使用备用下载连接获取 Ollama 官方文件</span>}
          {Boolean(data.total) ? `${formatBytes(data.downloaded)} / ${formatBytes(data.total)}` :
            data.phase === 'starting' ? '正在连接 Ollama 服务' : data.phase === 'verifying' ? '正在确认模型可用' : '正在连接模型仓库'}
          <progress className="w-full" aria-label="规划模型下载进度" max={data.total || 1} value={data.total ? data.downloaded ?? 0 : undefined} />
        </div>
      )}
      {message && <p className="text-xs text-[var(--danger)]" role="status">{message}</p>}
      {data?.phase === 'failed' && data.diagnostic_id && <DiagnosticActions caseId={data.diagnostic_id} />}
      <div className="flex flex-wrap items-center gap-2">
        {data && !data.installed && (
          <button type="button" className="studio-btn px-3 py-1.5 text-xs" disabled={active || submitting}
            onClick={() => void download()}><Download className="w-3.5 h-3.5" />{data.phase === 'failed' ? '重试下载' : '下载规划模型'}</button>
        )}
        <button type="button" className="studio-btn px-3 py-1.5 text-xs" disabled={isFetching || submitting}
          onClick={() => { setFailure(''); void refetch(); }}><SearchCheck className="w-3.5 h-3.5" />重新检测</button>
        {data && data.service !== 'ready' && (
          <button type="button" className="studio-btn px-3 py-1.5 text-xs" onClick={() => openSettings('tools')}>配置 Ollama</button>
        )}
      </div>
    </section>
  );
}

// Exact 2-column card grid layout matching Reference Image #3
export function LocalModelsSection() {
  const qc = useQueryClient();
  const confirm = useLayoutStore((s) => s.confirm);
  const pushToast = useLayoutStore((s) => s.pushToast);

  const downloadSource = usePreferencesStore((s) => s.downloadSource);
  const hardwareAccel = usePreferencesStore((s) => s.hardwareAccelerationHint);
  const setPreference = usePreferencesStore((s) => s.setPreference);

  const { data, isLoading } = useLocalModels();
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const installation = data?.models.map((model) => `${model.id}:${model.managed ? model.state === 'ready' : model.installed}`).join(',');
  useEffect(() => {
    if (installation) void qc.invalidateQueries({ queryKey: queryKeys.config });
  }, [installation, qc]);

  const runModelAction = async (
    model: LocalModelRecord,
    action: 'download' | 'pause' | 'delete' | 'probe' | 'smoke',
  ) => {
    if (action === 'delete') {
      const ok = await confirm({
        title: `删除模型权重：${model.label}`,
        message: `预计释放 ${formatBytes(model.release_bytes)}。将删除以下文件：\n${model.remove_files?.join('\n') ?? ''}`,
        confirmLabel: '确认删除',
        danger: true,
      });
      if (!ok) return;
    } else if (action === 'smoke') {
      const ok = await confirm({
        title: `GPU 试跑验证：${model.label}`,
        message: '将启动本地推理环境并执行一次最小几何生成测试，可能需要 1–3 分钟。是否继续？',
        confirmLabel: '开始试跑',
      });
      if (!ok) return;
    }

    const key = `${model.id}:${action}`;
    setBusyKey(key);
    try {
      const body: Record<string, unknown> = {};
      if (action === 'download') body.source = downloadSource;
      if (action === 'delete' && model.remove_token) body.confirmation = model.remove_token;
      await workbenchRequest(`/api/local-models/${model.id}/${action}`, body);
      await qc.invalidateQueries({ queryKey: queryKeys.localModels });
      await qc.invalidateQueries({ queryKey: queryKeys.config });
      pushToast({ kind: 'success', title: `${model.label} · 操作已提交` });
    } catch (err) {
      pushToast({ kind: 'error', title: '模型操作失败', detail: normalizeError(err).message });
    } finally {
      setBusyKey(null);
    }
  };

  const sources = data?.sources ?? { auto: '自动选择（HF → 魔搭 → 镜像）' };
  const models = data?.models ?? [];

  return (
    <div className="space-y-5">
      {/* Header Row — Exact match to Image #3 */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-2">
          <h2 className="text-[16px] font-semibold text-[var(--ink)]">本地模型</h2>
          <span
            title="下载后的模型权重保存在本机 tools 目录，通过 SHA-256 校验后即可离线运行"
            className="text-[var(--muted)] cursor-help"
          >
            <HelpCircle className="w-4 h-4" />
          </span>
        </div>

        <div className="flex items-center gap-4">
          <select
            value={downloadSource}
            onChange={(e) => setPreference('downloadSource', e.target.value)}
            className="studio-select w-48 py-1.5 text-xs"
            title="权重下载源"
          >
            {Object.entries(sources).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>

          <div className="flex items-center gap-2 text-xs text-[var(--ink-soft)]">
            <span>硬件加速</span>
              <span title="为 3D 视窗选择高性能图形设备，模型推理由各自的引擎配置决定" className="text-[var(--muted)]">
              <HelpCircle className="w-3.5 h-3.5" />
            </span>
            <Switch
              checked={hardwareAccel}
              onChange={(v) => setPreference('hardwareAccelerationHint', v)}
            />
          </div>
        </div>
      </div>

      {isLoading && (
        <div className="py-12 text-center text-xs text-[var(--muted)]">正在读取本机模型状态...</div>
      )}

      {/* 2-Column Card Grid — Exact match to Image #3 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <PlanningModelCard />
        {models.map((m) => {
          const isDownloading = m.state === 'downloading' || m.state === 'verifying' || m.state === 'pausing';
          const ready = m.managed ? m.state === 'ready' : Boolean(m.installed);
          const validation = m.readiness;
          const actionBusy = Boolean(busyKey || validation?.phase);
          const pct = m.total_bytes ? Math.min(100, Math.round(100 * (m.current_bytes ?? 0) / m.total_bytes)) : 0;

          return (
            <div
              key={m.id}
              className="rounded-[16px] bg-[var(--surface-1)] border border-[var(--border)] p-5 flex flex-col justify-between gap-4"
            >
              {/* Top Icon + Title + Repo Subtitle */}
              <div className="flex items-start gap-3.5">
                <div className="w-11 h-11 rounded-[12px] bg-[var(--surface-2)] flex items-center justify-center shrink-0 text-[var(--ink-soft)]">
                  {m.id.includes('tripo') ? <Cpu className="w-5 h-5" /> : <Boxes className="w-5 h-5" />}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-[14px] font-semibold text-[var(--ink)] truncate">{m.label}</h3>
                    {ready && (
                      <span className="inline-flex items-center gap-1 text-[11px] text-[var(--ok)] shrink-0">
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        已安装
                      </span>
                    )}
                  </div>
                  <p className="text-xs font-mono-num text-[var(--muted)] mt-0.5 truncate">
                    {modelRepoSubtitle(m.id, m.description)}
                  </p>
                  <div className="mt-2 flex items-center gap-2 text-[11px] text-[var(--muted)]">
                    <span className={validation?.weights === 'passed' ? 'text-[var(--ok)]' : ''}>
                      ● {validation?.weights === 'passed' ? '权重已校验' : validation?.weights === 'failed' ? '权重校验失败' : ready ? '文件已就绪' : m.installation ?? '待下载'}
                    </span>
                    <span className={validation?.environment === 'passed' ? 'text-[var(--ok)]' : ''}>
                      ● 环境{validation?.environment === 'passed' ? '就绪' : validation?.environment === 'failed' ? '检查失败' : '待检测'}
                    </span>
                    {validation?.smoke === 'passed' && <span className="text-[var(--ok)]">● 试跑通过</span>}
                    {validation?.smoke === 'failed' && <span className="text-[var(--danger)]">● 试跑失败</span>}
                  </div>
                </div>
              </div>

              {/* Progress / Error Feedback */}
              {isDownloading && (
                <div className="space-y-1.5">
                  <div className="flex justify-between text-[11px] font-mono-num text-[var(--muted)]">
                    <span>{m.state === 'verifying' ? '正在校验权重…' : m.state === 'pausing' ? '正在暂停…' : '正在下载权重…'}</span>
                    <span>
                      {formatBytes(m.current_bytes)} / {formatBytes(m.total_bytes)} ({pct}%)
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full bg-[var(--surface-2)] overflow-hidden">
                    <div className="h-full bg-[var(--accent)] transition-all" style={{ width: `${pct}%` }} />
                  </div>
                </div>
              )}

              {m.error && <p className="text-xs text-[var(--danger)] leading-relaxed">{m.error}</p>}
              {m.error && m.diagnostic_id && <DiagnosticActions caseId={m.diagnostic_id} />}
              {validation?.message && <p className="text-xs text-[var(--ink-soft)]">{validation.message}</p>}

              {/* Bottom Full-Width Action Bar — Exact match to Image #3 */}
              {isDownloading ? (
                <button
                  type="button"
                  disabled={actionBusy || m.state === 'pausing'}
                  onClick={() => runModelAction(m, 'pause')}
                  className="studio-btn w-full py-2 rounded-[10px] text-xs"
                >
                  <Pause className="w-3.5 h-3.5" />
                  <span>暂停下载</span>
                </button>
              ) : (
                <div className="flex items-center gap-2">
                  {m.managed && !ready ? (
                <button
                  type="button"
                  disabled={actionBusy || m.state === 'unavailable' || m.state === 'conflict' || (downloadSource !== 'auto' && !m.available_sources?.includes(downloadSource))}
                  onClick={() => runModelAction(m, 'download')}
                  className="studio-btn flex-1 py-2 rounded-[10px] text-xs"
                >
                  {busyKey === `${m.id}:download` ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Download className="w-3.5 h-3.5" />
                  )}
                  <span>{m.state === 'paused' ? '继续下载' : '下载'}</span>
                </button>
                  ) : <>
                  <button
                    type="button"
                    disabled={actionBusy}
                    onClick={() => runModelAction(m, 'probe')}
                    className="studio-btn flex-1 py-2 rounded-[10px] text-xs"
                  >
                    {busyKey === `${m.id}:probe` || validation?.phase === 'probe' ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <SearchCheck className="w-3.5 h-3.5" />
                    )}
                    <span>探测环境</span>
                  </button>
                  <button
                    type="button"
                    disabled={actionBusy || !ready || m.used}
                    onClick={() => runModelAction(m, 'smoke')}
                    className="studio-btn flex-1 py-2 rounded-[10px] text-xs"
                  >
                    {busyKey === `${m.id}:smoke` || validation?.phase === 'smoke' ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <FlaskConical className="w-3.5 h-3.5" />
                    )}
                    <span>试跑</span>
                  </button>
                  </>}
                  {m.remove_token && (
                    <button
                      type="button"
                      disabled={actionBusy || m.used}
                      onClick={() => runModelAction(m, 'delete')}
                      className="studio-btn p-2 rounded-[10px] text-[var(--muted)] hover:text-[var(--danger)]"
                      title={m.used ? '权重正在被生产队列使用' : '删除本地权重或未完成的下载'}
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
