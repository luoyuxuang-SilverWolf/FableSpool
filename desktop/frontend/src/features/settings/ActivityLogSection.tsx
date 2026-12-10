import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Download, Loader2 } from 'lucide-react';
import { desktopCommands, normalizeError } from '@/api/tauri';
import { useLayoutStore } from '@/stores/layout';
import type { ActivityLogEntry } from '@/types/api';

const EVENT_LABELS: Record<string, string> = {
  desktop_started: '应用启动', desktop_stopping: '应用退出', desktop_ui: '界面操作',
  operation_started: '操作开始', operation_finished: '操作结束', tool_setup: '工具配置', activity_export: '导出日志',
  environment_snapshot: '环境快照', diagnostic_check: '环境检测', tool_preflight: '安装检查',
  tool_transfer: '下载记录', tool_service: '本地服务', job_attempt: '任务尝试',
  job_stage: '任务阶段', job_result: '任务结果', cloud_stage: '云端阶段', cloud_request: '云端请求',
  repair_run: '打印修复',
};
const COMPONENTS = {
  environment: '环境', blender: 'Blender', ollama: 'Ollama', comfy: 'ComfyUI', freecad: 'FreeCAD',
  weights: '模型权重', planner: '本地规划模型', startup: '启动环境检查', generation: '本地生成', cloud: '云端生成', repair: '打印修复',
};
const STATUS_LABELS: Record<string, string> = {
  ok: '成功', partial: '部分完成', error: '失败', failed: '失败', requested: '已请求',
  checking: '检查中', downloading: '下载中', verifying: '校验中', unpacking: '解压中',
  recovering: '备份旧目录', configuring: '配置中', completed: '完成',
};
const LOG_TIME = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
});

function logDetails(entry: ActivityLogEntry) {
  if (entry.event === 'desktop_ui') return [entry.section || entry.area, entry.kind, entry.action];
  const status = entry.status || entry.phase;
  return [entry.operation || entry.tool || entry.check, entry.stage || entry.previous_phase,
    status && (STATUS_LABELS[status] ?? status), entry.error_code || entry.error_type,
    entry.http_status && `HTTP ${entry.http_status}`, entry.exit_code != null && `退出码 ${entry.exit_code}`,
    entry.missing_files?.join('、'), typeof entry.elapsed_ms === 'number' ? `${entry.elapsed_ms} ms` : '',
    entry.repeat_count && `相同结果重复 ${entry.repeat_count} 次`, entry.retry_count && `重试 ${entry.retry_count} 次`];
}

export function ActivityLogSection() {
  const [exporting, setExporting] = useState(false);
  const [entries, setEntries] = useState<ActivityLogEntry[]>([]);
  const [following, setFollowing] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [component, setComponent] = useState('');
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [caseQuery, setCaseQuery] = useState('');
  const [previewError, setPreviewError] = useState('');
  const latest = useRef<ActivityLogEntry[]>([]);
  const follow = useRef(true);
  const scroller = useRef<HTMLDivElement>(null);
  const pushToast = useLayoutStore((state) => state.pushToast);
  const caseId = useLayoutStore((state) => state.diagnosticFocus);
  const setCaseId = useLayoutStore((state) => state.setDiagnosticFocus);

  useEffect(() => {
    let active = true;
    let timer: number;
    follow.current = true;
    latest.current = [];
    setEntries([]);
    setFollowing(true);
    setLoaded(false);
    const refresh = async () => {
      try {
        const next = await desktopCommands.activityPreview({
          component: component || undefined, errorsOnly, caseId: caseId || undefined,
        });
        if (!active) return;
        const previous = latest.current;
        if (previous.length !== next.length || previous[0]?.key !== next[0]?.key ||
            previous.at(-1)?.key !== next.at(-1)?.key) {
          latest.current = next;
          if (follow.current) setEntries(next);
        }
        setPreviewError('');
        setLoaded(true);
      } catch (error) {
        if (active) setPreviewError(normalizeError(error).message);
      } finally {
        if (active) timer = window.setTimeout(refresh, 1000);
      }
    };
    void refresh();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [caseId, component, errorsOnly]);

  useLayoutEffect(() => {
    const view = scroller.current;
    if (view && following) view.scrollTop = view.scrollHeight;
  }, [entries, following]);

  const returnToLatest = () => {
    follow.current = true;
    setFollowing(true);
    setEntries(latest.current);
  };

  const trackScroll = () => {
    const view = scroller.current;
    if (!view) return;
    const atEnd = view.scrollHeight - view.scrollTop - view.clientHeight <= 8;
    if (atEnd === follow.current) return;
    if (atEnd) {
      returnToLatest();
    } else {
      follow.current = false;
      setFollowing(false);
    }
  };

  const exportLogs = async (currentCase?: string) => {
    setExporting(true);
    try {
      const result = await desktopCommands.exportActivity(currentCase);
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
      <div className="px-4 py-3">
        <div className="flex flex-wrap items-center gap-2 pb-3">
          <select aria-label="日志组件" className="studio-select px-2 py-1.5 text-xs" value={component}
            onChange={(event) => setComponent(event.target.value)}>
            <option value="">全部组件</option>
            {Object.entries(COMPONENTS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <label className="flex items-center gap-1.5 text-xs text-[var(--ink)]">
            <input type="checkbox" checked={errorsOnly} onChange={(event) => setErrorsOnly(event.target.checked)} />
            仅看失败
          </label>
          {!caseId && <form className="flex items-center gap-1" onSubmit={(event) => {
            event.preventDefault();
            if (/^[0-9a-f]{32}$/i.test(caseQuery.trim())) {
              setComponent('');
              setErrorsOnly(false);
              setCaseId(caseQuery.trim().toLowerCase());
            }
          }}>
            <input type="search" aria-label="诊断或任务编号" placeholder="诊断或任务编号" maxLength={32}
              value={caseQuery} onChange={(event) => setCaseQuery(event.target.value)}
              className="studio-input px-2 py-1.5 text-xs" />
            <button type="submit" className="studio-btn px-2 py-1 text-xs"
              disabled={!/^[0-9a-f]{32}$/i.test(caseQuery.trim())}>查询</button>
          </form>}
          {caseId && <>
            <span className="break-all font-mono-num text-xs text-[var(--muted)]">诊断编号 {caseId}</span>
            <button type="button" className="studio-btn px-2 py-1 text-xs" onClick={() => setCaseId(null)}>清除编号筛选</button>
            <button type="button" className="studio-btn px-2 py-1 text-xs" disabled={exporting}
              onClick={() => void exportLogs(caseId)}>导出本次诊断</button>
          </>}
        </div>
        <div className="flex items-center justify-between gap-3 pb-2">
          <h3 className="text-[13px] font-medium text-[var(--ink)]">实时预览</h3>
          {!following && <button type="button" className="studio-btn py-1 px-2 text-xs" onClick={returnToLatest}>
            回到最新
          </button>}
        </div>
        {previewError && <p role="status" className="mb-2 text-xs text-[var(--danger)]">暂时无法读取日志。{previewError}</p>}
        <div ref={scroller} onScroll={trackScroll} tabIndex={0} aria-label="操作日志实时预览"
          className="max-h-80 min-h-24 overflow-y-auto rounded-lg bg-[var(--bg)]">
          {entries.length === 0 && <p className="px-3 py-3 text-xs text-[var(--muted)]">
            {loaded ? '暂无日志' : '正在读取日志…'}
          </p>}
          <ol className="divide-y divide-[var(--line)]">
            {entries.map((entry) => {
              const time = new Date(entry.time);
              const formatted = Number.isNaN(time.getTime()) ? '' : LOG_TIME.format(time);
              const failed = ['error', 'failed', 'partial'].includes(entry.status || entry.phase || '');
              return <li key={entry.key} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-3 py-2 text-xs">
                <time dateTime={entry.time} className="font-mono-num text-[var(--muted)]">{formatted}</time>
                <span className={failed ? 'text-[var(--danger)]' : 'text-[var(--ink)]'}>
                  {EVENT_LABELS[entry.event] ?? entry.event}
                </span>
                <span className="min-w-0 break-all text-[var(--muted)]">{logDetails(entry).filter(Boolean).join(' · ')}</span>
                {entry.case_id && entry.case_id !== caseId && <button type="button"
                  className="studio-btn px-2 py-0.5 text-xs" onClick={() => {
                    setComponent('');
                    setErrorsOnly(false);
                    setCaseId(entry.case_id ?? null);
                  }}>查看本次诊断</button>}
              </li>;
            })}
          </ol>
        </div>
      </div>
    </section>
  );
}
