import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Diamond,
  Inbox,
  Plus,
  RotateCw,
  Search,
} from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { normalizeError, workbenchRequest } from '@/api/tauri';
import { useJobsList } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';
import { StatusBadge } from '@/components/ui/StatusBadge';
import type { JobFilter, JobListResponse, JobSummary } from '@/types/api';

export function TaskSidebar({ onNewTask }: { onNewTask: () => void }) {
  const qc = useQueryClient();
  const selectedJobId = useLayoutStore((s) => s.selectedJobId);
  const setSelectedJobId = useLayoutStore((s) => s.setSelectedJobId);
  const setGenerateTab = useLayoutStore((s) => s.setGenerateTab);
  const jobSearch = useLayoutStore((s) => s.jobSearch);
  const setJobSearch = useLayoutStore((s) => s.setJobSearch);
  const jobFilter = useLayoutStore((s) => s.jobFilter);
  const setJobFilter = useLayoutStore((s) => s.setJobFilter);
  const pushToast = useLayoutStore((s) => s.pushToast);
  const autoSwitchLiveTab = usePreferencesStore((s) => s.autoSwitchLiveTab);

  const [debouncedSearch, setDebouncedSearch] = useState(jobSearch);
  const [extraItems, setExtraItems] = useState<JobSummary[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [restartingQueue, setRestartingQueue] = useState(false);

  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedSearch(jobSearch), 220);
    return () => window.clearTimeout(t);
  }, [jobSearch]);

  const { data, isLoading, isFetching, refetch } = useJobsList(jobFilter, debouncedSearch);

  useEffect(() => {
    setExtraItems([]);
    setNextCursor(data?.next_cursor ?? null);
  }, [data?.next_cursor, jobFilter, debouncedSearch]);

  const allItems = [...(data?.items ?? []), ...extraItems];

  const handleLoadMore = async () => {
    if (!nextCursor || loadingMore) return;
    setLoadingMore(true);
    try {
      const params = new URLSearchParams({
        view: 'summary',
        limit: '50',
        filter: jobFilter,
        cursor: nextCursor,
      });
      if (debouncedSearch.trim()) params.set('q', debouncedSearch.trim());
      const page = await workbenchRequest<JobListResponse>(`/api/jobs?${params.toString()}`);
      setExtraItems((prev) => [...prev, ...page.items]);
      setNextCursor(page.next_cursor ?? null);
    } catch (err) {
      pushToast({ kind: 'error', title: '加载更多失败', detail: normalizeError(err).message });
    } finally {
      setLoadingMore(false);
    }
  };

  const handleRestartQueue = async () => {
    setRestartingQueue(true);
    try {
      await workbenchRequest('/api/queue/restart', {});
      await qc.invalidateQueries({ queryKey: ['jobs'] });
      pushToast({ kind: 'success', title: '后台队列已重启' });
    } catch (err) {
      pushToast({ kind: 'error', title: '队列重启失败', detail: normalizeError(err).message });
    } finally {
      setRestartingQueue(false);
    }
  };

  const isCreatingNew = selectedJobId === null;

  return (
    <aside className="h-full flex flex-col bg-[var(--surface-rail)] border-x border-[var(--border)] overflow-hidden select-none">
      {/* Top Header Row ABOVE Search Bar — Exact match to 0.2 Reference Images #1 & #2 */}
      <div className="px-3.5 pt-3.5 pb-2.5 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[15px] font-semibold text-[var(--ink)]">任务</span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => refetch()}
              className="studio-btn w-8 h-8 p-0 rounded-full"
              title="刷新任务列表"
            >
              <RotateCw className={`w-3.5 h-3.5 text-[var(--ink-soft)] ${isFetching ? 'animate-spin' : ''}`} />
            </button>
            <button
              type="button"
              onClick={onNewTask}
              className={`studio-btn h-8 px-3 rounded-full text-xs font-semibold ${
                isCreatingNew ? 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]' : ''
              }`}
            >
              <Plus className="w-3.5 h-3.5" />
              <span>新建任务</span>
            </button>
          </div>
        </div>

        {/* Search Input */}
        <div className="relative flex items-center">
          <Search className="w-3.5 h-3.5 text-[var(--muted)] absolute left-3 pointer-events-none" />
          <input
            type="search"
            value={jobSearch}
            onChange={(e) => setJobSearch(e.target.value)}
            placeholder="搜索任务"
            className="studio-input pl-8 py-1.5 text-xs rounded-[10px]"
          />
        </div>

        {/* Status Filter Dropdown (clean match to "全部状态 ⌄" in Images #1 & #2) */}
        <select
          value={jobFilter}
          onChange={(e) => setJobFilter(e.target.value as JobFilter)}
          className="studio-select py-1.5 text-xs rounded-[10px]"
        >
          <option value="all">全部状态</option>
          <option value="active">正在运行</option>
          <option value="attention">需要处理</option>
          <option value="done">资产已输出</option>
        </select>

        {data && data.worker_online === false && (
          <div className="rounded-[12px] bg-[var(--danger-soft)] border border-[var(--danger)]/30 p-2.5 space-y-2">
            <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--danger)]">
              <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
              <span>后台队列已停止</span>
            </div>
            <button
              type="button"
              onClick={handleRestartQueue}
              disabled={restartingQueue}
              className="studio-btn studio-btn-danger w-full py-1 text-[11px]"
            >
              {restartingQueue ? '重启中...' : '重启生产队列'}
            </button>
          </div>
        )}
      </div>

      {/* Section Label */}
      <div className="px-3.5 pt-1 pb-1.5 text-[11.5px] font-medium text-[var(--muted)]">
        最近任务
      </div>

      {/* Scrollable Task List */}
      <div className="flex-1 overflow-y-auto px-2.5 pb-3 space-y-1">
        {isLoading && (
          <div className="py-10 text-center text-xs text-[var(--muted)]">正在读取任务列表...</div>
        )}

        {!isLoading && allItems.length === 0 && (
          <div className="py-12 px-4 text-center">
            <Inbox className="w-6 h-6 text-[var(--muted)] mx-auto mb-2 opacity-50" />
            <p className="text-xs font-medium text-[var(--ink-soft)]">暂无历史任务</p>
            <p className="mt-1 text-[11px] text-[var(--muted)]">在中间添加参考图并点击开始任务</p>
          </div>
        )}

        {allItems.map((job) => {
          const isSelected = job.id === selectedJobId;
          const title = job.title ?? job.request?.title ?? `任务 ${job.id.slice(0, 8)}`;
          const displayStatus = job.display_status ?? (job.migration?.held ? 'import_held' : job.status);
          const statusLabel = job.status === 'completed' ? '资产已输出' : undefined;

          return (
            <button
              key={job.id}
              type="button"
              onClick={() => {
                setSelectedJobId(job.id);
                if ((job.status === 'queued' || job.status === 'running') && autoSwitchLiveTab) {
                  setGenerateTab('live');
                } else {
                  setGenerateTab('assets');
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
                <span className="text-[13px] truncate">{title}</span>
              </div>
              <StatusBadge status={displayStatus} customLabel={statusLabel} className="shrink-0" />
            </button>
          );
        })}

        {nextCursor && (
          <button
            type="button"
            onClick={handleLoadMore}
            disabled={loadingMore}
            className="studio-btn w-full py-1.5 mt-2 text-xs"
          >
            {loadingMore ? '加载中...' : '载入更多'}
          </button>
        )}
      </div>
    </aside>
  );
}
