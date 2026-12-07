import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  Loader2,
  RefreshCw,
  Terminal,
  Wrench,
} from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { desktopCommands, mutateJob, normalizeError, workbenchRequest } from '@/api/tauri';
import { queryKeys } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { DiagnosticActions } from '@/components/ui/DiagnosticActions';
import { usePreferencesStore } from '@/stores/preferences';
import { Switch } from '@/components/ui/Switch';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { progressTime } from '@/components/ui/progressTime';
import type { JobAction, JobDetail, JobLiveState } from '@/types/api';
import { confirmCloudJobAction, jobActionEnabled, jobFailureReason } from './jobActions';

interface Props {
  job: JobDetail | null;
  live: JobLiveState | null;
  tab: 'live' | 'assets';
}

export function TaskInspectorPanel({ job, live, tab }: Props) {
  const qc = useQueryClient();
  const pushToast = useLayoutStore((s) => s.pushToast);
  const setSelectedJobId = useLayoutStore((s) => s.setSelectedJobId);
  const setGenerateTab = useLayoutStore((s) => s.setGenerateTab);
  const setArea = useLayoutStore((s) => s.setArea);
  const setSelectedRepairId = useLayoutStore((s) => s.setSelectedRepairId);
  const setRepairTab = useLayoutStore((s) => s.setRepairTab);

  const followLog = usePreferencesStore((s) => s.followLog);
  const setPreference = usePreferencesStore((s) => s.setPreference);
  const enabled = usePreferencesStore((s) => s.enabledProviders);

  const logEndRef = useRef<HTMLDivElement | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [reportOpen, setReportOpen] = useState(true);
  const lastEvent = live?.events.at(-1);

  useEffect(() => {
    if (tab === 'live' && followLog) {
      logEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  }, [tab, followLog, lastEvent?.id, lastEvent?.at]);

  if (!job) {
    return (
      <div className="h-full flex flex-col items-center justify-center p-6 text-center text-xs text-[var(--muted)]">
        <Terminal className="w-6 h-6 mb-2 opacity-45" />
        <p>在任务列表中选择一条记录，或切回「新建」面板提交任务。</p>
      </div>
    );
  }

  const report = job.quality_report ?? job.precision_report ?? null;
  const isAttention =
    job.status === 'failed' || job.status === 'blocked' || Boolean(job.migration?.held);
  const failureReason = jobFailureReason(job);

  const formatActionLabel = (action: JobAction): string => {
    if (action.id === 'retry') {
      if (action.confirmation === 'paid') return '确认付费重试';
      if (action.confirmation === 'import') return '恢复挂起任务';
      return '恢复任务';
    }
    if (action.id === 'clone_local') return '按高精度重新创建';
    if (action.id === 'clone_tokenhub') return '用 TokenHub 重跑';
    if (action.id === 'clone_compare') return `用 ${action.model} 对照生成`;
    return job.request.mode === 'local' ? '换云端模式重跑' : '换本地模式重跑';
  };

  const handleAction = async (action: JobAction) => {
    const key = `${action.id}:${action.model ?? ''}`;
    if (busyAction || !jobActionEnabled(action, enabled)) return;
    const retrying = action.id === 'retry';
    setBusyAction(key);
    try {
      const confirmed = await confirmCloudJobAction(action, job, formatActionLabel(action));
      if (!confirmed) return;
      const body: Record<string, unknown> = { ...confirmed };
      if (action.id === 'clone_local') body.same_local = true;
      if (action.id === 'clone_tokenhub') body.use_tokenhub = true;
      if (action.id === 'clone_compare' && action.model) body.cloud_model = action.model;
      const result = await mutateJob<JobDetail>(`/api/jobs/${job.id}/${retrying ? 'retry' : 'clone'}`, body);
      qc.setQueryData(queryKeys.jobDetail(result.id), result);
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['jobs'] }),
        qc.invalidateQueries({ queryKey: queryKeys.jobDetail(result.id) }),
        qc.invalidateQueries({ queryKey: queryKeys.jobLive(result.id) }),
      ]);
      const active = useLayoutStore.getState();
      if (active.area === 'generate' && active.selectedJobId === job.id) {
        setSelectedJobId(result.id);
        setGenerateTab('live');
      }
      pushToast({ kind: 'success', title: retrying ? '任务已重新入队' : '已创建克隆任务', detail: result.request.title });
    } catch (err) {
      if (normalizeError(err).code === 'settings_mismatch') void qc.invalidateQueries({ queryKey: queryKeys.jobDetail(job.id) });
      pushToast({ kind: 'error', title: retrying ? '恢复失败' : '克隆任务失败', detail: normalizeError(err).message });
    } finally {
      setBusyAction(null);
    }
  };

  const handleSendToRepair = async () => {
    setBusyAction('send-repair');
    try {
      const res = await workbenchRequest<{ id: string }>('/api/repair/from-job', { id: job.id });
      await qc.invalidateQueries({ queryKey: queryKeys.repairs });
      setSelectedRepairId(res.id);
      setRepairTab('params');
      setArea('repair');
      pushToast({ kind: 'success', title: '已送入 3D 打印修复工作台' });
    } catch (err) {
      pushToast({ kind: 'error', title: '送修失败', detail: normalizeError(err).message });
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveFile = async (apiPath: string, filename: string) => {
    setBusyAction(`save:${filename}`);
    try {
      const saved = await desktopCommands.saveAsset(apiPath, filename);
      if (saved?.path) {
        pushToast({ kind: 'success', title: '文件已保存', detail: saved.path });
      }
    } catch (err) {
      pushToast({ kind: 'error', title: '保存失败', detail: normalizeError(err).message });
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="h-full flex flex-col overflow-hidden">
      {/* Persistent Failure / Attention Alert */}
      {isAttention && (
        <div className="m-3.5 mb-0 rounded-[14px] bg-[var(--danger-soft)] border border-[var(--danger)]/35 p-3.5 space-y-2 shrink-0">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-[var(--danger)]">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>{job.migration?.held ? '导入任务待恢复' : `阶段「${job.stage}」执行中断`}</span>
            </div>
            <StatusBadge status={job.migration?.held ? 'import_held' : job.status} />
          </div>
          {failureReason && (
            <p className="text-[11.5px] text-[var(--ink-soft)] leading-relaxed break-words">{failureReason}</p>
          )}
          {!job.migration?.held && <DiagnosticActions caseId={job.id} />}
          {job.actions && job.actions.length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-1">
              {job.actions.slice(0, 2).map((act) => {
                const key = `${act.id}:${act.model ?? ''}`;
                return (
                  <button
                    key={key}
                    type="button"
                    disabled={Boolean(busyAction) || !jobActionEnabled(act, enabled)}
                    title={jobActionEnabled(act, enabled) ? undefined : '所需的云端服务已停用'}
                    onClick={() => handleAction(act)}
                    className="studio-btn studio-btn-danger py-1 px-2.5 text-[11px]"
                  >
                    <RefreshCw className={`w-3 h-3 ${busyAction === key ? 'animate-spin' : ''}`} />
                    <span>{formatActionLabel(act)}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* LIVE LOG TAB */}
      {tab === 'live' && (
        <div className="flex-1 flex flex-col overflow-hidden p-3.5 gap-2.5">
          <div className="flex items-center justify-between text-xs px-0.5">
            <span className="font-medium text-[var(--ink)]">实时运行日志</span>
            <div className="flex items-center gap-2 text-xs text-[var(--muted)]">
              <span>自动滚动</span>
              <Switch
                checked={followLog}
                onChange={(v) => setPreference('followLog', v)}
              />
            </div>
          </div>

          <div className="flex-1 overflow-y-auto rounded-[14px] bg-[var(--surface-1)] border border-[var(--border)] p-3 font-mono-num text-[11.5px] space-y-2">
            {(!live?.events || live.events.length === 0) && (
              <div className="py-10 text-center text-[var(--muted)]">等待引擎输出日志事件...</div>
            )}
            {live?.events?.map((ev, idx) => {
              const color =
                ev.level === 'error'
                  ? 'text-[var(--danger)]'
                  : ev.level === 'warning'
                  ? 'text-[var(--warn)]'
                  : ev.level === 'ok'
                  ? 'text-[var(--ok)]'
                  : 'text-[var(--ink-soft)]';
              return (
                <div
                  key={ev.id ?? idx}
                  className="leading-relaxed border-b border-[var(--border)] pb-2 last:border-0"
                >
                  <div className="flex items-center gap-2 text-[10.5px] text-[var(--muted)]">
                    <span>{progressTime(ev)}</span>
                    {ev.stage && (
                      <span className="px-1.5 py-0.2 rounded bg-[var(--surface-2)] text-[var(--ink-soft)]">
                        {ev.stage}
                      </span>
                    )}
                    {ev.title && <span className={`font-semibold ${color}`}>{ev.title}</span>}
                  </div>
                  {ev.message && <div className={`mt-0.5 break-words ${color}`}>{ev.message}</div>}
                </div>
              );
            })}
            <div ref={logEndRef} />
          </div>
        </div>
      )}

      {/* ASSETS & QUALITY TAB */}
      {tab === 'assets' && (
        <div className="flex-1 overflow-y-auto p-3.5 space-y-3.5">
          {/* Primary Handoff & ZIP Actions */}
          <div className="space-y-2">
            {job.repair_source && (
              <button
                type="button"
                disabled={Boolean(busyAction)}
                onClick={handleSendToRepair}
                className="studio-btn studio-btn-primary w-full py-2.5 rounded-[11px] text-xs"
              >
                {busyAction === 'send-repair' ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Wrench className="w-3.5 h-3.5" />
                )}
                <span>
                  送去 3D 打印修复
                  {typeof job.repair_source === 'string' && job.repair_source
                    ? `（${job.repair_source}）`
                    : ''}
                </span>
              </button>
            )}
            {job.bundle_available && (
              <button
                type="button"
                disabled={Boolean(busyAction)}
                onClick={() =>
                  handleSaveFile(`/api/jobs/${job.id}/bundle`, `fablespool-${job.id.slice(0, 8)}.zip`)
                }
                className="studio-btn w-full py-2 rounded-[11px] text-xs"
              >
                <Archive className="w-3.5 h-3.5" />
                <span>保存完整资产包 (ZIP)</span>
              </button>
            )}
          </div>

          {/* Task Spec Card */}
          <section className="studio-card p-3.5 space-y-2.5">
            <div className="flex items-center justify-between pb-2 border-b border-[var(--border)]">
              <span className="text-xs font-semibold text-[var(--ink)]">任务规格</span>
              <StatusBadge status={job.status} />
            </div>
            <div className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-[var(--muted)]">模式与类别</span>
                <span className="text-[var(--ink)]">
                  {job.request.mode === 'cloud_api' ? '云端 API' : '本地引擎'} ·{' '}
                  {job.request.kind === 'dimension' ? '尺寸件' : '手办'}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-[var(--muted)]">目标高度</span>
                <span className="text-[var(--ink)] font-mono-num">
                  {job.request.height_mm ?? '-'} mm (±{job.request.tolerance_mm ?? '-'})
                </span>
              </div>
              {Object.entries(job.models || {}).map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3">
                  <span className="text-[var(--muted)] shrink-0">{k}</span>
                  <span className="text-[var(--ink)] font-mono-num truncate">{v}</span>
                </div>
              ))}
            </div>
          </section>

          {/* Quality Report Card */}
          {report && (
            <section className="studio-card overflow-hidden">
              <button
                type="button"
                onClick={() => setReportOpen((o) => !o)}
                className="w-full px-3.5 py-3 flex items-center justify-between text-xs font-semibold text-[var(--ink)] hover:bg-[var(--surface-2)]/50 cursor-pointer"
              >
                <span className="flex items-center gap-1.5">
                  <CheckCircle2 className="w-3.5 h-3.5 text-[var(--accent)]" />
                  <span>质量与精度复测报告</span>
                </span>
                {reportOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
              </button>

              {reportOpen && (
                <div className="px-3.5 pb-3.5 pt-2 border-t border-[var(--border)] space-y-2 text-xs">
                  {report.repair && (
                    <>
                      {report.repair.dimensions_mm && (
                        <div className="flex justify-between">
                          <span className="text-[var(--muted)]">实测包围尺寸</span>
                          <span className="font-mono-num text-[var(--ink)]">
                            {report.repair.dimensions_mm.map((n) => Number(n).toFixed(1)).join(' × ')} mm
                          </span>
                        </div>
                      )}
                      {typeof report.repair.deviation_mm === 'number' && (
                        <div className="flex justify-between">
                          <span className="text-[var(--muted)]">最大尺寸偏差</span>
                          <span className="font-mono-num text-[var(--ink)]">
                            {report.repair.deviation_mm.toFixed(3)} mm
                          </span>
                        </div>
                      )}
                      {typeof report.repair.nonmanifold_edges === 'number' && (
                        <div className="flex justify-between">
                          <span className="text-[var(--muted)]">非流形边数</span>
                          <span className="font-mono-num text-[var(--ink)]">
                            {report.repair.nonmanifold_edges}
                          </span>
                        </div>
                      )}
                    </>
                  )}

                  {report.candidates && Object.keys(report.candidates).length > 0 && (
                    <div className="pt-1 space-y-1">
                      <div className="text-[11px] text-[var(--muted)]">多候选轮廓匹配度</div>
                      {Object.entries(report.candidates).map(([name, info]) => (
                        <div
                          key={name}
                          className={`flex items-center justify-between px-2.5 py-1.5 rounded-lg text-[11.5px] font-mono-num ${
                            report.selected === name
                              ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                              : 'bg-[var(--surface-2)]/60 text-[var(--ink-soft)]'
                          }`}
                        >
                          <span>
                            {name} {report.selected === name ? '★' : ''}
                          </span>
                          <span>
                            {typeof info.mean_iou === 'number'
                              ? `IoU ${(info.mean_iou * 100).toFixed(1)}%`
                              : info.error ?? '完成'}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </section>
          )}

          {/* Published Files Card */}
          <section className="studio-card p-3.5 space-y-2.5">
            <div className="text-xs font-semibold text-[var(--ink)]">
              交付资产文件 ({job.artifacts?.length ?? 0})
            </div>
            {!job.artifacts || job.artifacts.length === 0 ? (
              <p className="text-xs text-[var(--muted)]">等待资产发布...</p>
            ) : (
              <div className="space-y-1.5">
                {job.artifacts.map((name) => (
                  <div
                    key={name}
                    className="flex items-center justify-between rounded-[10px] bg-[var(--surface-2)]/55 px-3 py-2"
                  >
                    <span className="text-xs font-mono-num text-[var(--ink)] truncate">{name}</span>
                    <button
                      type="button"
                      disabled={Boolean(busyAction)}
                      onClick={() => handleSaveFile(`/api/jobs/${job.id}/artifacts/${name}`, name)}
                      className="studio-btn py-1 px-2.5 text-[11px] shrink-0"
                    >
                      <Download className="w-3 h-3" />
                      <span>另存</span>
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Clone / Retry Actions */}
          {job.actions && job.actions.length > 0 && (
            <section className="studio-card p-3.5 space-y-2">
              <div className="text-xs font-semibold text-[var(--ink)]">重跑与多模型对照</div>
              <div className="flex flex-wrap gap-1.5">
                {job.actions.map((act) => {
                  const key = `${act.id}:${act.model ?? ''}`;
                  return (
                    <button
                      key={key}
                      type="button"
                      disabled={Boolean(busyAction) || !jobActionEnabled(act, enabled)}
                      title={jobActionEnabled(act, enabled) ? undefined : '所需的云端服务已停用'}
                      onClick={() => handleAction(act)}
                      className="studio-btn py-1.5 px-3 text-xs"
                    >
                      {act.id === 'retry' ? (
                        <RefreshCw className={`w-3 h-3 ${busyAction === key ? 'animate-spin' : ''}`} />
                      ) : (
                        <Copy className="w-3 h-3" />
                      )}
                      <span>{formatActionLabel(act)}</span>
                    </button>
                  );
                })}
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
