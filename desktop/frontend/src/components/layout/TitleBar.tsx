import { useEffect, useState } from 'react';
import {
  ArrowLeft,
  FolderOpen,
  Maximize2,
  Minimize2,
  Minus,
  Moon,
  PanelLeft,
  PanelRight,
  Settings,
  Sparkles,
  Sun,
  Wrench,
  X,
} from 'lucide-react';
import { desktopCommands, isTauriRuntime, normalizeError } from '@/api/tauri';
import { useLayoutStore } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';

export function TitleBar() {
  const area = useLayoutStore((s) => s.area);
  const setArea = useLayoutStore((s) => s.setArea);
  const openSettings = useLayoutStore((s) => s.openSettings);
  const closeSettings = useLayoutStore((s) => s.closeSettings);
  const sidebarCollapsed = useLayoutStore((s) => s.sidebarCollapsed);
  const inspectorCollapsed = useLayoutStore((s) => s.inspectorCollapsed);
  const toggleSidebar = useLayoutStore((s) => s.toggleSidebar);
  const toggleInspector = useLayoutStore((s) => s.toggleInspector);
  const pushToast = useLayoutStore((s) => s.pushToast);

  const theme = usePreferencesStore((s) => s.theme);
  const setPreference = usePreferencesStore((s) => s.setPreference);

  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    if (!isTauriRuntime()) return;
    let alive = true;
    const sync = () => {
      desktopCommands
        .isWindowMaximized()
        .then((val) => {
          if (alive) setMaximized(val);
        })
        .catch(() => {});
    };
    sync();
    let timer = 0;
    const onResize = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(sync, 80);
    };
    window.addEventListener('resize', onResize);
    return () => {
      alive = false;
      window.clearTimeout(timer);
      window.removeEventListener('resize', onResize);
    };
  }, []);

  const handleOpenExports = async () => {
    try {
      await desktopCommands.openExportLocation();
    } catch (err) {
      pushToast({ kind: 'error', title: '无法打开导出目录', detail: normalizeError(err).message });
    }
  };

  const isLight =
    theme === 'light' ||
    (theme === 'system' &&
      typeof window !== 'undefined' &&
      window.matchMedia('(prefers-color-scheme: light)').matches);

  const toggleTheme = () => {
    setPreference('theme', isLight ? 'dark' : 'light');
  };

  return (
    <header
      data-tauri-drag-region
      className="h-10 shrink-0 bg-[var(--surface-rail)] border-b border-[var(--border)] flex items-center justify-between px-3 select-none z-40"
    >
      {/* Left Area: Exact "← 返回" in Settings (matching all 10 screenshots), or Brand + Workbench Switcher */}
      <div className="flex items-center gap-2.5" data-tauri-drag-region>
        {area === 'settings' ? (
          <button
            type="button"
            onClick={closeSettings}
            className="inline-flex items-center gap-1.5 px-2 py-1 rounded-lg text-[13px] font-medium text-[var(--ink-soft)] hover:text-[var(--ink)] hover:bg-[var(--surface-2)] transition-colors cursor-pointer"
          >
            <ArrowLeft className="w-4 h-4" />
            <span>返回</span>
          </button>
        ) : (
          <>
            <div className="flex items-center gap-2 pl-0.5 pr-1" data-tauri-drag-region>
              <img
                src="/app-mark.png"
                alt="FableSpool"
                className="w-[18px] h-[18px] rounded-[5px] object-contain"
                draggable={false}
              />
              <span className="text-[13px] font-semibold tracking-tight text-[var(--ink)]">FableSpool</span>
            </div>

            <nav
              aria-label="工作台切换"
              className="flex items-center gap-0.5 p-[3px] rounded-[10px] bg-[var(--surface-2)] border border-[var(--border)]"
            >
              <button
                type="button"
                onClick={() => setArea('generate')}
                className={`flex items-center gap-1.5 px-3 py-1 rounded-[7px] text-xs font-medium transition-all cursor-pointer ${
                  area === 'generate'
                    ? 'bg-[var(--surface-1)] text-[var(--ink)] shadow-xs border border-[var(--border-strong)] font-semibold'
                    : 'text-[var(--muted)] hover:text-[var(--ink-soft)] border border-transparent'
                }`}
              >
                <Sparkles className={`w-3.5 h-3.5 ${area === 'generate' ? 'text-[var(--accent)]' : ''}`} />
                <span>模型生成</span>
              </button>
              <button
                type="button"
                onClick={() => setArea('repair')}
                className={`flex items-center gap-1.5 px-3 py-1 rounded-[7px] text-xs font-medium transition-all cursor-pointer ${
                  area === 'repair'
                    ? 'bg-[var(--surface-1)] text-[var(--ink)] shadow-xs border border-[var(--border-strong)] font-semibold'
                    : 'text-[var(--muted)] hover:text-[var(--ink-soft)] border border-transparent'
                }`}
              >
                <Wrench className={`w-3.5 h-3.5 ${area === 'repair' ? 'text-[var(--accent)]' : ''}`} />
                <span>3D 打印修复</span>
              </button>
            </nav>
          </>
        )}
      </div>

      {/* Center Drag Region */}
      <div className="flex-1 h-full" data-tauri-drag-region />

      {/* Right Area: Minimalist window actions + Native Windows min/max/close */}
      <div className="flex items-center gap-1">
        {area !== 'settings' && (
          <>
            <button
              type="button"
              onClick={handleOpenExports}
              className="w-7 h-7 flex items-center justify-center rounded-md text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] transition-colors cursor-pointer"
              title="打开导出文件夹"
            >
              <FolderOpen className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={toggleSidebar}
              className={`w-7 h-7 flex items-center justify-center rounded-md transition-colors cursor-pointer ${
                sidebarCollapsed
                  ? 'text-[var(--muted)] hover:bg-[var(--surface-2)]'
                  : 'text-[var(--ink-soft)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)]'
              }`}
              title="切换左侧列表栏"
            >
              <PanelLeft className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={toggleInspector}
              className={`w-7 h-7 flex items-center justify-center rounded-md transition-colors cursor-pointer ${
                inspectorCollapsed
                  ? 'text-[var(--muted)] hover:bg-[var(--surface-2)]'
                  : 'text-[var(--ink-soft)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)]'
              }`}
              title="切换右侧参数栏"
            >
              <PanelRight className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={toggleTheme}
              className="w-7 h-7 flex items-center justify-center rounded-md text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] transition-colors cursor-pointer"
              title={isLight ? '切换深色模式' : '切换浅色模式'}
            >
              {isLight ? <Moon className="w-3.5 h-3.5" /> : <Sun className="w-3.5 h-3.5" />}
            </button>
            <button
              type="button"
              onClick={() => openSettings('providers')}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium text-[var(--ink-soft)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] transition-colors cursor-pointer"
              title="打开设置 (Ctrl+,)"
            >
              <Settings className="w-3.5 h-3.5" />
              <span>设置</span>
            </button>
            <div className="h-3.5 w-px bg-[var(--border-strong)] mx-1" />
          </>
        )}

        <button
          type="button"
          onClick={() => desktopCommands.minimizeWindow().catch(() => {})}
          className="w-9 h-7 flex items-center justify-center rounded-md text-[var(--ink-soft)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] transition-colors cursor-pointer"
          aria-label="最小化"
          title="最小化"
        >
          <Minus className="w-3.5 h-3.5" />
        </button>
        <button
          type="button"
          onClick={() => desktopCommands.toggleMaximizeWindow().catch(() => {})}
          className="w-9 h-7 flex items-center justify-center rounded-md text-[var(--ink-soft)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] transition-colors cursor-pointer"
          aria-label={maximized ? '还原窗口' : '最大化'}
          title={maximized ? '还原窗口' : '最大化'}
        >
          {maximized ? <Minimize2 className="w-3.5 h-3.5" /> : <Maximize2 className="w-3.5 h-3.5" />}
        </button>
        <button
          type="button"
          onClick={() => desktopCommands.closeWindow().catch(() => {})}
          className="w-9 h-7 flex items-center justify-center rounded-md text-[var(--ink-soft)] hover:bg-red-500 hover:text-white transition-colors cursor-pointer"
          aria-label="关闭窗口"
          title="关闭"
        >
          <X className="w-4 h-4" />
        </button>
      </div>
    </header>
  );
}
