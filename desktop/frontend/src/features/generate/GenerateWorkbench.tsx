import { useEffect, useMemo, useState } from 'react';
import { Columns2 } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { resolveMediaUrl } from '@/api/tauri';
import { isActiveJobStatus, queryKeys, useAppConfig, useJobDetail, useJobLive } from '@/api/queries';
import { useGenerateDraftStore } from '@/stores/generateDraft';
import { useLayoutStore, type GenerateInspectorTab } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { ModelViewport } from '@/viewer/ModelViewport';
import type { OrbitSnapshot } from '@/viewer/ThreeViewportEngine';
import { TaskSidebar } from './TaskSidebar';
import { TaskComposeForm } from './TaskComposeForm';
import { TaskInspectorPanel } from './TaskInspectorPanel';
import { NewTaskStage } from './NewTaskStage';
import { WorkflowDock } from './WorkflowDock';
import type { DefectPoint } from '@/types/api';

export function GenerateWorkbench() {
  const qc = useQueryClient();
  const { data: config } = useAppConfig();
  const resetDraft = useGenerateDraftStore((s) => s.resetDraft);
  const selectedJobId = useLayoutStore((s) => s.selectedJobId);
  const setSelectedJobId = useLayoutStore((s) => s.setSelectedJobId);
  const generateTab = useLayoutStore((s) => s.generateTab);
  const setGenerateTab = useLayoutStore((s) => s.setGenerateTab);
  const sidebarWidth = useLayoutStore((s) => s.sidebarWidth);
  const inspectorWidth = useLayoutStore((s) => s.inspectorWidth);
  const sidebarCollapsed = useLayoutStore((s) => s.sidebarCollapsed);
  const inspectorCollapsed = useLayoutStore((s) => s.inspectorCollapsed);

  const taskSide = usePreferencesStore((s) => s.taskSide);
  const inspectorSide = usePreferencesStore((s) => s.inspectorSide);

  const { data: job, error: jobError, refetch: refetchJob } = useJobDetail(selectedJobId);
  const active = !job?.migration?.held && isActiveJobStatus(job?.status);
  const { data: live } = useJobLive(selectedJobId, active);

  const [viewMode, setViewMode] = useState<'auto' | 'compare' | string>('auto');
  const [compareOrbit, setCompareOrbit] = useState<OrbitSnapshot | null>(null);
  const [tickElapsed, setTickElapsed] = useState<number>(0);
  const [clearedNotice, setClearedNotice] = useState(false);

  useEffect(() => {
    if (selectedJobId && live?.status && !isActiveJobStatus(live.status)) {
      if (active) void qc.invalidateQueries({ queryKey: queryKeys.jobDetail(selectedJobId) });
      void qc.invalidateQueries({ queryKey: ['jobs'] });
    }
  }, [selectedJobId, live?.status, active, qc]);

  useEffect(() => {
    setViewMode('auto');
    setCompareOrbit(null);
    if (selectedJobId) setClearedNotice(false);
  }, [selectedJobId]);

  useEffect(() => {
    const base = live?.elapsed_seconds ?? 0;
    setTickElapsed(base);
    if (!active) return;
    const id = window.setInterval(() => setTickElapsed((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [live?.elapsed_seconds, active]);

  const handleClearOrNewCase = (clearFormFields: boolean) => {
    resetDraft();
    setClearedNotice(clearFormFields);
    setSelectedJobId(null);
    setGenerateTab('compose');
  };

  const primaryMedia = useMemo(() => {
    if (!job)
      return {
        modelUrl: null,
        format: 'glb',
        imageUrl: null,
        label: '资产预览',
        defects: [] as DefectPoint[],
      };

    const stagePreviews = live?.previews ?? [];

    if (viewMode !== 'auto' && viewMode !== 'compare') {
      const frame = stagePreviews.find((p) => p.stage === viewMode);
      const modelRoute = frame?.model_revision
        ? `/api/jobs/${job.id}/preview-model/${frame.stage}?v=${frame.model_revision}`
        : null;
      const imgRoute = frame?.revision
        ? `/api/jobs/${job.id}/preview/${frame.stage}?v=${frame.revision}`
        : null;
      const feedback = job.details.repair_feedback as { markers?: DefectPoint[] } | undefined;
      const defects = viewMode === 'repair' ? feedback?.markers ?? [] : [];
      return {
        modelUrl: resolveMediaUrl(modelRoute),
        format: 'glb',
        imageUrl: resolveMediaUrl(imgRoute),
        label: `阶段预览 · ${viewMode}`,
        defects,
      };
    }

    const preferredOrder = ['asset.glb', 'preview.glb', 'part.stl', 'model.stl', 'bust.stl'];
    const foundArtifact = preferredOrder.find((name) => job.artifacts?.includes(name));
    if (foundArtifact) {
      const ext = foundArtifact.split('.').pop() ?? 'glb';
      const fallbackPng = job.artifacts?.includes('front.png')
        ? resolveMediaUrl(`/api/jobs/${job.id}/artifacts/front.png`)
        : null;
      return {
        modelUrl: resolveMediaUrl(`/api/jobs/${job.id}/artifacts/${foundArtifact}`),
        format: ext,
        imageUrl: fallbackPng,
        label: '资产预览',
        defects: [] as DefectPoint[],
      };
    }

    const latestModelFrame = [...stagePreviews].reverse().find((p) => p.model_revision);
    if (latestModelFrame) {
      return {
        modelUrl: resolveMediaUrl(
          `/api/jobs/${job.id}/preview-model/${latestModelFrame.stage}?v=${latestModelFrame.model_revision}`,
        ),
        format: 'glb',
        imageUrl: latestModelFrame.revision
          ? resolveMediaUrl(
              `/api/jobs/${job.id}/preview/${latestModelFrame.stage}?v=${latestModelFrame.revision}`,
            )
          : null,
        label: `实时预览 · ${latestModelFrame.stage}`,
        defects: [] as DefectPoint[],
      };
    }

    const latestImageFrame = [...stagePreviews].reverse().find((p) => p.revision);
    if (latestImageFrame) {
      return {
        modelUrl: null,
        format: 'glb',
        imageUrl: resolveMediaUrl(
          `/api/jobs/${job.id}/preview/${latestImageFrame.stage}?v=${latestImageFrame.revision}`,
        ),
        label: `阶段快照 · ${latestImageFrame.stage}`,
        defects: [] as DefectPoint[],
      };
    }

    if (job.artifacts.includes('raw.glb')) {
      return {
        modelUrl: resolveMediaUrl(`/api/jobs/${job.id}/artifacts/raw.glb`),
        format: 'glb', imageUrl: null, label: '原始网格', defects: [] as DefectPoint[],
      };
    }

    return {
      modelUrl: null,
      format: 'glb',
      imageUrl: null,
      label: job.request.title,
      defects: [] as DefectPoint[],
    };
  }, [job, live?.previews, viewMode]);

  const pairedMedia = useMemo(() => {
    const paired = job?.paired;
    if (!paired) return null;
    const preferredOrder = ['asset.glb', 'preview.glb', 'raw.glb', 'part.stl', 'model.stl', 'bust.stl'];
    const found = preferredOrder.find((n) => paired.artifacts?.includes(n));
    if (!found) return null;
    return {
      modelUrl: resolveMediaUrl(`/api/jobs/${paired.id}/artifacts/${found}`),
      format: found.split('.').pop() ?? 'glb',
      label: `对照任务 · ${paired.request?.title ?? paired.id.slice(0, 8)}`,
    };
  }, [job?.paired]);

  const workflowStages = live?.workflow ?? job?.workflow ?? config?.workflows?.standard ?? [];

  const sidebarNode = !sidebarCollapsed && (
    <div style={{ width: sidebarWidth }} className="shrink-0 h-full">
      <TaskSidebar onNewTask={() => handleClearOrNewCase(false)} />
    </div>
  );

  const inspectorNode = !inspectorCollapsed && (
    <div
      style={{ width: inspectorWidth }}
      className="shrink-0 h-full bg-[var(--bg)] border-x border-[var(--border)] flex flex-col overflow-hidden"
    >
      {/* Inspector 3-Tab Switcher ("参数" | "实时日志" | "资产", matching Images #1 & #2) */}
      <div className="p-3 pb-0 shrink-0">
        <SegmentedControl<GenerateInspectorTab>
          fullWidth
          value={generateTab}
          onChange={setGenerateTab}
          options={[
            { value: 'compose', label: '参数' },
            { value: 'live', label: '实时日志' },
            { value: 'assets', label: '资产', badge: job?.artifacts?.length },
          ]}
        />
      </div>

      <div className="flex-1 overflow-hidden">
        {generateTab === 'compose' ? (
          <TaskComposeForm />
        ) : (
          <TaskInspectorPanel job={job ?? null} live={live ?? null} tab={generateTab} />
        )}
      </div>
    </div>
  );

  return (
    <div className="flex-1 flex overflow-hidden">
      {taskSide === 'left' && sidebarNode}
      {inspectorSide === 'left' && inspectorNode}

      {/* Center Stage: Switches between NewTaskStage (Add Reference Views) & 3D Viewport + 0.2 WorkflowDock */}
      <main className="flex-1 min-w-0 h-full flex flex-col overflow-hidden bg-[var(--bg)]">
        {selectedJobId && !job ? (
          <div className="flex-1 grid place-content-center gap-2 p-6 text-center text-sm text-[var(--ink-soft)]" role="status">
            <span>{jobError ? `无法读取任务详情。${jobError.message}` : '正在读取任务详情…'}</span>
            {jobError && <button type="button" className="studio-btn p-2" onClick={() => void refetchJob()}>重试读取</button>}
          </div>
        ) : !job ? (
          <NewTaskStage
            clearedNotice={clearedNotice}
            onClearCase={() => handleClearOrNewCase(true)}
          />
        ) : (
          <>
            {/* Top Job Title Bar — Matches "yl03 [本地模式] ........ 清空案例" in Image #1 */}
            <div className="h-11 shrink-0 px-5 border-b border-[var(--border)] bg-[var(--surface-rail)] flex items-center justify-between gap-3 select-none">
              <div className="flex items-center gap-2.5 min-w-0">
                <h2 className="text-[15px] font-semibold text-[var(--ink)] truncate">
                  {job.request.title || job.id.slice(0, 8)}
                </h2>
                <span className="px-2.5 py-0.5 rounded-full text-[11.5px] bg-[var(--surface-2)] text-[var(--ink-soft)] border border-[var(--border)] shrink-0">
                  {job.request.mode === 'cloud_api' ? 'API 模式' : '本地模式'}
                </span>
              </div>

              <button
                type="button"
                onClick={() => handleClearOrNewCase(true)}
                className="text-[13px] text-[var(--ink-soft)] hover:text-[var(--ink)] px-2.5 py-1 rounded-lg hover:bg-[var(--surface-2)] transition-colors cursor-pointer shrink-0"
              >
                清空案例
              </button>
            </div>

            {/* 3D Viewport Card Wrapper with "模型视窗" Stage Selector Strip (Matches Image #1) */}
            <div className="flex-1 min-h-0 px-3.5 pt-3 flex flex-col">
              <div className="flex-1 min-h-0 rounded-[16px] border border-[var(--border)] bg-[var(--viewport-bg)] overflow-hidden flex flex-col">
                <div className="h-10 shrink-0 px-4 bg-[var(--surface-1)] border-b border-[var(--border)] flex items-center justify-between gap-2 overflow-x-auto select-none">
                  <span className="text-[13px] font-semibold text-[var(--ink)] shrink-0">模型视窗</span>

                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setViewMode('auto')}
                      className={`px-2.5 py-1 rounded-lg text-xs font-medium cursor-pointer transition-colors border ${
                        viewMode === 'auto'
                          ? 'bg-[var(--accent-soft)] text-[var(--accent)] border-[var(--accent-border)]'
                          : 'bg-[var(--surface-2)]/70 text-[var(--ink-soft)] border-transparent hover:text-[var(--ink)]'
                      }`}
                    >
                      跟随进度
                    </button>

                    {(live?.previews ?? []).map((frame) => {
                      const stageLabel =
                        workflowStages.find((s) => s.id === frame.stage)?.label ?? frame.stage;
                      return (
                        <button
                          key={frame.stage}
                          type="button"
                          onClick={() => setViewMode(frame.stage)}
                          className={`px-2.5 py-1 rounded-lg text-xs font-medium cursor-pointer transition-colors border ${
                            viewMode === frame.stage
                              ? 'bg-[var(--accent-soft)] text-[var(--accent)] border-[var(--accent-border)]'
                              : 'bg-[var(--surface-2)]/70 text-[var(--ink-soft)] border-transparent hover:text-[var(--ink)]'
                          }`}
                        >
                          {stageLabel}
                        </button>
                      );
                    })}

                    {pairedMedia && (
                      <button
                        type="button"
                        onClick={() => setViewMode((v) => (v === 'compare' ? 'auto' : 'compare'))}
                        className={`px-2.5 py-1 rounded-lg text-xs font-medium flex items-center gap-1 cursor-pointer border ${
                          viewMode === 'compare'
                            ? 'bg-[var(--accent)] text-[var(--accent-ink)] border-transparent'
                            : 'bg-[var(--surface-2)]/70 text-[var(--ink-soft)] border-transparent hover:text-[var(--ink)]'
                        }`}
                      >
                        <Columns2 className="w-3.5 h-3.5" />
                        <span>双视窗对比</span>
                      </button>
                    )}
                  </div>
                </div>

                {/* 3D Canvas */}
                <div className="flex-1 min-h-0 relative">
                  {viewMode === 'compare' && pairedMedia ? (
                    <div className="w-full h-full grid grid-cols-2 divide-x divide-[var(--border-strong)]">
                      <ModelViewport
                        modelUrl={primaryMedia.modelUrl}
                        formatHint={primaryMedia.format}
                        fallbackImageUrl={primaryMedia.imageUrl}
                        label={primaryMedia.label}
                        externalOrbit={compareOrbit}
                        onOrbitChange={setCompareOrbit}
                        compact
                      />
                      <ModelViewport
                        modelUrl={pairedMedia.modelUrl}
                        formatHint={pairedMedia.format}
                        label={pairedMedia.label}
                        externalOrbit={compareOrbit}
                        onOrbitChange={setCompareOrbit}
                        compact
                      />
                    </div>
                  ) : (
                    <ModelViewport
                      modelUrl={primaryMedia.modelUrl}
                      formatHint={primaryMedia.format}
                      fallbackImageUrl={primaryMedia.imageUrl}
                      label={primaryMedia.label}
                      defects={primaryMedia.defects}
                      emptyTitle="正在等待几何模型生成"
                      emptySubtitle="首个网格阶段输出后将在此自动渲染（拖动旋转 · 滚轮缩放）"
                    />
                  )}
                </div>
              </div>
            </div>

            {/* Bottom 0.2-Style Workflow Stepper + Quick-Action Dock */}
            <WorkflowDock
              key={job.id}
              job={job}
              live={live ?? null}
              stages={workflowStages}
              elapsedSeconds={tickElapsed}
            />
          </>
        )}
      </main>

      {inspectorSide === 'right' && inspectorNode}
      {taskSide === 'right' && sidebarNode}
    </div>
  );
}
