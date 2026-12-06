import { Download, Loader2 } from 'lucide-react';
import { desktopCommands, isTauriRuntime, normalizeError } from '@/api/tauri';
import { useLayoutStore } from '@/stores/layout';
import { RELEASES_URL, useUpdateStore } from '@/stores/updates';

export function UpdatesSection() {
  const { current, available, enabled, checking, checked, installing, progress, message, check, install } = useUpdateStore();
  const pushToast = useLayoutStore((s) => s.pushToast);

  const showReleases = async () => {
    try {
      await desktopCommands.openProvider(RELEASES_URL);
    } catch (error) {
      pushToast({ kind: 'error', title: '无法打开 GitHub 发布页', detail: normalizeError(error).message });
    }
  };

  const activity = progress?.phase === 'verifying' ? '正在校验安装包签名'
    : progress?.phase === 'preparing' ? '正在准备工作区并启动安装'
    : '正在下载安装包';
  const total = progress?.phase === 'downloading' ? progress.total : null;
  const percent = total ? Math.min(100, Math.floor((progress?.received ?? 0) * 100 / total)) : null;

  return (
    <section className="settings-group-card">
      <div className="settings-group-title">关于与更新</div>
      <div className="settings-row">
        <div>
          <div className="text-sm font-medium">FableSpool v{current}</div>
          <div className="mt-1 text-xs text-[var(--muted)]">GitHub 稳定版</div>
        </div>
        <button type="button" className="studio-btn py-1.5 px-3 text-xs"
          onClick={() => void check(true)} disabled={checking || installing || !isTauriRuntime() || !enabled}>
          {checking && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
          {checking ? '正在检查…' : '检查更新'}
        </button>
      </div>
      {available && (
        <div className="settings-row items-start gap-4">
          <div className="min-w-0">
            <div className="text-sm font-medium">可更新到 v{available.version}</div>
            {available.size && <div className="mt-1 text-xs text-[var(--muted)]">{(available.size / 1024 ** 2).toFixed(1)} MB</div>}
            {available.notes && <p className="mt-2 max-h-48 overflow-y-auto whitespace-pre-wrap break-words text-xs text-[var(--ink-soft)]">{available.notes}</p>}
          </div>
          <button type="button" className="studio-btn studio-btn-primary shrink-0 py-2 px-3 text-xs"
            onClick={() => void install()} disabled={checking || installing}>
            {installing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
            {installing ? '更新中…' : '开始更新'}
          </button>
        </div>
      )}
      {installing && (
        <div className="settings-row flex-col items-stretch gap-2 text-xs" role="status">
          <span>{activity}{percent !== null ? ` · ${percent}%` : ''}</span>
          <progress className="w-full" aria-label={activity} value={percent ?? undefined} max={100} />
        </div>
      )}
      <div className="settings-row gap-4 text-xs">
        <span role="status" className={message ? 'text-[var(--danger)]' : 'text-[var(--muted)]'}>
          {message || (!enabled ? '请使用正式安装版启用应用内更新。' : checked && !available ? '已是最新稳定版。' : '')}
        </span>
        <button type="button" className="studio-btn shrink-0 py-1.5 px-3 text-xs"
          onClick={() => void showReleases()} disabled={!isTauriRuntime() || installing}>打开 GitHub 发布页</button>
      </div>
    </section>
  );
}
