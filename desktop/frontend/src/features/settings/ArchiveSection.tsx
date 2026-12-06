import { useState } from 'react';
import { Download, Eye, EyeOff, FolderOpen } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { desktopCommands, normalizeError, workbenchRequest } from '@/api/tauri';
import { queryKeys, useCloudHistory, useLegacyImportStatus } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { BrandAvatar } from '@/components/ui/BrandAvatar';
import type { CloudHistoryDetail, LegacyEngineStatus } from '@/types/api';

export function ArchiveSection() {
  const qc = useQueryClient();
  const pushToast = useLayoutStore((s) => s.pushToast);
  const { data: history = [] } = useCloudHistory();
  const { data: legacyStatus, refetch: refetchLegacy } = useLegacyImportStatus(true);

  const [expanded, setExpanded] = useState<Record<string, CloudHistoryDetail>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const imported = new Set(legacyStatus?.imports.map((job) => job.id));
  const sourceJobs = legacyStatus?.source_jobs?.filter((job) => !imported.has(job.id)) ?? [];

  const toggleHistoryDetail = async (id: string) => {
    if (expanded[id]) {
      setExpanded((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
      return;
    }
    try {
      const detail = await workbenchRequest<CloudHistoryDetail>('/api/cloud-settings/history/detail', { id });
      setExpanded((prev) => ({ ...prev, [id]: detail }));
    } catch (err) {
      pushToast({ kind: 'error', title: '无法读取凭据详情', detail: normalizeError(err).message });
    }
  };

  const handleChooseLegacy = async () => {
    setBusy('choose');
    try {
      const res = await desktopCommands.legacyChooseSource();
      if (res) qc.setQueryData<LegacyEngineStatus>(queryKeys.legacyImportStatus, (previous) => ({
        protocol: 1, imports: [], ...previous, source: res.source, source_jobs: res.jobs,
      }));
    } catch (err) {
      pushToast({ kind: 'error', title: '选择旧目录失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  const handleLegacyImport = async (id: string) => {
    setBusy(`imp:${id}`);
    try {
      await desktopCommands.legacyImportJob(id);
      await refetchLegacy();
      pushToast({ kind: 'success', title: '旧版任务已导入归档' });
    } catch (err) {
      pushToast({ kind: 'error', title: '导入失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  const handleLegacyExport = async (id: string) => {
    setBusy(`exp:${id}`);
    try {
      const res = await desktopCommands.legacyExportZip(id, `fablespool-legacy-${id.slice(0, 8)}.zip`);
      if (res?.path) pushToast({ kind: 'success', title: 'ZIP 归档已保存', detail: res.path });
    } catch (err) {
      pushToast({ kind: 'error', title: '导出失败', detail: normalizeError(err).message });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-5">
      {/* Section 1: Cloud Credential Snapshots */}
      <section className="settings-group-card">
        <div className="settings-group-title flex items-center justify-between">
          <span>云端密钥历史快照 ({history.length})</span>
          <span className="text-xs font-normal text-[var(--muted)]">展开将显示明文密钥，请注意屏幕隐私</span>
        </div>

        {history.length === 0 ? (
          <div className="py-8 text-center text-xs text-[var(--muted)]">尚无保存记录</div>
        ) : (
          history.map((rec) => {
            const detail = expanded[rec.id];
            return (
              <div key={rec.id} className="py-3 border-b border-[var(--border)] last:border-none space-y-2">
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <BrandAvatar brand={rec.provider} size="sm" />
                    <span className="text-[13px] font-medium text-[var(--ink)]">{rec.provider}</span>
                    <span className="text-xs font-mono-num text-[var(--muted)]">
                      {rec.saved_at ? rec.saved_at.replace('T', ' ').slice(0, 19) : '早期配置'}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => toggleHistoryDetail(rec.id)}
                    className="studio-btn py-1 px-2.5 text-xs"
                  >
                    {detail ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                    <span>{detail ? '隐藏明文' : '查看明文'}</span>
                  </button>
                </div>

                {detail && (
                  <div className="rounded-[10px] bg-[var(--surface-2)]/70 p-3 space-y-1 font-mono-num text-xs">
                    {Object.entries(detail.values).map(([k, v]) => (
                      <div key={k} className="flex items-start justify-between gap-4">
                        <span className="text-[var(--muted)] shrink-0">{k}</span>
                        <span className="text-[var(--ink)] break-all text-right">{String(v ?? '')}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })
        )}
      </section>

      {/* Section 2: Legacy Single-Job Pilot Importer */}
      <section className="settings-group-card">
        <div className="settings-group-title flex items-center justify-between">
          <span>早期版本单任务归档导入 (0.1.x)</span>
          <button
            type="button"
            disabled={Boolean(busy)}
            onClick={handleChooseLegacy}
            className="studio-btn py-1 px-3 text-xs font-normal"
          >
            <FolderOpen className="w-3.5 h-3.5" />
            <span>选择旧 data 目录</span>
          </button>
        </div>

        <div className="py-3 text-xs text-[var(--muted)]">
          当前扫描源：{legacyStatus?.source ?? '未选择'}
        </div>

        {legacyStatus?.source && sourceJobs.length === 0 && <p className="text-xs text-[var(--muted)]">此目录没有待归档的兼容任务。</p>}
        {sourceJobs.length > 0 && (
          <div className="pb-3 space-y-1.5">
            <div className="text-xs font-medium text-[var(--ink-soft)]">可导入任务</div>
            {sourceJobs.map((job) => (
              <div
                key={job.id}
                className="flex items-center justify-between rounded-[10px] bg-[var(--surface-2)]/60 px-3 py-2 text-xs"
              >
                <span className="truncate text-[var(--ink)]">{job.title ?? job.id}</span>
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => handleLegacyImport(job.id)}
                  className="studio-btn py-1 px-2.5 text-xs"
                >
                  导入
                </button>
              </div>
            ))}
          </div>
        )}

        {legacyStatus?.imports && legacyStatus.imports.length > 0 && (
          <div className="pb-3 space-y-1.5">
            <div className="text-xs font-medium text-[var(--ink-soft)]">已归档任务</div>
            {legacyStatus.imports.map((job) => (
              <div
                key={job.id}
                className="flex items-center justify-between rounded-[10px] bg-[var(--surface-2)]/60 px-3 py-2 text-xs"
              >
                <span className="truncate text-[var(--ink)]">{job.title ?? job.id}</span>
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => handleLegacyExport(job.id)}
                  className="studio-btn py-1 px-2.5 text-xs"
                >
                  <Download className="w-3 h-3" />
                  <span>导出 ZIP</span>
                </button>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
