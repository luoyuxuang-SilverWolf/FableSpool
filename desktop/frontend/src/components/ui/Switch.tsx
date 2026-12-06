interface SwitchProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  label?: string;
}

// Exact Cherry-style pill switch matching Reference Images #3, #4, #6, #7
export function Switch({ checked, onChange, disabled = false, label }: SwitchProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => !disabled && onChange(!checked)}
      style={{
        backgroundColor: checked ? 'var(--accent)' : 'var(--switch-off)',
      }}
      className="relative inline-flex h-[22px] w-[42px] shrink-0 items-center rounded-full p-[2px] transition-colors duration-150 cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
    >
      <span
        className={`flex h-[18px] w-[18px] items-center justify-center rounded-full bg-white shadow-sm transition-transform duration-150 ${
          checked ? 'translate-x-[20px]' : 'translate-x-0'
        }`}
      >
        <span
          style={{
            backgroundColor: checked ? 'var(--accent)' : 'rgba(120,120,120,0.45)',
          }}
          className="h-[7px] w-[1.5px] rounded-full"
        />
      </span>
    </button>
  );
}
