import { useEffect, useState } from 'react';
import { FolderOpen, FolderSync, Loader2, RotateCcw } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { desktopCommands, normalizeError } from '@/api/tauri';
import { queryKeys, useExportLocation, useMigrationStatus } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { Switch } from '@/components/ui/Switch';
import { StatusBadge } from '@/components/ui/StatusBadge';
import type { MigrationScanResult } from '@/types/api';

function formatBytes(bytes?: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let val = bytes;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i += 1;
  }
  return `${val.toFixed(i >= 2 ? 2 : 0)} ${units[i]}`;
}

export function StorageMigrationSection() {
  const qc = useQueryClient();
  const confirm = useLayoutStore((s) => s.confirm);
  const pushToast = useLayoutStore((s) => s.pushToast);

  const { data: exportLoc } = useExportLocation();
  const { data: migration } = useMigrationStatus();

  const [scanResult, setScanResult] = useState<MigrationScanResult | null>(null);
  const [importSettings, setImportSettings] = useState(true);
  const [skipConflicts, setSkipConflicts] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const batch = migration?.batch;
  const phase = batch?.phase;

  useEffect(() => {
    if (migration?.busy || (phase !== 'complete' && phase !== 'rolled_back')) return;
    void Promise.all([
      qc.invalidateQueries({ queryKey: ['jobs'] }),
      qc.invalidateQueries({ queryKey: ['job'] }),
      qc.invalidateQueries({ queryKey: queryKeys.config }),
      qc.invalidateQueries({ queryKey: queryKeys.cloudSettings }),
      qc.invalidateQueries({ queryKey: queryKeys.cloudHistory }),
    ]);
  }, [migration?.busy, phase, qc]);

  const handleConfigureExport = async (reset = false) => {
    setBusy(reset ? 'reset-export' : 'pick-export');
    try {
      const updated = await desktopCommands.configureExportLocation(reset);
      if (updated) {
        await qc.invalidateQueries({ queryKey: queryKeys.exportLocation });
        pushToast({ kind: 'success', title: '默认导出目录已更新', detail: updated.path });
      }
    } catch (err) {
      pushToast({ kind: 'error', title: '设置导出目录失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  const handleScanMigration = async () => {
    setBusy('scan');
    try {
      const res = await desktopCommands.migrationSource();
      if (res) setScanResult(res);
    } catch (err) {
      pushToast({ kind: 'error', title: '扫描旧工作区失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  const handleMigrationAction = async (
    action: 'start' | 'resume' | 'rollback' | 'discard',
    args?: Record<string, unknown>,
  ) => {
    if (action === 'rollback' || action === 'discard') {
      const ok = await confirm({
        title: action === 'rollback' ? '确认回滚迁移批次' : '确认放弃当前迁移',
        message:
          action === 'rollback'
            ? '将撤销本批次已迁入的记录与文件（前提是尚未被修改）。确认继续？'
            : '将清理复制阶段的临时数据并终止此次迁移。确认继续？',
        confirmLabel: action === 'rollback' ? '确认回滚' : '确认放弃',
        danger: true,
      });
      if (!ok) return;
    }

    setBusy(action);
    try {
      await desktopCommands.migrationAction(action, args);
      if (action === 'start') setScanResult(null);
      await qc.invalidateQueries({ queryKey: queryKeys.migrationStatus });
      await qc.invalidateQueries({ queryKey: ['jobs'] });
      pushToast({ kind: 'success', title: action === 'start' || action === 'resume' ? '迁移正在后台处理' : '迁移操作已完成' });
    } catch (err) {
      pushToast({ kind: 'error', title: '迁移操作失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-5">
      {/* Export Directory */}
      <section className="settings-group-card">
        <div className="settings-group-title">文件导出目录</div>

        <div className="settings-row">
          <div className="min-w-0">
            <div className="text-[13.5px] text-[var(--ink)]">默认模型与备份保存路径</div>
            <div className="text-xs font-mono-num text-[var(--muted)] mt-0.5 break-all">
              {exportLoc?.path ?? '正在读取...'}
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => desktopCommands.openExportLocation().catch((err) =>
                pushToast({ kind: 'error', title: '无法打开导出目录', detail: normalizeError(err).message }))}
              className="studio-btn py-1.5 px-3 text-xs"
            >
              <FolderOpen className="w-3.5 h-3.5" />
              <span>打开目录</span>
            </button>
            <button
              type="button"
              disabled={Boolean(busy)}
              onClick={() => handleConfigureExport(false)}
              className="studio-btn py-1.5 px-3 text-xs"
            >
              修改位置
            </button>
            {exportLoc?.custom && (
              <button
                type="button"
                disabled={Boolean(busy)}
                onClick={() => handleConfigureExport(true)}
                className="studio-btn py-1.5 px-2.5 text-xs"
                title="恢复默认导出目录"
              >
                <RotateCcw className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        </div>
      </section>

      {/* Workspace Storage & Bulk Migration */}
      <section className="settings-group-card">
        <div className="settings-group-title">本地工作区与数据迁移</div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">活动工作区路径</span>
          <span className="text-xs font-mono-num text-[var(--muted)] break-all text-right">
            {migration?.workspace ?? '-'}
          </span>
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">磁盘剩余可用空间</span>
          <span className="text-xs font-mono-num text-[var(--ink)]">
            {formatBytes(migration?.free_bytes)}
          </span>
        </div>

        <div className="settings-row">
          <div>
            <div className="text-[13.5px] text-[var(--ink)]">从旧版工作区批量迁移数据</div>
            <div className="text-xs text-[var(--muted)] mt-0.5">扫描旧 data 目录的任务数据库、3D 产物与加密凭据</div>
          </div>
          <button
            type="button"
            disabled={Boolean(busy) || Boolean(migration?.busy)}
            onClick={handleScanMigration}
            className="studio-btn studio-btn-primary py-1.5 px-3.5 text-xs"
          >
            {busy === 'scan' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FolderSync className="w-3.5 h-3.5" />}
            <span>扫描旧目录</span>
          </button>
        </div>

        {scanResult && (
          <div className="my-3 rounded-[12px] bg-[var(--surface-2)]/60 border border-[var(--accent-border)] p-4 space-y-3">
            <div className="text-xs font-semibold text-[var(--ink)]">扫描预览：{scanResult.source}</div>
            <div className="grid grid-cols-4 gap-2 text-center font-mono-num text-xs">
              <div className="rounded-lg bg-[var(--surface-1)] p-2.5 border border-[var(--border)]">
                <div className="text-[11px] text-[var(--muted)]">总任务</div>
                <div className="font-semibold text-[var(--ink)] mt-0.5">{scanResult.total}</div>
              </div>
              <div className="rounded-lg bg-[var(--surface-1)] p-2.5 border border-[var(--border)]">
                <div className="text-[11px] text-[var(--muted)]">可新增</div>
                <div className="font-semibold text-[var(--ok)] mt-0.5">{scanResult.new}</div>
              </div>
              <div className="rounded-lg bg-[var(--surface-1)] p-2.5 border border-[var(--border)]">
                <div className="text-[11px] text-[var(--muted)]">重复 / 缺失</div>
                <div className="font-semibold text-[var(--ink-soft)] mt-0.5">
                  {scanResult.duplicates} / {scanResult.missing}
                </div>
              </div>
              <div className="rounded-lg bg-[var(--surface-1)] p-2.5 border border-[var(--border)]">
                <div className="text-[11px] text-[var(--muted)]">数据量</div>
                <div className="font-semibold text-[var(--ink)] mt-0.5">{formatBytes(scanResult.bytes)}</div>
              </div>
            </div>
            {scanResult.conflicts.length > 0 && <p className="text-xs text-[var(--warn)]">{scanResult.conflicts.length} 条任务编号与目标库冲突。</p>}

            <div className="flex items-center justify-between pt-1">
              <span className="text-xs text-[var(--ink)]">同时迁入云端加密设置</span>
              <Switch checked={importSettings && Boolean(scanResult.settings)} disabled={!scanResult.settings} onChange={setImportSettings} />
            </div>
            <div className="flex items-center justify-between">
              <span className="text-xs text-[var(--ink)]">自动跳过冲突记录</span>
              <Switch checked={skipConflicts} onChange={setSkipConflicts} />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setScanResult(null)} className="studio-btn py-1.5 px-3 text-xs">
                取消
              </button>
              <button
                type="button"
                disabled={Boolean(busy)}
                onClick={() =>
                  handleMigrationAction('start', {
                    token: scanResult.token,
                    import_settings: importSettings,
                    skip_conflicts: skipConflicts,
                  })
                }
                className="studio-btn studio-btn-primary py-1.5 px-4 text-xs"
              >
                确认开始迁移
              </button>
            </div>
          </div>
        )}

        {batch && (
          <div className="my-3 rounded-[12px] bg-[var(--surface-2)]/50 border border-[var(--border)] p-3.5 space-y-2 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-medium text-[var(--ink)]">最近迁移批次</span>
              <StatusBadge status={migration.busy ? 'running' : batch.error ? 'failed' : phase === 'complete' ? 'completed' : 'paused'}
                customLabel={phase === 'rolled_back' ? '已回滚' : phase === 'abandoned' ? '已放弃' : undefined} />
            </div>
            <div className="font-mono-num text-[var(--muted)]">
              已校验 {batch.verified ?? 0}/{batch.total ?? 0}
            </div>
            {batch.report && (
              <div className="space-y-1 text-[var(--ink-soft)]">
                <p>迁入 {batch.report.imported?.length ?? 0} · 重复 {batch.report.duplicates ?? 0} · 跳过冲突 {batch.report.skipped_conflicts?.length ?? 0} · 挂起 {batch.report.held ?? 0}</p>
                {(batch.report.settings_rollback || batch.report.settings) && <p>
                  云端配置：{({ restored: phase === 'rolled_back' ? '已恢复回滚前配置' : '已迁入', skipped: '已跳过', unchanged: '内容一致', changed: '目标配置已变化', unreadable: '源配置无法读取', target_unreadable: '目标配置无法读取' } as Record<string, string>)[batch.report.settings_rollback ?? batch.report.settings ?? ''] ?? '请查看批次报告'}
                </p>}
                {Object.keys(batch.report.warnings ?? {}).length > 0 && <details>
                  <summary>有 {Object.keys(batch.report.warnings ?? {}).length} 条任务需要检查</summary>
                  <ul className="pl-4 list-disc">
                    {Object.entries(batch.report.warnings ?? {}).map(([id, notes]) => <li key={id}>{id.slice(0, 8)} · {notes.join('。')}</li>)}
                  </ul>
                </details>}
              </div>
            )}
            {batch.error && <div className="text-[var(--danger)]">{batch.error}</div>}
            <div className="flex flex-wrap gap-2 pt-1">
              {(batch.can_resume ?? (!migration.busy && ['copy', 'publish', 'rollback'].includes(phase ?? ''))) && (
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => handleMigrationAction('resume')}
                  className="studio-btn studio-btn-primary py-1 px-3 text-xs"
                >
                  继续迁移
                </button>
              )}
              {(batch.can_discard ?? (!migration.busy && phase === 'copy')) && (
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => handleMigrationAction('discard')}
                  className="studio-btn studio-btn-danger py-1 px-3 text-xs"
                >
                  放弃迁移
                </button>
              )}
              {(batch.rollback_available ?? (!migration.busy && phase === 'complete')) && (
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => handleMigrationAction('rollback')}
                  className="studio-btn studio-btn-danger py-1 px-3 text-xs"
                >
                  回滚批次
                </button>
              )}
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
