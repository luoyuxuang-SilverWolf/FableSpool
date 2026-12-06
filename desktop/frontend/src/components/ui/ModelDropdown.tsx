import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ChevronDown,
  Eye,
  Globe,
  Image as ImageIcon,
  Layers,
  Lightbulb,
  Palette,
  Search,
  SlidersHorizontal,
  Wrench,
} from 'lucide-react';
import { BrandAvatar } from './BrandAvatar';

export type ModelCapabilityTag = 'multi' | 'single' | 'textured' | 'clay' | 'precision' | 'ready';

export interface ModelDropdownOption {
  id: string;
  label: string;
  providerLabel: string;
  group: string;
  brand: string;
  subtitle?: string;
  tags?: ModelCapabilityTag[];
}

interface ModelDropdownProps {
  value: string;
  onChange: (id: string) => void;
  options: ModelDropdownOption[];
  placeholder?: string;
  allowEmptyLabel?: string;
  footerLabel?: string;
  onFooterAction?: () => void;
  className?: string;
}

const FILTER_CHIPS: Array<{ id: ModelCapabilityTag; label: string; icon: typeof Eye }> = [
  { id: 'multi', label: '多视角', icon: Eye },
  { id: 'single', label: '单图', icon: ImageIcon },
  { id: 'textured', label: '贴图', icon: Palette },
  { id: 'clay', label: '白模', icon: Layers },
  { id: 'precision', label: '高精度', icon: Lightbulb },
  { id: 'ready', label: '已就绪', icon: Globe },
];

// Exact Cherry-style Model Trigger Pill + Floating Popover Card (Reference Images #1 & #2)
export function ModelDropdown({
  value,
  onChange,
  options,
  placeholder = '请选择模型',
  allowEmptyLabel,
  footerLabel = '配置自定义模型与服务',
  onFooterAction,
  className = '',
}: ModelDropdownProps) {
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [activeTag, setActiveTag] = useState<ModelCapabilityTag | null>(null);
  const [coords, setCoords] = useState<{ top: number; left: number; width: number }>({
    top: 0,
    left: 0,
    width: 390,
  });

  const selected = useMemo(() => options.find((o) => o.id === value) ?? null, [options, value]);

  // Available filter chips that actually exist in current options
  const availableChips = useMemo(() => {
    const present = new Set<ModelCapabilityTag>();
    for (const opt of options) {
      for (const t of opt.tags ?? []) present.add(t);
    }
    return FILTER_CHIPS.filter((c) => present.has(c.id));
  }, [options]);

  const filteredGroups = useMemo(() => {
    const q = search.trim().toLowerCase();
    const map = new Map<string, ModelDropdownOption[]>();
    for (const opt of options) {
      if (activeTag && !(opt.tags ?? []).includes(activeTag)) continue;
      if (
        q &&
        !opt.label.toLowerCase().includes(q) &&
        !opt.id.toLowerCase().includes(q) &&
        !opt.group.toLowerCase().includes(q) &&
        !opt.providerLabel.toLowerCase().includes(q)
      ) {
        continue;
      }
      map.set(opt.group, [...(map.get(opt.group) ?? []), opt]);
    }
    return Array.from(map.entries());
  }, [options, search, activeTag]);

  const updatePosition = () => {
    const el = triggerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const popWidth = Math.max(rect.width, 396);
    const popHeight = 410;

    let left = rect.right - popWidth;
    if (left < 12) left = 12;
    if (left + popWidth > window.innerWidth - 12) {
      left = Math.max(12, window.innerWidth - popWidth - 12);
    }

    const spaceBelow = window.innerHeight - rect.bottom;
    const top =
      spaceBelow < popHeight && rect.top > popHeight
        ? Math.max(12, rect.top - popHeight - 6)
        : rect.bottom + 6;

    setCoords({ top, left, width: popWidth });
  };

  useLayoutEffect(() => {
    if (!open) return;
    updatePosition();
    const onResizeOrScroll = () => updatePosition();
    window.addEventListener('resize', onResizeOrScroll);
    window.addEventListener('scroll', onResizeOrScroll, true);
    return () => {
      window.removeEventListener('resize', onResizeOrScroll);
      window.removeEventListener('scroll', onResizeOrScroll, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (triggerRef.current?.contains(target) || popoverRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    window.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const handleToggle = () => {
    if (!open) {
      setSearch('');
      setActiveTag(null);
    }
    setOpen((v) => !v);
  };

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={handleToggle}
        className={`h-[36px] rounded-[10px] bg-[var(--surface-2)]/75 border border-[var(--border-strong)] hover:border-[var(--muted)] px-3 flex items-center justify-between gap-2.5 text-left transition-colors cursor-pointer select-none ${className}`}
      >
        {selected ? (
          <div className="flex items-center gap-2 min-w-0 flex-1">
            <BrandAvatar brand={selected.brand} size="sm" />
            <span className="text-[13px] text-[var(--ink)] truncate">{selected.label}</span>
          </div>
        ) : (
          <span className="text-[13px] text-[var(--ink-soft)] truncate flex-1">
            {allowEmptyLabel && value === '' ? allowEmptyLabel : placeholder}
          </span>
        )}

        <div className="flex items-center gap-1.5 shrink-0">
          {selected?.providerLabel && (
            <span className="text-xs text-[var(--muted)] max-w-[92px] truncate">
              {selected.providerLabel}
            </span>
          )}
          <ChevronDown
            className={`w-3.5 h-3.5 text-[var(--muted)] transition-transform duration-150 ${
              open ? 'rotate-180' : ''
            }`}
          />
        </div>
      </button>

      {open &&
        createPortal(
          <div
            ref={popoverRef}
            style={{
              top: coords.top,
              left: coords.left,
              width: coords.width,
              boxShadow: 'var(--shadow-modal)',
            }}
            className="fixed z-50 rounded-[14px] bg-[var(--surface-1)] border border-[var(--border-strong)] flex flex-col overflow-hidden select-none"
          >
            {/* Top Search Input Row */}
            <div className="px-3.5 py-2.5 border-b border-[var(--border)] flex items-center gap-2">
              <Search className="w-4 h-4 text-[var(--muted)] shrink-0" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="搜索模型..."
                autoFocus
                className="w-full bg-transparent text-[13px] text-[var(--ink)] placeholder:text-[var(--muted)] focus:outline-none"
              />
            </div>

            {/* Capability Filter Chips Bar (Matches Reference Image #2) */}
            {availableChips.length > 0 && (
              <div className="px-3 py-2 border-b border-[var(--border)] flex flex-wrap items-center gap-1.5">
                {availableChips.map((chip) => {
                  const Icon = chip.icon;
                  const isActive = activeTag === chip.id;
                  return (
                    <button
                      key={chip.id}
                      type="button"
                      onClick={() => setActiveTag(isActive ? null : chip.id)}
                      className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11.5px] transition-colors cursor-pointer border ${
                        isActive
                          ? 'bg-[var(--accent-soft)] text-[var(--accent)] border-[var(--accent-border)] font-medium'
                          : 'bg-[var(--surface-2)] text-[var(--ink-soft)] border-transparent hover:text-[var(--ink)]'
                      }`}
                    >
                      <Icon className="w-3 h-3" />
                      <span>{chip.label}</span>
                    </button>
                  );
                })}
              </div>
            )}

            {/* Grouped Scrollable Model List */}
            <div className="max-h-[280px] overflow-y-auto p-2 space-y-2">
              {allowEmptyLabel && !search.trim() && !activeTag && (
                <button
                  type="button"
                  onClick={() => {
                    onChange('');
                    setOpen(false);
                  }}
                  className={`w-full flex items-center justify-between px-3 py-2 rounded-[9px] text-left text-[13px] transition-colors cursor-pointer ${
                    value === ''
                      ? 'bg-[var(--surface-2)] text-[var(--ink)] font-medium'
                      : 'text-[var(--ink-soft)] hover:bg-[var(--surface-2)]/60 hover:text-[var(--ink)]'
                  }`}
                >
                  <span>{allowEmptyLabel}</span>
                  <span className="text-[11px] text-[var(--muted)]">默认</span>
                </button>
              )}

              {filteredGroups.length === 0 && (
                <div className="py-8 text-center text-xs text-[var(--muted)]">未找到匹配的模型</div>
              )}

              {filteredGroups.map(([groupName, items]) => (
                <div key={groupName} className="space-y-0.5">
                  <div className="px-2.5 py-1 text-[11.5px] font-medium text-[var(--muted)]">
                    {groupName}
                  </div>
                  {items.map((opt) => {
                    const isSelected = opt.id === value;
                    const tags = opt.tags ?? [];
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => {
                          onChange(opt.id);
                          setOpen(false);
                        }}
                        className={`w-full flex items-center justify-between gap-2.5 px-2.5 py-2 rounded-[9px] text-left transition-colors cursor-pointer ${
                          isSelected
                            ? 'bg-[var(--surface-2)] text-[var(--ink)] font-medium'
                            : 'text-[var(--ink)] hover:bg-[var(--surface-2)]/60'
                        }`}
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          <BrandAvatar brand={opt.brand} size="sm" />
                          <div className="min-w-0">
                            <div className="text-[13px] truncate">{opt.label}</div>
                            {opt.subtitle && (
                              <div className="text-[10.5px] text-[var(--muted)] truncate">{opt.subtitle}</div>
                            )}
                          </div>
                        </div>

                        {/* Compact Capability Micro-Pills (Exact match to Image #2) */}
                        <div className="flex items-center gap-1 shrink-0">
                          {tags.includes('multi') && (
                            <span
                              className="w-6 h-[18px] rounded-full bg-[var(--ok-soft)] text-[var(--ok)] inline-flex items-center justify-center"
                              title="支持多视角参考图"
                            >
                              <Eye className="w-3 h-3" />
                            </span>
                          )}
                          {tags.includes('textured') && (
                            <span
                              className="w-6 h-[18px] rounded-full bg-purple-500/18 text-purple-400 inline-flex items-center justify-center"
                              title="支持原生 PBR 贴图"
                            >
                              <Palette className="w-3 h-3" />
                            </span>
                          )}
                          {(tags.includes('precision') || tags.includes('clay')) && (
                            <span
                              className="w-6 h-[18px] rounded-full bg-[var(--info-soft)] text-[var(--info)] inline-flex items-center justify-center"
                              title={tags.includes('precision') ? '支持高精度细化' : '几何白模'}
                            >
                              <Lightbulb className="w-3 h-3" />
                            </span>
                          )}
                          {tags.includes('ready') && (
                            <span
                              className="w-6 h-[18px] rounded-full bg-[var(--warn-soft)] text-[var(--warn)] inline-flex items-center justify-center"
                              title="服务/权重已就绪"
                            >
                              <Wrench className="w-3 h-3" />
                            </span>
                          )}
                        </div>
                      </button>
                    );
                  })}
                </div>
              ))}
            </div>

            {/* Bottom Sticky Footer Link (Matches "配置自定义模型" in Image #2) */}
            {onFooterAction && (
              <div className="border-t border-[var(--border)] p-1.5">
                <button
                  type="button"
                  onClick={() => {
                    setOpen(false);
                    onFooterAction();
                  }}
                  className="w-full flex items-center gap-2 px-3 py-2 rounded-[8px] text-xs text-[var(--ink-soft)] hover:text-[var(--ink)] hover:bg-[var(--surface-2)] transition-colors cursor-pointer"
                >
                  <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--muted)]" />
                  <span>{footerLabel}</span>
                </button>
              </div>
            )}
          </div>,
          document.body,
        )}
    </>
  );
}
