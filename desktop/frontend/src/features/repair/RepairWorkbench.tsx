import { useEffect, useRef, useState } from 'react';
import { Columns2 } from 'lucide-react';
import { useIsMutating } from '@tanstack/react-query';
import { resolveMediaUrl } from '@/api/tauri';
import { queryKeys, useRepairDetail, useRepairProgress } from '@/api/queries';
import { useLayoutStore, type RepairInspectorTab } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { DiagnosticActions } from '@/components/ui/DiagnosticActions';
import { progressTime } from '@/components/ui/progressTime';
import { ModelViewport } from '@/viewer/ModelViewport';
import type { OrbitSnapshot } from '@/viewer/ThreeViewportEngine';
import { RepairSidebar } from './RepairSidebar';
import { RepairParamsForm } from './RepairParamsForm';
import { RepairReportPanel } from './RepairReportPanel';
import type { RepairUnit } from '@/types/api';
import { repairMarkers, type RepairRole } from './repairReport';

export function RepairWorkbench() {
  const selectedRepairId = useLayoutStore((s) => s.selectedRepairId);
  const repairTab = useLayoutStore((s) => s.repairTab);
  const setRepairTab = useLayoutStore((s) => s.setRepairTab);
  const sidebarWidth = useLayoutStore((s) => s.sidebarWidth);
  const inspectorWidth = useLayoutStore((s) => s.inspectorWidth);
  const sidebarCollapsed = useLayoutStore((s) => s.sidebarCollapsed);
  const inspectorCollapsed = useLayoutStore((s) => s.inspectorCollapsed);

  const taskSide = usePreferencesStore((s) => s.taskSide);
  const inspectorSide = usePreferencesStore((s) => s.inspectorSide);
  const followLog = usePreferencesStore((s) => s.followLog);

  const { data: project } = useRepairDetail(selectedRepairId);
  const submitting = useIsMutating({ mutationKey: queryKeys.repairRun(selectedRepairId ?? '') }) > 0;
  const isRunning = submitting || project?.operation?.state === 'running';
  const { data: progress } = useRepairProgress(selectedRepairId, isRunning);
  const operation = progress?.id === project?.operation?.id || progress?.state === 'running' ? progress : project?.operation;
  const logEnd = useRef<HTMLDivElement>(null);

  const [role, setRole] = useState<RepairRole>('original');
  const [rawUnit, setRawUnit] = useState<RepairUnit>('mm');
  const [compareMode, setCompareMode] = useState(false);
  const [syncOrbit, setSyncOrbit] = useState<OrbitSnapshot | null>(null);

  useEffect(() => {
    if (!project) return;
    if (project.preview.candidate) setRole('candidate');
    else if (project.preview.adopted) setRole('adopted');
    else setRole('original');
    setCompareMode(false);
    setSyncOrbit(null);
  }, [project?.id, project?.preview?.candidate, project?.preview?.adopted]);

  useEffect(() => {
    let unit = project?.options?.unit ?? 'mm';
    if (project && !project.source_job && ['stl', 'obj'].includes(project.format)) {
      try {
        const saved = localStorage.getItem(`fablespool.repair.draft.${project.id}`);
        const value = saved ? JSON.parse(saved)?.unit : null;
        if (value === 'mm' || value === 'cm' || value === 'm' || value === 'inch') unit = value;
      } catch {
        // Use the project's last saved unit.
      }
    }
    setRawUnit(unit);
  }, [project?.id, project?.options?.unit, project?.source_job, project?.format]);

  const lastEvent = progress?.events?.at(-1);
  useEffect(() => {
    if (repairTab === 'live' && followLog) logEnd.current?.scrollIntoView({ block: 'end' });
  }, [repairTab, followLog, lastEvent?.at, lastEvent?.id]);

  const activePreviewRoute = project?.preview[role];
  const activePreviewUrl = resolveMediaUrl(activePreviewRoute);
  const activePreviewFormat = activePreviewRoute?.split('?')[0].split('.').pop() ?? 'glb';

  const canCompare = Boolean(
    project?.preview.original && (project?.preview.candidate || project?.preview.adopted),
  );
  const compareRightRole: RepairRole = project?.preview.candidate ? 'candidate' : 'adopted';
  const compareRightUrl = project ? resolveMediaUrl(project.preview[compareRightRole]) : null;
  const originalUrl = project ? resolveMediaUrl(project.preview.original) : null;

  const sidebarNode = !sidebarCollapsed && (
    <div style={{ width: sidebarWidth }} className="shrink-0 h-full">
      <RepairSidebar />
    </div>
  );

  const inspectorNode = !inspectorCollapsed && (
    <div
      style={{ width: inspectorWidth }}
      className="shrink-0 h-full bg-[var(--bg)] border-x border-[var(--border)] flex flex-col overflow-hidden"
    >
      <div className="p-3 pb-0 shrink-0">
        <SegmentedControl<RepairInspectorTab>
          fullWidth
          value={repairTab}
          onChange={setRepairTab}
          options={[
            { value: 'params', label: '参数配置' },
            { value: 'live', label: '运行日志' },
            { value: 'report', label: '报告与导出' },
          ]}
        />
      </div>

      <div className="flex-1 overflow-hidden">
        {!project ? (
          <div className="h-full flex items-center justify-center p-6 text-center text-xs text-[var(--muted)]">
            请先在项目列表导入本机 STL / OBJ / GLB / 3MF 模型，或从生成任务一键送修。
          </div>
        ) : repairTab === 'params' ? (
          <RepairParamsForm key={project.id} project={project} onUnitChange={setRawUnit} />
        ) : repairTab === 'live' ? (
          <div className="h-full flex flex-col p-3.5 gap-2.5">
            <div className="text-xs font-medium text-[var(--ink)]">Blender 修复引擎实时日志</div>
            <div className="flex-1 overflow-y-auto rounded-[14px] bg-[var(--surface-1)] border border-[var(--border)] p-3 font-mono-num text-[11.5px] space-y-2">
              {(!progress?.events || progress.events.length === 0) && (
                <div className="py-10 text-center text-[var(--muted)]">
                  {operation?.message ?? (submitting ? '正在等待修复引擎开始处理…' : '尚无运行日志')}
                </div>
              )}
              {progress?.events?.map((ev, i) => (
                <div key={ev.id ?? i} className="border-b border-[var(--border)] pb-2 last:border-0">
                  <div className="flex items-center gap-2 text-[10.5px] text-[var(--muted)]">
                    <span>{progressTime(ev)}</span>
                    {ev.stage && <span className="px-1.5 rounded bg-[var(--surface-2)]">{ev.stage}</span>}
                    {ev.title && <span className="text-[var(--ink)] font-semibold">{ev.title}</span>}
                  </div>
                  {ev.message && <div className={`mt-0.5 ${ev.level === 'error' ? 'text-[var(--danger)]' : 'text-[var(--ink-soft)]'}`}>{ev.message}</div>}
                </div>
              ))}
              <div ref={logEnd} />
            </div>
          </div>
        ) : (
          <RepairReportPanel key={project.id} project={project} activeRole={role} onRoleChange={(nextRole) => {
            if (useLayoutStore.getState().selectedRepairId === project.id) {
              setRole(nextRole);
              setCompareMode(false);
            }
          }} />
        )}
      </div>
    </div>
  );

  const pct = operation?.percentage;

  return (
    <div className="flex-1 flex overflow-hidden">
      {taskSide === 'left' && sidebarNode}
      {inspectorSide === 'left' && inspectorNode}

      <main className="flex-1 min-w-0 h-full flex flex-col overflow-hidden bg-[var(--viewport-bg)]">
        {project && (
          <div className="h-10 shrink-0 px-3 bg-[var(--surface-rail)] border-b border-[var(--border)] flex items-center justify-between gap-2">
            <div className="flex items-center gap-1">
              {(
                [
                  { id: 'original', label: '原件', available: Boolean(project.preview.original) },
                  { id: 'candidate', label: '修复候选', available: Boolean(project.preview.candidate) },
                  { id: 'adopted', label: '已采用打印版', available: Boolean(project.preview.adopted) },
                ] as const
              ).map((v) => (
                <button
                  key={v.id}
                  type="button"
                  disabled={!v.available}
                  onClick={() => {
                    setCompareMode(false);
                    setRole(v.id);
                  }}
                  className={`px-3 py-1 rounded-lg text-xs font-medium cursor-pointer transition-colors disabled:opacity-35 disabled:cursor-not-allowed ${
                    !compareMode && role === v.id
                      ? 'bg-[var(--surface-2)] text-[var(--ink)]'
                      : 'text-[var(--muted)] hover:text-[var(--ink-soft)]'
                  }`}
                >
                  {v.label}
                </button>
              ))}
            </div>

            {canCompare && (
              <button
                type="button"
                onClick={() => setCompareMode((c) => !c)}
                className={`studio-btn py-1 px-2.5 text-xs ${compareMode ? 'studio-btn-primary' : ''}`}
              >
                <Columns2 className="w-3.5 h-3.5" />
                <span>原件 / 修复对比</span>
              </button>
            )}
          </div>
        )}

        <div className="flex-1 min-h-0 relative">
          {compareMode && canCompare ? (
            <div className="w-full h-full grid grid-cols-2 divide-x divide-[var(--border-strong)]">
              <ModelViewport
                modelUrl={originalUrl}
                formatHint={project?.preview.original?.split('?')[0].split('.').pop() || 'glb'}
                inputUnit={rawUnit}
                defects={repairMarkers(project, 'original')}
                label="原件 (Original)"
                externalOrbit={syncOrbit}
                onOrbitChange={setSyncOrbit}
                compact
              />
              <ModelViewport
                modelUrl={compareRightUrl}
                formatHint="glb"
                label={compareRightRole === 'candidate' ? '修复候选 (Candidate)' : '已采用版 (Adopted)'}
                defects={repairMarkers(project, compareRightRole)}
                externalOrbit={syncOrbit}
                onOrbitChange={setSyncOrbit}
                compact
              />
            </div>
          ) : (
            <ModelViewport
              modelUrl={activePreviewUrl}
              formatHint={activePreviewFormat}
              inputUnit={role === 'original' ? rawUnit : 'mm'}
              label={
                project
                  ? `${project.name} · ${
                      role === 'original' ? '原件' : role === 'candidate' ? '候选版' : '已采用版'
                    }`
                  : '3D 打印修复视窗'
              }
              defects={repairMarkers(project, role)}
              emptyTitle={project ? '尚未生成几何预览' : '3D 打印前检测与修复工作台'}
              emptySubtitle={
                project
                  ? '点击「检测原件」即可生成 3D 预览、缺陷标注与 Bambu Lab A1 打印报告'
                  : '点击左上方「+ 导入模型」载入 STL / OBJ / GLB / 3MF，或从生成工作台一键送修'
              }
            />
          )}
        </div>

        {project && (isRunning || operation?.state === 'failed') && (
          <div className="shrink-0 bg-[var(--surface-rail)] border-t border-[var(--border)] px-4 py-2.5 space-y-1.5">
            <div className="flex items-center justify-between text-xs">
              <span className={operation?.state === 'failed' ? 'text-[var(--danger)]' : 'text-[var(--ink)]'}>
                {operation?.message ?? '正在执行几何检测与修复…'}
              </span>
              {pct !== undefined && <span className="font-mono-num text-[var(--muted)]">{pct}%</span>}
            </div>
            {operation?.state === 'failed' && <DiagnosticActions caseId={project.id} />}
            {isRunning && <div className="h-1.5 w-full rounded-full bg-[var(--surface-2)] overflow-hidden" role="progressbar" aria-label="修复进度" aria-valuenow={pct}>
              <div
                className={`h-full bg-[var(--accent)] ${pct === undefined ? 'animate-pulse' : 'transition-all duration-300'}`}
                style={{ width: pct === undefined ? '100%' : `${pct}%` }}
              />
            </div>}
          </div>
        )}
      </main>

      {inspectorSide === 'right' && inspectorNode}
      {taskSide === 'right' && sidebarNode}
    </div>
  );
}
