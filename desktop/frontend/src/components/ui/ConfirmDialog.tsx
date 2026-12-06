import { useEffect } from 'react';
import { AlertTriangle, HelpCircle } from 'lucide-react';
import { useLayoutStore } from '@/stores/layout';

export function ConfirmDialog() {
  const modal = useLayoutStore((s) => s.confirmModal);
  const resolveConfirm = useLayoutStore((s) => s.resolveConfirm);

  useEffect(() => {
    if (!modal) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        resolveConfirm(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [modal, resolveConfirm]);

  if (!modal) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-[2px] p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-dialog-title"
      onClick={() => resolveConfirm(false)}
    >
      <div
        className="w-full max-w-md rounded-xl bg-[var(--surface-1)] border border-[var(--border-strong)] p-5 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start gap-3">
          <div
            className={`w-9 h-9 rounded-lg flex items-center justify-center shrink-0 ${
              modal.danger
                ? 'bg-[var(--danger-soft)] text-[var(--danger)]'
                : 'bg-[var(--accent-soft)] text-[var(--accent)]'
            }`}
          >
            {modal.danger ? <AlertTriangle className="w-5 h-5" /> : <HelpCircle className="w-5 h-5" />}
          </div>
          <div className="min-w-0 flex-1">
            <h2 id="confirm-dialog-title" className="text-sm font-semibold text-[var(--ink)]">
              {modal.title}
            </h2>
            <p className="mt-1.5 text-xs text-[var(--ink-soft)] leading-relaxed whitespace-pre-line">
              {modal.message}
            </p>
          </div>
        </div>

        <div className="mt-5 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={() => resolveConfirm(false)}
            className="studio-btn min-w-[76px]"
            autoFocus
          >
            {modal.cancelLabel ?? '取消'}
          </button>
          <button
            type="button"
            onClick={() => resolveConfirm(true)}
            className={`studio-btn min-w-[84px] ${modal.danger ? 'studio-btn-danger' : 'studio-btn-primary'}`}
          >
            {modal.confirmLabel ?? '确认'}
          </button>
        </div>
      </div>
    </div>
  );
}
