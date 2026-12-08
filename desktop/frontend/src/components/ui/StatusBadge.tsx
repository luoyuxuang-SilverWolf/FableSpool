import { AlertCircle, CheckCircle2, Clock, Loader2, PauseCircle, Sparkles } from 'lucide-react';

const STATUS_MAP: Record<string, { label: string; tone: 'ok' | 'info' | 'warn' | 'danger' | 'muted' }> = {
  queued: { label: '排队中', tone: 'info' },
  running: { label: '运行中', tone: 'info' },
  completed: { label: '已完成', tone: 'ok' },
  adopted: { label: '已采用', tone: 'ok' },
  passed: { label: '通过', tone: 'ok' },
  pass: { label: '通过', tone: 'ok' },
  ok: { label: '就绪', tone: 'ok' },
  ready: { label: '就绪', tone: 'ok' },
  connected: { label: '已连通', tone: 'ok' },
  candidate: { label: '候选待确认', tone: 'warn' },
  blocked: { label: '需处理', tone: 'warn' },
  attention: { label: '需注意', tone: 'warn' },
  warn: { label: '需注意', tone: 'warn' },
  warning: { label: '需注意', tone: 'warn' },
  limited: { label: '受限', tone: 'warn' },
  import_held: { label: '导入待恢复', tone: 'warn' },
  incompatible: { label: '版本不兼容', tone: 'warn' },
  starting: { label: '启动中', tone: 'info' },
  downloading: { label: '下载中', tone: 'info' },
  verifying: { label: '校验中', tone: 'info' },
  pausing: { label: '正在暂停', tone: 'warn' },
  paused: { label: '已暂停', tone: 'muted' },
  failed: { label: '失败', tone: 'danger' },
  fail: { label: '失败', tone: 'danger' },
  error: { label: '错误', tone: 'danger' },
  unreachable: { label: '未连通', tone: 'danger' },
  start_failed: { label: '启动失败', tone: 'danger' },
  missing_config: { label: '未配置', tone: 'warn' },
  missing_dependency: { label: '缺少依赖', tone: 'warn' },
  invalid_response: { label: '响应异常', tone: 'warn' },
  missing: { label: '未下载', tone: 'muted' },
  unmeasured: { label: '未测', tone: 'muted' },
  awaiting_slice: { label: '待切片', tone: 'ok' },
  sliced: { label: '已切片', tone: 'ok' },
  printed: { label: '已试装', tone: 'ok' },
};

const TONE_CLASSES: Record<string, string> = {
  ok: 'bg-[var(--ok-soft)] text-[var(--ok)] border-[var(--ok)]/25',
  info: 'bg-[var(--info-soft)] text-[var(--info)] border-[var(--info)]/25',
  warn: 'bg-[var(--warn-soft)] text-[var(--warn)] border-[var(--warn)]/25',
  danger: 'bg-[var(--danger-soft)] text-[var(--danger)] border-[var(--danger)]/25',
  muted: 'bg-[var(--surface-2)] text-[var(--muted)] border-[var(--border)]',
};

export function StatusBadge({
  status,
  customLabel,
  className = '',
}: {
  status: string;
  customLabel?: string;
  className?: string;
}) {
  const meta = STATUS_MAP[status] ?? { label: status || '未知', tone: 'muted' };
  const spinning = status === 'running' || status === 'downloading' || status === 'verifying' || status === 'starting';

  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-none whitespace-nowrap ${TONE_CLASSES[meta.tone]} ${className}`}
    >
      {spinning ? (
        <Loader2 className="w-3 h-3 animate-spin shrink-0" />
      ) : meta.tone === 'ok' ? (
        <CheckCircle2 className="w-3 h-3 shrink-0" />
      ) : meta.tone === 'danger' ? (
        <AlertCircle className="w-3 h-3 shrink-0" />
      ) : status === 'queued' ? (
        <Clock className="w-3 h-3 shrink-0" />
      ) : status === 'paused' ? (
        <PauseCircle className="w-3 h-3 shrink-0" />
      ) : status === 'candidate' ? (
        <Sparkles className="w-3 h-3 shrink-0" />
      ) : null}
      <span>{customLabel ?? meta.label}</span>
    </span>
  );
}
