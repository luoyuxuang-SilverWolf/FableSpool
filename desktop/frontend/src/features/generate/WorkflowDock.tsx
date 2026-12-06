import { useState } from 'react';
import { Loader2, Pause } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { desktopCommands, mutateJob, normalizeError, workbenchRequest } from '@/api/tauri';
import { queryKeys, useAppConfig } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';
import type { JobDetail, JobLiveState, WorkflowStage } from '@/types/api';
import { confirmCloudJobAction, jobActionEnabled, jobFailureReason } from './jobActions';

function formatElapsed(sec?: number): string {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec < 0) return '00:00';
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function resolveModelLabel(job: JobDetail, configModels?: Array<{ id: string; label: string }>): string {
  if (job.request.kind === 'dimension') return 'FreeCAD 尺寸件';
  const models = job.models ?? {};
  const rawId =
    models.local_model ||
    models.tokenhub_model ||
    models.tripo_model ||
    models.meshy_model ||
    models.fal_model ||
    models.tencent_model ||
    job.request.cloud_model ||
    job.request.local_model ||
    '';
  if (!rawId) return '默认模型';
  const found = configModels?.find((m) => m.id === rawId);
  return found?.label ?? rawId;
}

// 0.2-style "模型生产流程" Connected Numbered Stepper + Bottom Quick-Action Bar (Matches Image #1)
export function WorkflowDock({
  job,
  live,
  stages,
  elapsedSeconds,
}: {
  job: JobDetail;
  live: JobLiveState | null;
  stages: WorkflowStage[];
  elapsedSeconds: number;
}) {
  const qc = useQueryClient();
  const { data: config } = useAppConfig();
  const setGenerateTab = useLayoutStore((s) => s.setGenerateTab);
  const setArea = useLayoutStore((s) => s.setArea);
  const setSelectedRepairId = useLayoutStore((s) => s.setSelectedRepairId);
  const setRepairTab = useLayoutStore((s) => s.setRepairTab);
  const pushToast = useLayoutStore((s) => s.pushToast);
  const enabled = usePreferencesStore((s) => s.enabledProviders);

  const [busy, setBusy] = useState<'repair' | 'zip' | 'retry' | 'pause' | null>(null);
  const [sentToRepair, setSentToRepair] = useState(false);

  const status = live?.updated_at && live.updated_at > (job.updated_at ?? '') ? live.status : job.status;
  const isCompleted = ['completed', 'awaiting_slice', 'sliced', 'printed'].includes(status);
  const isFailed = status === 'failed' || status === 'blocked';
  const isActive = status === 'queued' || status === 'running';
  const canPause = job.request.mode === 'local' && status === 'running' && !job.migration?.held;

  const completedSet = new Set(live?.completed ?? []);
  const currentStageId = live?.stage ?? job.stage;
  const pct = isCompleted ? 100 : Math.min(99, Math.max(0, live?.percentage ?? 0));

  const allKnownModels = [
    ...(config?.local?.models ?? []),
    ...(config?.cloud_catalog?.models ?? []),
  ];
  const modelName = resolveModelLabel(job, allKnownModels);

  const statusText = job.compatibility_error ? '版本不兼容' : isCompleted
    ? '资产已输出'
    : job.migration?.held
    ? '导入待恢复'
    : isFailed
    ? '执行受阻'
    : status === 'paused'
    ? '已暂停'
    : status === 'pausing'
    ? '正在暂停'
    : status === 'queued'
    ? '排队等待中'
    : stages.find((s) => s.id === currentStageId)?.label ?? currentStageId ?? '运行中';

  const failureReason = jobFailureReason(job);

  const retryAction = job.actions?.find((a) => a.id === 'retry');

  const handleSendToRepair = async () => {
    setBusy('repair');
    try {
      const res = await workbenchRequest<{ id: string }>('/api/repair/from-job', { id: job.id });
      setSentToRepair(true);
      await qc.invalidateQueries({ queryKey: queryKeys.repairs });
      setSelectedRepairId(res.id);
      setRepairTab('params');
      setArea('repair');
      pushToast({ kind: 'success', title: '已送入 3D 打印修复工作台' });
    } catch (err) {
      pushToast({ kind: 'error', title: '送修失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  const handleSaveZip = async () => {
    setBusy('zip');
    try {
      const saved = await desktopCommands.saveAsset(
        `/api/jobs/${job.id}/bundle`,
        `fablespool-${job.id.slice(0, 8)}.zip`,
      );
      if (saved?.path) {
        pushToast({ kind: 'success', title: '模型压缩包已保存', detail: saved.path });
      }
    } catch (err) {
      pushToast({ kind: 'error', title: '保存失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  const handlePause = async () => {
    if (!canPause) return;
    setBusy('pause');
    try {
      const result = await workbenchRequest<JobDetail>(`/api/jobs/${job.id}/pause`, {});
      qc.setQueryData(queryKeys.jobDetail(result.id), result);
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['jobs'] }),
        qc.invalidateQueries({ queryKey: queryKeys.jobLive(job.id) }),
      ]);
    } catch (error) {
      pushToast({ kind: 'error', title: '暂停失败', detail: normalizeError(error).message });
    } finally {
      setBusy(null);
    }
  };

  const handleQuickRetry = async () => {
    if (!retryAction || !jobActionEnabled(retryAction, enabled)) return;
    setBusy('retry');
    try {
      const body = await confirmCloudJobAction(retryAction, job, retryAction.confirmation === 'paid' ? '确认付费重试' : '恢复任务');
      if (!body) return;
      const result = await mutateJob<JobDetail>(`/api/jobs/${job.id}/retry`, body);
      qc.setQueryData(queryKeys.jobDetail(result.id), result);
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['jobs'] }),
        qc.invalidateQueries({ queryKey: queryKeys.jobDetail(job.id) }),
        qc.invalidateQueries({ queryKey: queryKeys.jobLive(job.id) }),
      ]);
      if (useLayoutStore.getState().selectedJobId === job.id) setGenerateTab('live');
      pushToast({ kind: 'success', title: '任务已恢复运行' });
    } catch (err) {
      if (normalizeError(err).code === 'settings_mismatch') void qc.invalidateQueries({ queryKey: queryKeys.jobDetail(job.id) });
      pushToast({ kind: 'error', title: '恢复失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  // Find index of current stage to determine completed connector lines cleanly
  const currentIdx = stages.findIndex((s) => s.id === currentStageId);

  return (
    <div className="shrink-0 px-3.5 pb-3.5 pt-2.5 bg-[var(--bg)] space-y-2.5 select-none">
      {/* Card 1: 模型生产流程 Stepper Card — Exact 1:1 match to 0.2 Reference Image #1 */}
      <div className="rounded-[14px] bg-[var(--surface-1)] border border-[var(--border)] px-4 py-3 space-y-2.5">
        {/* Top Telemetry Row */}
        <div className="flex items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-3">
            <span className="text-[13px] font-semibold text-[var(--ink)]">模型生产流程</span>
            <span className="text-[var(--muted)] font-mono-num">完成度 {pct}%</span>
            <span className="text-[var(--muted)] font-mono-num">运行用时 {formatElapsed(elapsedSeconds)}</span>
            {live?.cloud?.phase && (
              <span className="px-2 py-0.5 rounded-full bg-[var(--info-soft)] text-[var(--info)] text-[10.5px]">
                云端：{live.cloud.label ?? live.cloud.phase}
              </span>
            )}
            {(live?.recovery_count ?? 0) > 0 && (
              <span className="px-2 py-0.5 rounded-full bg-[var(--warn-soft)] text-[var(--warn)] text-[10.5px]">
                自动恢复 {live?.recovery_count} 次
              </span>
            )}
          </div>

          <span
            className={`text-xs font-medium shrink-0 ${
              isFailed ? 'text-[var(--danger)]' : isCompleted ? 'text-[var(--ink-soft)]' : 'text-[var(--accent)]'
            }`}
          >
            {statusText}
          </span>
        </div>

        {/* Full-Width Progress Bar */}
        <div className="h-[5px] w-full rounded-full bg-[var(--surface-2)] overflow-hidden">
          <div
            className={`h-full transition-all duration-300 ${
              isFailed ? 'bg-[var(--danger)]' : 'bg-[var(--accent)]'
            }`}
            style={{ width: `${pct}%` }}
          />
        </div>

        {/* Connected Numbered Horizontal Stepper (1 — 2 — 3 — 4 — 5 — 6 — 7 — 8) */}
        {stages.length > 0 && (
          <ol
            style={{ gridTemplateColumns: `repeat(${stages.length}, minmax(0, 1fr))` }}
            className="grid pt-1"
          >
            {stages.map((st, idx) => {
              const isStepDone =
                isCompleted || completedSet.has(st.id) || (currentIdx > idx && !isFailed);
              const isStepCurrent = currentStageId === st.id && (isActive || isFailed);
              const isStepError = isStepCurrent && isFailed;

              const leftDone = idx > 0 && (isStepDone || isStepCurrent);
              const rightDone = isStepDone && idx < stages.length - 1;

              return (
                <li key={st.id} className="flex flex-col items-center min-w-0">
                  <div className="w-full flex items-center">
                    <span
                      className={`flex-1 h-[1.5px] ${
                        idx === 0
                          ? 'bg-transparent'
                          : leftDone
                          ? 'bg-[var(--accent)]/70'
                          : 'bg-[var(--border-strong)]'
                      }`}
                    />
                    <span
                      className={`w-[22px] h-[22px] rounded-full text-[11px] font-mono-num flex items-center justify-center border shrink-0 transition-colors ${
                        isStepError
                          ? 'border-[var(--danger)] bg-[var(--danger-soft)] text-[var(--danger)] font-semibold'
                          : isStepCurrent
                          ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-ink)] font-semibold'
                          : isStepDone
                          ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                          : 'border-[var(--border-strong)] bg-[var(--surface-2)] text-[var(--muted)]'
                      }`}
                    >
                      {idx + 1}
                    </span>
                    <span
                      className={`flex-1 h-[1.5px] ${
                        idx === stages.length - 1
                          ? 'bg-transparent'
                          : rightDone
                          ? 'bg-[var(--accent)]/70'
                          : 'bg-[var(--border-strong)]'
                      }`}
                    />
                  </div>

                  <span
                    title={st.label}
                    className={`mt-1.5 text-[11.5px] text-center truncate w-full px-1 ${
                      isStepError
                        ? 'text-[var(--danger)] font-medium'
                        : isStepCurrent || isStepDone
                        ? 'text-[var(--ink-soft)]'
                        : 'text-[var(--muted)]'
                    }`}
                  >
                    {st.label}
                  </span>
                </li>
              );
            })}
          </ol>
        )}
      </div>

      {/* Card 2: Bottom Quick-Action Dock — Exact 1:1 match to Bottom Bar of Image #1 */}
      <div className="rounded-[14px] bg-[var(--surface-1)] border border-[var(--border)] px-4 py-2.5 flex items-center justify-between gap-4">
        <div className="min-w-0 flex-1">
          <div className="text-xs text-[var(--muted)] truncate">
            {statusText} · {modelName}
          </div>
          <div
            className={`text-xs mt-0.5 truncate ${
              isFailed ? 'text-[var(--danger)] font-medium' : 'text-[var(--ink)]'
            }`}
          >
              {job.compatibility_error || job.execution_warning || (isFailed
              ? failureReason || '任务执行中断，正在核对详情。'
              : status === 'paused'
              ? '已保留完成的阶段。手动恢复后继续执行未完成的阶段。'
              : status === 'pausing'
              ? '正在停止当前生成，请等待确认。'
              : sentToRepair
              ? '已送去修复。'
              : isCompleted
              ? '模型产物已通过校验，可保存 ZIP 或一键送去打印修复。'
              : '后台生产引擎正在推进，模型视窗将自动跟随最新阶段成果。')}
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => setGenerateTab('live')}
            className="studio-btn rounded-full px-3.5 py-1.5 text-xs"
          >
            查看日志
          </button>

          {job.repair_source && (
            <button
              type="button"
              disabled={Boolean(busy)}
              onClick={handleSendToRepair}
              className="studio-btn rounded-full px-3.5 py-1.5 text-xs"
            >
              {busy === 'repair' && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>{job.repair_source === 'raw.glb' && isFailed ? '送修原始网格' : '送去修复'}</span>
            </button>
          )}

          {job.bundle_available && (
            <button
              type="button"
              disabled={Boolean(busy)}
              onClick={handleSaveZip}
              className="studio-btn studio-btn-contrast rounded-full px-4 py-1.5 text-xs font-semibold"
            >
              {busy === 'zip' && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>保存模型（ZIP）</span>
            </button>
          )}

          {(canPause || status === 'pausing') && (
            <button type="button" disabled={Boolean(busy) || !canPause} onClick={handlePause}
              className="studio-btn studio-btn-contrast rounded-full px-4 py-1.5 text-xs font-semibold">
              {status === 'pausing' || busy === 'pause' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Pause className="w-3.5 h-3.5" />}
              <span>{status === 'pausing' ? '正在暂停' : '暂停任务'}</span>
            </button>
          )}

          {(isFailed || status === 'paused' || job.migration?.held) && retryAction && (
            <button
              type="button"
              disabled={Boolean(busy) || !jobActionEnabled(retryAction, enabled)}
              title={jobActionEnabled(retryAction, enabled) ? undefined : '所需的云端服务已停用'}
              onClick={handleQuickRetry}
              className="studio-btn studio-btn-contrast rounded-full px-4 py-1.5 text-xs font-semibold"
            >
              {busy === 'retry' && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>{retryAction.confirmation === 'paid' ? '确认付费重试' : '恢复任务'}</span>
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
