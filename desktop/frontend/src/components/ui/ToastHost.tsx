import { AlertCircle, CheckCircle2, Info, TriangleAlert, X } from 'lucide-react';
import { useLayoutStore } from '@/stores/layout';

export function ToastHost() {
  const toasts = useLayoutStore((s) => s.toasts);
  const dismissToast = useLayoutStore((s) => s.dismissToast);

  if (toasts.length === 0) return null;

  return (
    <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-sm pointer-events-none">
      {toasts.map((toast) => {
        const icon =
          toast.kind === 'success' ? (
            <CheckCircle2 className="w-4 h-4 text-[var(--ok)] shrink-0 mt-0.5" />
          ) : toast.kind === 'error' ? (
            <AlertCircle className="w-4 h-4 text-[var(--danger)] shrink-0 mt-0.5" />
          ) : toast.kind === 'warning' ? (
            <TriangleAlert className="w-4 h-4 text-[var(--warn)] shrink-0 mt-0.5" />
          ) : (
            <Info className="w-4 h-4 text-[var(--info)] shrink-0 mt-0.5" />
          );

        return (
          <div
            key={toast.id}
            className="pointer-events-auto flex items-start gap-2.5 rounded-xl bg-[var(--surface-1)] border border-[var(--border-strong)] px-3.5 py-3 shadow-xl"
          >
            {icon}
            <div className="min-w-0 flex-1">
              <div className="text-xs font-semibold text-[var(--ink)]">{toast.title}</div>
              {toast.detail && (
                <div className="mt-0.5 text-[11.5px] text-[var(--ink-soft)] leading-relaxed break-words">
                  {toast.detail}
                </div>
              )}
            </div>
            <button
              type="button"
              onClick={() => dismissToast(toast.id)}
              className="p-0.5 rounded text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
              aria-label="关闭提示"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
