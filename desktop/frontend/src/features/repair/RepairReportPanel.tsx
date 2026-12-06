import { useState } from 'react';
import {
  Archive,
  CheckCircle2,
  ClipboardCheck,
  Download,
  Loader2,
  RotateCcw,
  ShieldCheck,
} from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { desktopCommands, normalizeError, workbenchRequest } from '@/api/tauri';
import { queryKeys } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { StatusBadge } from '@/components/ui/StatusBadge';
import type { RepairProjectDetail } from '@/types/api';
import { repairChecks, reportDimensions, reportForRole, type RepairRole } from './repairReport';

export function RepairReportPanel({
  project,
  activeRole,
  onRoleChange,
}: {
  project: RepairProjectDetail;
  activeRole: RepairRole;
  onRoleChange: (role: RepairRole) => void;
}) {
  const qc = useQueryClient();
  const confirm = useLayoutStore((s) => s.confirm);
  const pushToast = useLayoutStore((s) => s.pushToast);

  const [busy, setBusy] = useState<string | null>(null);
  const [trialStage, setTrialStage] = useState<'slicer' | 'a1'>('slicer');
  const [trialResult, setTrialResult] = useState<'pass' | 'fail'>('pass');
  const [trialNote, setTrialNote] = useState('');

  const report = reportForRole(project, activeRole);
  const checks = report ? repairChecks(report, activeRole) : [];
  const dimensions = report ? reportDimensions(report, activeRole) : undefined;
  const adoption = activeRole !== 'original' ? report?.adoption : undefined;

  const candidateVersion = project.versions.candidate;
  const adoptedVersion = project.versions.adopted;
  const candidateGate = candidateVersion?.report.adoption;
  const hasHistory = Boolean(adoptedVersion && project.previous?.length);
  const adoptedFiles = adoptedVersion?.files ?? [];
  const operating = Boolean(busy) || project.operation?.state === 'running';

  const handleAdopt = async () => {
    if (!candidateVersion || !candidateGate || candidateGate.blocking.length || operating) return;
    setBusy('adopt');
    try {
      const needsConfirm = candidateGate.review.length > 0;
      const confirmed = needsConfirm && await confirm({
        title: '复核并采用候选版本',
        message: candidateGate.review.join('\n'),
        confirmLabel: '确认采用',
        danger: true,
      });
      if (needsConfirm && !confirmed) return;
      await workbenchRequest(`/api/repair/${project.id}/adopt`, {
        version: candidateVersion.id,
        confirmed,
      });
      await qc.invalidateQueries({ queryKey: queryKeys.repairDetail(project.id) });
      await qc.invalidateQueries({ queryKey: queryKeys.repairs });
      onRoleChange('adopted');
      pushToast({ kind: 'success', title: '已采用候选版本为当前打印版' });
    } catch (err) {
      void qc.invalidateQueries({ queryKey: queryKeys.repairDetail(project.id) });
      pushToast({ kind: 'error', title: '采用失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  const handleRollback = async () => {
    if (!hasHistory || !adoptedVersion || operating) return;
    setBusy('rollback');
    try {
      const ok = await confirm({
        title: '回退到上一采用版',
        message: '将把当前采用版本恢复为上一次已发布的版本，确认继续？',
        confirmLabel: '确认回退',
        danger: true,
      });
      if (!ok) return;
      await workbenchRequest(`/api/repair/${project.id}/rollback`, { version: adoptedVersion.id });
      await qc.invalidateQueries({ queryKey: queryKeys.repairDetail(project.id) });
      await qc.invalidateQueries({ queryKey: queryKeys.repairs });
      onRoleChange('adopted');
      pushToast({ kind: 'success', title: '已回退到上一采用版' });
    } catch (err) {
      void qc.invalidateQueries({ queryKey: queryKeys.repairDetail(project.id) });
      pushToast({ kind: 'error', title: '回退失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  const handleExport = async (kind: 'model.stl' | 'model.3mf' | 'parts.zip' | 'backup') => {
    if (operating || (kind !== 'backup' && !adoptedVersion)) return;
    const path = kind === 'backup' ? `/api/repair/${project.id}/backup`
      : `/api/repair/${project.id}/${adoptedVersion?.id}/${kind}`;
    const safeName = (project.name || 'fablespool-model').replace(/[\\/:*?"<>|]/g, '_');
    const filename =
      kind === 'backup'
        ? `${safeName}-backup.zip`
        : kind === 'parts.zip'
        ? `${safeName}-parts.zip`
        : kind === 'model.3mf'
        ? `${safeName}.3mf`
        : `${safeName}.stl`;

    setBusy(`export:${kind}`);
    try {
      const saved = await desktopCommands.saveAsset(path, filename);
      if (saved?.path) {
        pushToast({ kind: 'success', title: '导出已校验并保存', detail: saved.path });
      }
    } catch (err) {
      pushToast({ kind: 'error', title: '导出失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  const handleRecordTrial = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!adoptedVersion || operating) return;
    setBusy('trial');
    try {
      await workbenchRequest(`/api/repair/${project.id}/trial`, {
        version: adoptedVersion.id,
        stage: trialStage,
        result: trialResult,
        note: trialNote.trim(),
      });
      setTrialNote('');
      await qc.invalidateQueries({ queryKey: queryKeys.repairDetail(project.id) });
      pushToast({ kind: 'success', title: '已登记验收记录' });
    } catch (err) {
      pushToast({ kind: 'error', title: '登记失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="h-full overflow-y-auto p-3.5 space-y-3.5">
      {/* Candidate Adoption Bar */}
      {candidateVersion && (
        <div className="rounded-lg bg-[var(--accent-soft)] border border-[var(--accent-border)] p-3 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-[var(--ink)] flex items-center gap-1.5">
              <ShieldCheck className="w-4 h-4 text-[var(--accent)]" />
              <span>有新的修复候选版本</span>
            </span>
            <StatusBadge status="candidate" />
          </div>
          {Boolean(candidateGate?.blocking.length) && (
              <ul className="text-[11px] text-[var(--danger)] list-disc pl-4 space-y-0.5">
                {candidateGate?.blocking.map((b, i) => (
                  <li key={i}>{b}</li>
                ))}
              </ul>
          )}
          {Boolean(candidateGate?.review.length) && (
            <ul className="text-[11px] text-[var(--warn)] list-disc pl-4 space-y-0.5">
              {candidateGate?.review.map((item, i) => <li key={i}>{item}</li>)}
            </ul>
          )}
          <button
            type="button"
            disabled={operating || !candidateGate || candidateGate.blocking.length > 0}
            onClick={handleAdopt}
            className="studio-btn studio-btn-primary w-full py-2 text-xs"
          >
            {busy === 'adopt' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CheckCircle2 className="w-3.5 h-3.5" />}
            <span>采用此候选版为最终打印版</span>
          </button>
        </div>
      )}

      {/* Export Bar */}
      <div className="studio-card p-3 space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-[var(--ink)]">打印交付与备份导出</span>
          {hasHistory && (
            <button
              type="button"
              disabled={operating}
              onClick={handleRollback}
              className="text-[11px] text-[var(--warn)] hover:underline flex items-center gap-1 cursor-pointer"
            >
              <RotateCcw className="w-3 h-3" />
              <span>回退上一版</span>
            </button>
          )}
        </div>
        <div className="grid grid-cols-2 gap-1.5">
          <button
            type="button"
            disabled={operating || !adoptedFiles.includes('model.stl')}
            onClick={() => handleExport('model.stl')}
            className="studio-btn studio-btn-primary py-1.5 text-xs"
          >
            <Download className="w-3.5 h-3.5" />
            <span>导出 STL</span>
          </button>
          <button
            type="button"
            disabled={operating || !adoptedFiles.includes('model.3mf')}
            onClick={() => handleExport('model.3mf')}
            className="studio-btn py-1.5 text-xs"
          >
            <Download className="w-3.5 h-3.5" />
            <span>导出 3MF</span>
          </button>
          {adoptedFiles.includes('assembly.json') && <button
            type="button"
            disabled={operating}
            onClick={() => handleExport('parts.zip')}
            className="studio-btn py-1.5 text-xs"
          >
            <Archive className="w-3.5 h-3.5" />
            <span>分件 STL ZIP</span>
          </button>}
          <button
            type="button"
            disabled={operating}
            onClick={() => handleExport('backup')}
            className="studio-btn py-1.5 text-xs"
          >
            <Archive className="w-3.5 h-3.5" />
            <span>完整项目备份</span>
          </button>
        </div>
      </div>

      {/* Diagnostic Checks */}
      <div className="studio-card p-3 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-[var(--ink)]">
            检查报告（{activeRole === 'original' ? '原件' : activeRole === 'candidate' ? '候选版' : '已采用版'}）
          </span>
          {adoption && (
            <StatusBadge status={adoption.blocking.length ? 'blocked' : adoption.automatic ? 'passed' : 'attention'} />
          )}
        </div>

        {!report ? (
          <p className="text-xs text-[var(--muted)] py-3 text-center">
            请先切换到「参数配置」运行「检测原件」获取完整诊断报告。
          </p>
        ) : (
          <div className="space-y-2">
            {dimensions && (
              <div className="rounded-md bg-[var(--surface-0)] border border-[var(--border)] px-2.5 py-2 flex items-center justify-between text-xs">
                <span className="text-[var(--muted)]">实测尺寸 (X×Y×Z)</span>
                <span className="font-mono-num text-[var(--ink)]">
                  {dimensions.map((v) => Number(v).toFixed(2)).join(' × ')} mm
                </span>
              </div>
            )}

            {checks.map((chk, idx) => (
              <div
                key={chk.id ?? idx}
                className="rounded-md bg-[var(--surface-0)] border border-[var(--border)] p-2.5 space-y-1"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-[var(--ink)]">
                    {chk.label ?? chk.name ?? chk.id ?? `检查项 #${idx + 1}`}
                  </span>
                  <StatusBadge status={chk.status} />
                </div>
                {(chk.summary || chk.message || chk.detail) && (
                  <p className="text-[11px] text-[var(--ink-soft)] leading-relaxed">
                    {chk.summary ?? chk.message ?? chk.detail}
                  </p>
                )}
              </div>
            ))}

            {report.actions && report.actions.length > 0 && (
              <div className="pt-1 space-y-1">
                <div className="text-[11px] font-medium text-[var(--muted)]">已执行修复动作</div>
                <ul className="text-[11px] text-[var(--ink-soft)] list-disc pl-4 space-y-0.5">
                  {report.actions.map((act, i) => (
                    <li key={i}>{typeof act === 'string' ? act : JSON.stringify(act)}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Slicer & Bambu Lab A1 Trial Logging */}
      {adoptedVersion && (
        <div className="studio-card p-3 space-y-2.5">
          <div className="text-xs font-semibold text-[var(--ink)] flex items-center gap-1.5">
            <ClipboardCheck className="w-3.5 h-3.5 text-[var(--accent)]" />
            <span>切片与 A1 实机试印登记</span>
          </div>
          <form onSubmit={handleRecordTrial} className="space-y-2">
            <div className="grid grid-cols-2 gap-2">
              <select
                value={trialStage}
                onChange={(e) => setTrialStage(e.target.value as 'slicer' | 'a1')}
                className="studio-select py-1 text-xs"
              >
                <option value="slicer">切片软件复核</option>
                <option value="a1">Bambu Lab A1 试印</option>
              </select>
              <select
                value={trialResult}
                onChange={(e) => setTrialResult(e.target.value as 'pass' | 'fail')}
                className="studio-select py-1 text-xs"
              >
                <option value="pass">通过</option>
                <option value="fail">需调整</option>
              </select>
            </div>
            <input
              type="text"
              value={trialNote}
              onChange={(e) => setTrialNote(e.target.value)}
              placeholder="备注：层数、实测孔径、支撑拆解体验..."
              className="studio-input py-1.5 text-xs"
            />
            <button
              type="submit"
              disabled={operating}
              className="studio-btn w-full py-1.5 text-xs"
            >
              保存验收记录
            </button>
          </form>

          {project.trials && project.trials.length > 0 && (
            <div className="pt-2 border-t border-[var(--border)] space-y-1.5">
              {project.trials.map((t, i) => (
                <div
                  key={i}
                  className="rounded bg-[var(--surface-0)] border border-[var(--border)] px-2.5 py-1.5 text-[11px] space-y-0.5"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-[var(--ink)]">
                      {t.stage === 'a1' ? 'A1 实机试印' : '切片复核'}
                    </span>
                    <StatusBadge status={t.result} />
                  </div>
                  {t.note && <div className="text-[var(--ink-soft)]">{t.note}</div>}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
