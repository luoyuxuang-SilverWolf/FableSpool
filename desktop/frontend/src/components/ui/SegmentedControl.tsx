import type { ReactNode } from 'react';

export interface SegmentedOption<T extends string> {
  value: T;
  label: ReactNode;
  badge?: number | string;
}

interface SegmentedControlProps<T extends string> {
  value: T;
  onChange: (value: T) => void;
  options: Array<SegmentedOption<T>>;
  size?: 'sm' | 'md';
  fullWidth?: boolean;
  className?: string;
}

// Pill segmented control matching Images #1, #2, #5 ([左侧 | 右侧], [全部 14 | 单图 | 多视角])
export function SegmentedControl<T extends string>({
  value,
  onChange,
  options,
  size = 'sm',
  fullWidth = false,
  className = '',
}: SegmentedControlProps<T>) {
  return (
    <div
      className={`inline-flex items-center gap-0.5 rounded-[10px] bg-[var(--surface-2)] p-[3px] border border-[var(--border)] ${
        fullWidth ? 'w-full flex' : ''
      } ${className}`}
    >
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            onClick={() => onChange(opt.value)}
            className={`${fullWidth ? 'flex-1' : ''} inline-flex items-center justify-center gap-1.5 rounded-[7px] font-medium transition-all cursor-pointer whitespace-nowrap ${
              size === 'sm' ? 'px-3 py-1 text-xs' : 'px-3.5 py-1.5 text-[13px]'
            } ${
              active
                ? 'bg-[var(--surface-1)] text-[var(--ink)] shadow-xs border border-[var(--border-strong)]'
                : 'text-[var(--muted)] hover:text-[var(--ink-soft)] border border-transparent'
            }`}
          >
            <span>{opt.label}</span>
            {opt.badge !== undefined && (
              <span className="text-[11px] font-mono-num text-[var(--muted)]">{opt.badge}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
