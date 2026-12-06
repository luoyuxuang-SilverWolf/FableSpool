import { useEffect, useState } from 'react';
import { Loader2, Play, SearchCheck, ShieldAlert, Wrench } from 'lucide-react';
import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query';
import { normalizeError, workbenchRequest } from '@/api/tauri';
import { queryKeys } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { Switch } from '@/components/ui/Switch';
import type {
  RepairMode,
  RepairOptions,
  RepairProjectDetail,
  RepairStep,
  RepairUnit,
} from '@/types/api';

const DEFAULT_OPTIONS: RepairOptions = {
  mode: 'manual',
  unit: 'mm',
  material: 'PLA',
  nozzle_mm: 0.4,
  layer_mm: 0.2,
  orientation: 'Z+',
  priority: 'any',
  steps: ['cleanup', 'normals', 'holes', 'fragments'],
  wall_mm: 0.8,
  overhang_deg: 45,
  hole_mm: 1.0,
  fragment_mm: 0.6,
  voxel_mm: 0.4,
  height_mm: 0,
  tolerance_mm: 0.1,
  bore_mm: 0,
  p95_mm: 0.15,
  max_drift_mm: 0.5,
  target_mm: [null, null, null],
};

const STEP_LIST: Array<{ id: RepairStep; label: string; hint: string }> = [
  { id: 'cleanup', label: '顶点焊接与清理', hint: '清除孤立顶点、退化面与重复面' },
  { id: 'normals', label: '法线一致性重算', hint: '统一朝外法线，消除翻转面' },
  { id: 'holes', label: '边界破洞修补', hint: '闭合非功能性开口' },
  { id: 'fragments', label: '移除悬浮小碎壳', hint: '清理离散悬浮碎片' },
  { id: 'intersections', label: '自相交处理', hint: '修复局部面片重叠' },
  { id: 'remesh', label: '体素重建 (Voxel)', hint: '重度破损网格体素化重构' },
  { id: 'union', label: 'Manifold 布尔并集', hint: '合并相交多壳体为单实体' },
];

export function RepairParamsForm({ project, onUnitChange }: { project: RepairProjectDetail; onUnitChange: (unit: RepairUnit) => void }) {
  const qc = useQueryClient();
  const pushToast = useLayoutStore((s) => s.pushToast);
  const setRepairTab = useLayoutStore((s) => s.setRepairTab);

  const [opts, setOpts] = useState<RepairOptions>(DEFAULT_OPTIONS);
  const mutationKey = queryKeys.repairRun(project.id);
  const pending = useIsMutating({ mutationKey }) > 0;

  const designLocked = Boolean(project.design?.parameters);
  const fixedUnit = Boolean(project.source_job) || !['stl', 'obj'].includes(project.format);

  useEffect(() => {
    const savedKey = `fablespool.repair.draft.${project.id}`;
    let restored: Partial<RepairOptions> = {};
    try {
      const raw = localStorage.getItem(savedKey);
      if (raw) restored = JSON.parse(raw) as Partial<RepairOptions>;
    } catch {
      // Ignore
    }
    const base: RepairOptions = {
      ...DEFAULT_OPTIONS,
      ...(project.options ?? {}),
      ...restored,
    };
    if (fixedUnit) base.unit = 'mm';
    const designParams = project.design?.parameters;
    if (designParams) {
      base.target_mm = [
        designParams.length_mm ?? base.target_mm[0],
        designParams.width_mm ?? base.target_mm[1],
        designParams.height_mm ?? base.target_mm[2],
      ];
      if (typeof designParams.tolerance_mm === 'number') base.tolerance_mm = designParams.tolerance_mm;
      if (typeof designParams.hole_mm === 'number') base.bore_mm = designParams.hole_mm;
    }
    setOpts(base);
  }, [project.id, project.options, project.design, fixedUnit]);

  useEffect(() => onUnitChange(opts.unit), [opts.unit, onUnitChange]);

  const update = <K extends keyof RepairOptions>(key: K, val: RepairOptions[K]) => {
    setOpts((prev) => {
      const next = { ...prev, [key]: val };
      if (key === 'nozzle_mm') {
        const maxLayer = Math.min(0.6, Number(((val as number) * 0.8).toFixed(2)));
        if (next.layer_mm > maxLayer) next.layer_mm = maxLayer;
      }
      try {
        localStorage.setItem(`fablespool.repair.draft.${project.id}`, JSON.stringify(next));
      } catch {
        // Ignore
      }
      return next;
    });
  };

  const toggleStep = (step: RepairStep, checked: boolean) => {
    update(
      'steps',
      checked ? Array.from(new Set([...opts.steps, step])) : opts.steps.filter((s) => s !== step),
    );
  };

  const run = useMutation({
    mutationKey,
    mutationFn: ({ kind, options }: { kind: 'analyze' | 'apply'; options: RepairOptions }) =>
      workbenchRequest(`/api/repair/${project.id}/${kind}`, options),
    onSettled: async (_result, error, { kind }) => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.repairDetail(project.id) }),
        qc.invalidateQueries({ queryKey: queryKeys.repairProgress(project.id) }),
        qc.invalidateQueries({ queryKey: queryKeys.repairs }),
      ]);
      const current = useLayoutStore.getState();
      if (error) {
        pushToast({ kind: 'error', title: kind === 'analyze' ? '检测失败' : '修复失败', detail: `${project.name} · ${normalizeError(error).message}` });
      } else {
        if (current.area === 'repair' && current.selectedRepairId === project.id && current.repairTab === 'live') setRepairTab('report');
        const latest = qc.getQueryData<RepairProjectDetail>(queryKeys.repairDetail(project.id));
        pushToast({ kind: 'success', title: kind === 'analyze' ? '原件检测完成' : '修复与复测完成', detail: latest?.operation?.message ?? project.name });
      }
    },
  });
  const runAction = (kind: 'analyze' | 'apply') => {
    if (qc.isMutating({ mutationKey })) return;
    run.mutate({ kind, options: opts });
    setRepairTab('live');
  };

  const running = project.operation?.state === 'running' || pending;

  return (
    <div className="h-full flex flex-col overflow-hidden">
      <div className="flex-1 overflow-y-auto p-3.5 space-y-3.5">
        {/* Card 1: Mode & Bambu Lab A1 Profile */}
        <section className="studio-card p-3.5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-[var(--ink)]">修复模式</span>
            <SegmentedControl<RepairMode>
              value={opts.mode}
              onChange={(v) => update('mode', v)}
              options={[
                { value: 'manual', label: '半自动复核' },
                { value: 'auto', label: '全自动采用' },
              ]}
            />
          </div>

          <div className="pt-2 border-t border-[var(--border)] grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">输入单位</label>
              <select
                value={opts.unit}
                disabled={fixedUnit || running}
                onChange={(e) => update('unit', e.target.value as RepairUnit)}
                className="studio-select py-1.5 text-xs"
              >
                <option value="mm">毫米 (mm)</option>
                <option value="cm">厘米 (cm)</option>
                <option value="m">米 (m)</option>
                <option value="inch">英寸 (inch)</option>
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">耗材类型</label>
              <select
                value={opts.material}
                onChange={(e) => update('material', e.target.value as RepairOptions['material'])}
                className="studio-select py-1.5 text-xs"
              >
                <option value="PLA">PLA</option>
                <option value="PETG">PETG</option>
                <option value="TPU">TPU</option>
                <option value="其他">其他</option>
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">A1 喷嘴 (mm)</label>
              <select
                value={opts.nozzle_mm}
                onChange={(e) => update('nozzle_mm', Number(e.target.value))}
                className="studio-select py-1.5 text-xs font-mono-num"
              >
                {[0.2, 0.4, 0.6, 0.8].map((n) => (
                  <option key={n} value={n}>
                    {n.toFixed(1)} mm
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">层高 (≤ {(opts.nozzle_mm * 0.8).toFixed(2)})</label>
              <input
                type="number"
                step="0.02"
                min="0.05"
                max={Math.min(0.6, Number((opts.nozzle_mm * 0.8).toFixed(2)))}
                value={opts.layer_mm}
                onChange={(e) => update('layer_mm', Number(e.target.value))}
                className="studio-input py-1.5 text-xs font-mono-num"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">摆放朝向</label>
              <select
                value={opts.orientation}
                onChange={(e) => update('orientation', e.target.value as RepairOptions['orientation'])}
                className="studio-select py-1.5 text-xs font-mono-num"
              >
                {(['Z+', 'Z-', 'Y+', 'Y-', 'X+', 'X-'] as const).map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">方向策略</label>
              <select
                value={opts.priority}
                onChange={(e) => update('priority', e.target.value as RepairOptions['priority'])}
                className="studio-select py-1.5 text-xs"
              >
                <option value="any">综合评分最优</option>
                <option value="keep_z">保持原 Z 轴</option>
              </select>
            </div>
          </div>
        </section>

        {/* Card 2: Repair Steps with Cherry Switch Rows (Matching Reference Image #6) */}
        <section className="studio-card px-3.5 py-2">
          <div className="py-2 text-xs font-semibold text-[var(--ink)] border-b border-[var(--border)]">
            修复操作开关
          </div>
          <div className="divide-y divide-[var(--border)]">
            {STEP_LIST.map((step) => {
              const checked = opts.steps.includes(step.id);
              return (
                <div key={step.id} className="py-2.5 flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <div className="text-xs font-medium text-[var(--ink)]">{step.label}</div>
                    <div className="text-[10.5px] text-[var(--muted)]">{step.hint}</div>
                  </div>
                  <Switch checked={checked} onChange={(val) => toggleStep(step.id, val)} />
                </div>
              );
            })}
          </div>
        </section>

        {/* Card 3: Thresholds */}
        <section className="studio-card p-3.5 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-[var(--ink)]">检测与保形阈值</span>
            {designLocked && (
              <span className="text-[10.5px] text-[var(--info)] flex items-center gap-1">
                <ShieldAlert className="w-3 h-3" />
                锁定源设计尺寸
              </span>
            )}
          </div>
          <div className="grid grid-cols-2 gap-2 text-xs">
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">最小壁厚 (mm)</label>
              <input
                type="number"
                step="0.1"
                value={opts.wall_mm}
                onChange={(e) => update('wall_mm', Number(e.target.value))}
                className="studio-input py-1.5 font-mono-num"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">悬垂角度 (°)</label>
              <input
                type="number"
                step="1"
                value={opts.overhang_deg}
                onChange={(e) => update('overhang_deg', Number(e.target.value))}
                className="studio-input py-1.5 font-mono-num"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">补洞上限 (mm)</label>
              <input
                type="number"
                step="0.1"
                value={opts.hole_mm}
                onChange={(e) => update('hole_mm', Number(e.target.value))}
                className="studio-input py-1.5 font-mono-num"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">体素精度 (mm)</label>
              <input
                type="number"
                step="0.05"
                value={opts.voxel_mm}
                onChange={(e) => update('voxel_mm', Number(e.target.value))}
                className="studio-input py-1.5 font-mono-num"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">保形 P95 (mm)</label>
              <input
                type="number"
                step="0.05"
                value={opts.p95_mm}
                onChange={(e) => update('p95_mm', Number(e.target.value))}
                className="studio-input py-1.5 font-mono-num"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-[var(--muted)]">最大偏移 (mm)</label>
              <input
                type="number"
                step="0.05"
                value={opts.max_drift_mm}
                onChange={(e) => update('max_drift_mm', Number(e.target.value))}
                className="studio-input py-1.5 font-mono-num"
              />
            </div>
          </div>
        </section>
      </div>

      <div className="p-3 border-t border-[var(--border)] bg-[var(--surface-rail)] grid grid-cols-2 gap-2">
        <button
          type="button"
          disabled={running}
          onClick={() => runAction('analyze')}
          className="studio-btn py-2 rounded-[10px] text-xs"
        >
          {run.isPending && run.variables?.kind === 'analyze' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <SearchCheck className="w-3.5 h-3.5" />}
          <span>检测原件</span>
        </button>
        <button
          type="button"
          disabled={running}
          onClick={() => runAction('apply')}
          className="studio-btn studio-btn-primary py-2 rounded-[10px] text-xs"
        >
          {run.isPending && run.variables?.kind === 'apply' ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : opts.mode === 'auto' ? (
            <Play className="w-3.5 h-3.5" />
          ) : (
            <Wrench className="w-3.5 h-3.5" />
          )}
          <span>{opts.mode === 'auto' ? '自动修复' : '生成候选'}</span>
        </button>
      </div>
    </div>
  );
}
