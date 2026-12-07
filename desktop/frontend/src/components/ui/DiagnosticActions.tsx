import { useState } from 'react';
import { desktopCommands, normalizeError } from '@/api/tauri';
import { useLayoutStore } from '@/stores/layout';

export function DiagnosticActions({ caseId }: { caseId: string }) {
  const [exporting, setExporting] = useState(false);
  const open = () => {
    const layout = useLayoutStore.getState();
    layout.setDiagnosticFocus(caseId);
    layout.openSettings('logs');
  };
  const save = async () => {
    setExporting(true);
    const toast = useLayoutStore.getState().pushToast;
    try {
      const result = await desktopCommands.exportActivity(caseId);
      if (result) toast({ kind: 'success', title: '本次诊断已导出' });
    } catch (error) {
      toast({ kind: 'error', title: '诊断导出失败', detail: normalizeError(error).message });
    } finally {
      setExporting(false);
    }
  };
  return (
    <div className="flex flex-wrap gap-1.5">
      <button type="button" className="studio-btn px-2 py-1 text-xs" onClick={open}>查看诊断</button>
      <button type="button" className="studio-btn px-2 py-1 text-xs" disabled={exporting} onClick={() => void save()}>
        {exporting ? '正在导出…' : '导出本次诊断'}
      </button>
    </div>
  );
}
