import { useState } from 'react';
import { Download, Loader2 } from 'lucide-react';
import { desktopCommands, normalizeError } from '@/api/tauri';
import { useLayoutStore } from '@/stores/layout';

export function ActivityLogSection() {
  const [exporting, setExporting] = useState(false);
  const pushToast = useLayoutStore((state) => state.pushToast);

  const exportLogs = async () => {
    setExporting(true);
    try {
      const result = await desktopCommands.exportActivity();
      if (result) pushToast({ kind: 'success', title: '操作日志已导出' });
    } catch (error) {
      pushToast({ kind: 'error', title: '操作日志导出失败', detail: normalizeError(error).message });
    } finally {
      setExporting(false);
    }
  };

  return (
    <section className="settings-group-card">
      <div className="settings-group-title">本机操作日志</div>
      <div className="settings-row gap-4">
        <div>
          <div className="text-[13px] font-medium text-[var(--ink)]">导出诊断日志</div>
          <div className="text-xs text-[var(--muted)]">记录页面与后台操作、耗时和错误类型，仅存本机。导出为 ZIP，可用于排查问题。</div>
        </div>
        <button type="button" disabled={exporting} data-log-action="export-activity"
          className="studio-btn py-1.5 px-3 text-xs shrink-0" onClick={() => void exportLogs()}>
          {exporting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
          {exporting ? '正在导出…' : '导出日志'}
        </button>
      </div>
    </section>
  );
}
