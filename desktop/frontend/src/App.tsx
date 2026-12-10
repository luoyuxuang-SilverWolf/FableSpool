import { useEffect, useRef } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { isTauriRuntime, normalizeError, workbenchRequest } from '@/api/tauri';
import { observeDesktopActivity } from '@/api/activity';
import { useLayoutStore } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';
import { useGenerateDraftStore } from '@/stores/generateDraft';
import { useUpdateStore } from '@/stores/updates';
import { TitleBar } from '@/components/layout/TitleBar';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { ToastHost } from '@/components/ui/ToastHost';
import { GenerateWorkbench } from '@/features/generate/GenerateWorkbench';
import { RepairWorkbench } from '@/features/repair/RepairWorkbench';
import { SettingsStudio } from '@/features/settings/SettingsStudio';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

function StudioShell() {
  const area = useLayoutStore((s) => s.area);
  const openSettings = useLayoutStore((s) => s.openSettings);
  const closeSettings = useLayoutStore((s) => s.closeSettings);
  const setArea = useLayoutStore((s) => s.setArea);
  const setSelectedJobId = useLayoutStore((s) => s.setSelectedJobId);
  const setGenerateTab = useLayoutStore((s) => s.setGenerateTab);
  const applyToDom = usePreferencesStore((s) => s.applyToDom);
  const keepAwake = usePreferencesStore((s) => s.keepAwakeDuringJob);
  const powerSync = useRef(Promise.resolve());
  const updateVersion = useUpdateStore((s) => s.available?.version);
  const installingUpdate = useUpdateStore((s) => s.installing);

  useEffect(observeDesktopActivity, []);

  useEffect(() => {
    if (!isTauriRuntime()) return;
    const check = () => { void useUpdateStore.getState().check(); };
    const start = window.setTimeout(check, 4000);
    const periodic = window.setInterval(check, 6 * 60 * 60 * 1000);
    return () => {
      window.clearTimeout(start);
      window.clearInterval(periodic);
    };
  }, []);

  // Apply theme, accent & WebView zoom on boot and system theme change
  useEffect(() => {
    applyToDom();
    const media = window.matchMedia('(prefers-color-scheme: light)');
    const onChange = () => applyToDom();
    media.addEventListener('change', onChange);
    return () => media.removeEventListener('change', onChange);
  }, [applyToDom]);

  useEffect(() => {
    if (!isTauriRuntime()) return;
    let cancelled = false;
    let timer: number | undefined;
    let attempts = 0;
    const sync = async () => {
      if (cancelled) return;
      try {
        await workbenchRequest('/api/runtime/preferences', { keep_awake: keepAwake });
      } catch (error) {
        if (cancelled) return;
        const failure = normalizeError(error);
        if (++attempts < 4 && ['engine_busy', 'engine_timeout', 'engine_disconnected'].includes(failure.code)) {
          timer = window.setTimeout(() => { powerSync.current = powerSync.current.then(sync); }, 500 * attempts);
        } else {
          useLayoutStore.getState().pushToast({ kind: 'error', title: '无法保存系统休眠设置', detail: failure.message });
        }
      }
    };
    powerSync.current = powerSync.current.then(sync);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [keepAwake]);

  // Global keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === ',') {
        e.preventDefault();
        if (useLayoutStore.getState().area === 'settings') {
          closeSettings();
        } else {
          openSettings();
        }
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'n') {
        e.preventDefault();
        useGenerateDraftStore.getState().resetDraft();
        setArea('generate');
        setSelectedJobId(null);
        setGenerateTab('compose');
      } else if (e.key === 'Escape' && useLayoutStore.getState().area === 'settings') {
        closeSettings();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [closeSettings, openSettings, setArea, setGenerateTab, setSelectedJobId]);

  // Prevent browser default file-open drop outside upload slots
  useEffect(() => {
    const prevent = (e: DragEvent) => {
      if (e.dataTransfer?.types.includes('Files')) {
        e.preventDefault();
      }
    };
    window.addEventListener('dragover', prevent);
    window.addEventListener('drop', prevent);
    return () => {
      window.removeEventListener('dragover', prevent);
      window.removeEventListener('drop', prevent);
    };
  }, []);

  return (
    <div className="h-screen w-screen flex flex-col overflow-hidden bg-[var(--bg)] text-[var(--ink)]">
      <TitleBar />

      {updateVersion && (
        <div className="flex items-center justify-between gap-4 bg-[var(--accent-soft)] border-b border-[var(--accent-border)] px-4 py-1.5 text-xs">
          <span>{installingUpdate ? '正在更新 FableSpool' : `FableSpool v${updateVersion} 可更新`}</span>
          <button type="button" className="studio-btn px-2.5 py-1 text-xs" onClick={() => openSettings('updates')}>查看版本</button>
        </div>
      )}

      {!isTauriRuntime() && (
        <div className="bg-[var(--warn-soft)] border-b border-[var(--warn)]/30 px-4 py-1.5 text-center text-xs text-[var(--warn)]">
          当前处于独立界面预览模式（未连接 Tauri 原生桌面引擎），请通过 Start FableSpool.cmd 启动完整桌面客户端。
        </div>
      )}

      <div className="flex flex-1 min-w-0 min-h-0 overflow-hidden">
        {area === 'generate' && <GenerateWorkbench />}
        {area === 'repair' && <RepairWorkbench />}
        {area === 'settings' && <SettingsStudio />}
      </div>

      <ConfirmDialog />
      <ToastHost />
    </div>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <StudioShell />
    </QueryClientProvider>
  );
}

export default App;
