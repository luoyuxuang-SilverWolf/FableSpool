import { useState } from 'react';
import {
  Diamond,
  Inbox,
  Loader2,
  Plus,
  RotateCw,
  Search,
} from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { desktopCommands, normalizeError } from '@/api/tauri';
import { queryKeys, useRepairProjects } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { StatusBadge } from '@/components/ui/StatusBadge';
import type { RepairProjectSummary } from '@/types/api';

function deriveRepairStatus(p: RepairProjectSummary): string {
  if (p.operation?.state === 'running') return 'running';
  if (p.operation?.state === 'failed') return 'failed';
  if (p.candidate) return 'candidate';
  if (p.result) return 'adopted';
  if (p.latest) return 'ok';
  return 'missing';
}

function deriveRepairLabel(p: RepairProjectSummary): string | undefined {
  if (p.operation?.state === 'running') return '处理中';
  if (p.operation?.state === 'failed') return '失败';
  if (p.candidate) return '待确认';
  if (p.result) return '已采用';
  if (p.latest) return '已检测';
  return '待检测';
}

export function RepairSidebar() {
  const qc = useQueryClient();
  const selectedRepairId = useLayoutStore((s) => s.selectedRepairId);
  const setSelectedRepairId = useLayoutStore((s) => s.setSelectedRepairId);
  const setRepairTab = useLayoutStore((s) => s.setRepairTab);
  const repairSearch = useLayoutStore((s) => s.repairSearch);
  const setRepairSearch = useLayoutStore((s) => s.setRepairSearch);
  const repairFilter = useLayoutStore((s) => s.repairFilter);
  const setRepairFilter = useLayoutStore((s) => s.setRepairFilter);
  const pushToast = useLayoutStore((s) => s.pushToast);

  const [importing, setImporting] = useState(false);
  const { data: projects = [], isLoading, isFetching, refetch } = useRepairProjects();

  const handleImport = async () => {
    setImporting(true);
    try {
      const res = await desktopCommands.chooseRepairModel();
      if (res?.id) {
        await qc.invalidateQueries({ queryKey: queryKeys.repairs });
        setSelectedRepairId(res.id);
        setRepairTab('params');
        pushToast({ kind: 'success', title: '模型已导入修复工作台' });
      }
    } catch (err) {
      pushToast({ kind: 'error', title: '导入失败', detail: normalizeError(err).message });
    } finally {
      setImporting(false);
    }
  };

  const q = repairSearch.trim().toLowerCase();
  const safeProjects = Array.isArray(projects) ? projects : [];
  const filtered = safeProjects.filter((p) => {
    if (q && !(p.name ?? '').toLowerCase().includes(q) && !(p.format ?? '').toLowerCase().includes(q)) {
      return false;
    }
    const st = deriveRepairStatus(p);
    if (repairFilter === 'active') return st === 'running';
    if (repairFilter === 'attention') return st === 'failed' || st === 'candidate';
    if (repairFilter === 'done') return st === 'adopted';
    return true;
  });

  return (
    <aside className="h-full flex flex-col bg-[var(--surface-rail)] border-x border-[var(--border)] overflow-hidden select-none">
      {/* Top Header Row ABOVE Search Bar — Consistent with TaskSidebar */}
      <div className="px-3.5 pt-3.5 pb-2.5 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[15px] font-semibold text-[var(--ink)]">修复</span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => refetch()}
              className="studio-btn w-8 h-8 p-0 rounded-full"
              title="刷新项目列表"
            >
              <RotateCw className={`w-3.5 h-3.5 text-[var(--ink-soft)] ${isFetching ? 'animate-spin' : ''}`} />
            </button>
            <button
              type="button"
              disabled={importing}
              onClick={handleImport}
              className="studio-btn h-8 px-3 rounded-full text-xs font-semibold"
            >
              {importing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />}
              <span>{importing ? '导入中' : '导入模型'}</span>
            </button>
          </div>
        </div>

        <div className="relative flex items-center">
          <Search className="w-3.5 h-3.5 text-[var(--muted)] absolute left-3 pointer-events-none" />
          <input
            type="search"
            value={repairSearch}
            onChange={(e) => setRepairSearch(e.target.value)}
            placeholder="搜索修复项目"
            className="studio-input pl-8 py-1.5 text-xs rounded-[10px]"
          />
        </div>

        <select
          value={repairFilter}
          onChange={(e) => setRepairFilter(e.target.value as 'all' | 'active' | 'attention' | 'done')}
          className="studio-select py-1.5 text-xs rounded-[10px]"
        >
          <option value="all">全部状态</option>
          <option value="active">正在运行</option>
          <option value="attention">候选待确认</option>
          <option value="done">已采用</option>
        </select>
      </div>

      <div className="px-3.5 pt-1 pb-1.5 text-[11.5px] font-medium text-[var(--muted)]">
        修复项目
      </div>

      {/* Project List */}
      <div className="flex-1 overflow-y-auto px-2.5 pb-3 space-y-1">
        {isLoading && (
          <div className="py-10 text-center text-xs text-[var(--muted)]">正在加载修复项目...</div>
        )}

        {!isLoading && filtered.length === 0 && (
          <div className="py-12 px-4 text-center">
            <Inbox className="w-6 h-6 text-[var(--muted)] mx-auto mb-2 opacity-50" />
            <p className="text-xs font-medium text-[var(--ink-soft)]">暂无修复项目</p>
            <p className="mt-1 text-[11px] text-[var(--muted)]">点击右上方「+ 导入模型」载入 STL / OBJ / GLB / 3MF</p>
          </div>
        )}

        {filtered.map((p) => {
          const isSelected = p.id === selectedRepairId;
          const st = deriveRepairStatus(p);

          return (
            <button
              key={p.id}
              type="button"
              onClick={() => {
                setSelectedRepairId(p.id);
                if (p.operation?.state === 'running') {
                  setRepairTab('live');
                } else if (p.candidate || p.result || p.latest) {
                  setRepairTab('report');
                } else {
                  setRepairTab('params');
                }
              }}
              className={`w-full flex items-center justify-between gap-2 px-3 py-2.5 rounded-[10px] text-left transition-colors cursor-pointer ${
                isSelected
                  ? 'bg-[var(--surface-2)] text-[var(--ink)] font-medium'
                  : 'text-[var(--ink-soft)] hover:bg-[var(--surface-2)]/55 hover:text-[var(--ink)]'
              }`}
            >
              <div className="flex items-center gap-2 min-w-0">
                <Diamond className="w-3 h-3 text-[var(--muted)] shrink-0" />
                <div className="min-w-0">
                  <div className="text-[13px] truncate">{p.name}</div>
                  <div className="text-[10.5px] text-[var(--muted)] uppercase font-mono-num">
                    {p.source_job ? '送修' : '本机'} · {p.format}
                  </div>
                </div>
              </div>
              <StatusBadge status={st} customLabel={deriveRepairLabel(p)} className="shrink-0" />
            </button>
          );
        })}
      </div>
    </aside>
  );
}
