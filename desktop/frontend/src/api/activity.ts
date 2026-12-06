import { desktopCommands, isTauriRuntime } from '@/api/tauri';
import { useLayoutStore } from '@/stores/layout';

export function observeDesktopActivity(): (() => void) | undefined {
  if (!isTauriRuntime()) return;

  const events: { kind: string; area: string; section: string; action: string }[] = [];
  let timer: number | undefined;
  let sending = false;
  let stopped = false;

  async function flush() {
    timer = undefined;
    if (sending || events.length === 0) return;
    sending = true;
    const batch = events.splice(0, 64);
    try {
      await desktopCommands.recordActivity(batch);
    } catch {
      events.unshift(...batch);
    } finally {
      sending = false;
      if (!stopped && events.length > 0) timer = window.setTimeout(flush, 750);
    }
  }

  function record(kind: string, action = '') {
    const { area, settingsSection } = useLayoutStore.getState();
    events.push({ kind, area, section: area === 'settings' ? settingsSection : '', action });
    if (events.length > 512) events.splice(0, events.length - 512);
    if (timer === undefined && !sending) timer = window.setTimeout(flush, 80);
  }

  const click = (event: MouseEvent) => {
    if (!(event.target instanceof Element)) return;
    const control = event.target.closest('button, a, [role="button"], [role="tab"], [data-log-action]');
    if (control) record('click', control.getAttribute('data-log-action') || (control.matches('a') ? 'link' : 'button'));
  };
  const change = (event: Event) => {
    const control = event.target;
    if (control instanceof HTMLSelectElement) record('change', 'selection');
    else if (control instanceof HTMLInputElement) record('change', control.type === 'checkbox' ? 'toggle' : 'input');
    else if (control instanceof HTMLTextAreaElement) record('change', 'input');
  };
  const key = (event: KeyboardEvent) => {
    if (event.repeat) return;
    if (event.key === 'Escape') record('shortcut', 'escape');
    if (event.ctrlKey || event.metaKey) {
      if (event.key === ',') record('shortcut', 'settings');
      if (event.key.toLowerCase() === 'n') record('shortcut', 'new-task');
    }
  };
  const error = () => record('error');
  const unsubscribe = useLayoutStore.subscribe((state, previous) => {
    if (state.area !== previous.area || state.settingsSection !== previous.settingsSection) record('navigate');
  });
  record('navigate');
  window.addEventListener('click', click, true);
  window.addEventListener('change', change, true);
  window.addEventListener('keydown', key, true);
  window.addEventListener('error', error);
  window.addEventListener('unhandledrejection', error);

  return () => {
    stopped = true;
    unsubscribe();
    window.clearTimeout(timer);
    void flush();
    window.removeEventListener('click', click, true);
    window.removeEventListener('change', change, true);
    window.removeEventListener('keydown', key, true);
    window.removeEventListener('error', error);
    window.removeEventListener('unhandledrejection', error);
  };
}
