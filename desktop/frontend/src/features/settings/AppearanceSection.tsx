import { useEffect, useState } from 'react';
import { Minus, Monitor, Moon, Plus, Sun } from 'lucide-react';
import {
  ACCENT_PRESETS,
  usePreferencesStore,
  type ShadingMode,
  type ThemeMode,
} from '@/stores/preferences';
import { SegmentedControl } from '@/components/ui/SegmentedControl';

function ThemePreviewCard({
  mode,
  active,
  onClick,
}: {
  mode: ThemeMode;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="group flex flex-col items-center gap-2.5 text-left cursor-pointer focus:outline-none"
    >
      <div
        style={{
          borderColor: active ? 'var(--accent)' : 'var(--border-strong)',
          boxShadow: active ? '0 0 0 1px var(--accent)' : 'none',
        }}
        className="w-full aspect-[16/10] rounded-[14px] border p-1.5 bg-[var(--surface-2)]/50 transition-all overflow-hidden"
      >
        {mode === 'light' && (
          <div className="w-full h-full rounded-[9px] bg-[#ffffff] border border-black/8 flex overflow-hidden">
            <div className="w-[28%] bg-[#f2f3f5] border-r border-black/6 p-2 space-y-1.5">
              <div className="w-2 h-2 rounded-full bg-black/25" />
              <div className="h-1.5 w-4/5 rounded-full bg-black/15" />
              <div className="h-1.5 w-3/5 rounded-full bg-black/12" />
            </div>
            <div className="flex-1 p-2.5 space-y-2">
              <div className="h-2 w-2/5 rounded-full bg-black/18" />
              <div className="h-1.5 w-4/5 rounded-full bg-black/10" />
              <div className="h-1.5 w-3/4 rounded-full bg-black/10" />
            </div>
          </div>
        )}

        {mode === 'dark' && (
          <div className="w-full h-full rounded-[9px] bg-[#0a0a0a] border border-white/10 flex overflow-hidden">
            <div className="w-[28%] bg-[#181818] border-r border-white/8 p-2 space-y-1.5">
              <div className="w-2 h-2 rounded-full bg-white/30" />
              <div className="h-1.5 w-4/5 rounded-full bg-white/18" />
              <div className="h-1.5 w-3/5 rounded-full bg-white/12" />
            </div>
            <div className="flex-1 p-2.5 space-y-2">
              <div className="h-2 w-2/5 rounded-full bg-slate-500/45" />
              <div className="h-1.5 w-4/5 rounded-full bg-white/12" />
              <div className="h-1.5 w-3/4 rounded-full bg-white/10" />
            </div>
          </div>
        )}

        {mode === 'system' && (
          <div className="w-full h-full rounded-[9px] border border-[var(--border-strong)] flex overflow-hidden">
            {/* Left Half Light */}
            <div className="w-1/2 bg-[#ffffff] flex overflow-hidden border-r border-black/10">
              <div className="w-[34%] bg-[#f2f3f5] p-1.5 space-y-1.5">
                <div className="w-1.5 h-1.5 rounded-full bg-black/25" />
              </div>
              <div className="flex-1 p-2 space-y-1.5">
                <div className="h-1.5 w-4/5 rounded-full bg-black/18" />
                <div className="h-1.5 w-3/5 rounded-full bg-black/12" />
                <div className="h-1.5 w-4/5 rounded-full bg-black/10" />
              </div>
            </div>
            {/* Right Half Dark */}
            <div className="w-1/2 bg-[#0a0a0a] flex overflow-hidden">
              <div className="w-[34%] bg-[#181818] p-1.5 space-y-1.5">
                <div className="w-1.5 h-1.5 rounded-full bg-white/30" />
              </div>
              <div className="flex-1 p-2 space-y-1.5">
                <div className="h-1.5 w-4/5 rounded-full bg-slate-500/50" />
                <div className="h-1.5 w-3/5 rounded-full bg-white/15" />
                <div className="h-1.5 w-4/5 rounded-full bg-white/12" />
              </div>
            </div>
          </div>
        )}
      </div>

      <div
        className={`inline-flex items-center gap-1.5 text-[13px] ${
          active ? 'text-[var(--ink)] font-medium' : 'text-[var(--ink-soft)] group-hover:text-[var(--ink)]'
        }`}
      >
        {mode === 'light' ? (
          <>
            <Sun className="w-3.5 h-3.5" />
            <span>浅色</span>
          </>
        ) : mode === 'dark' ? (
          <>
            <Moon className="w-3.5 h-3.5" />
            <span>深色</span>
          </>
        ) : (
          <>
            <Monitor className="w-3.5 h-3.5" />
            <span>系统</span>
          </>
        )}
      </div>
    </button>
  );
}

export function AppearanceSection() {
  const prefs = usePreferencesStore();
  const [hexDraft, setHexDraft] = useState(prefs.accentColor);

  useEffect(() => {
    setHexDraft(prefs.accentColor);
  }, [prefs.accentColor]);

  const commitHex = (raw: string) => {
    const trimmed = raw.trim();
    if (/^#?[0-9a-fA-F]{6}$/.test(trimmed)) {
      const normalized = trimmed.startsWith('#') ? trimmed.toUpperCase() : `#${trimmed.toUpperCase()}`;
      prefs.setPreference('accentColor', normalized);
    } else {
      setHexDraft(prefs.accentColor);
    }
  };

  const stepZoom = (delta: number) => {
    const next = Math.round(Math.min(1.3, Math.max(0.8, prefs.zoom + delta)) * 100) / 100;
    prefs.setPreference('zoom', next);
  };

  return (
    <div className="space-y-5">
      {/* Card 1: Theme & Accent Color — Exact 1:1 match to Reference Images #2 & #5 */}
      <section className="settings-group-card">
        <div className="settings-group-title">主题</div>

        <div className="py-5 border-b border-[var(--border)]">
          <div className="grid grid-cols-3 gap-4">
            <ThemePreviewCard
              mode="light"
              active={prefs.theme === 'light'}
              onClick={() => prefs.setPreference('theme', 'light')}
            />
            <ThemePreviewCard
              mode="dark"
              active={prefs.theme === 'dark'}
              onClick={() => prefs.setPreference('theme', 'dark')}
            />
            <ThemePreviewCard
              mode="system"
              active={prefs.theme === 'system'}
              onClick={() => prefs.setPreference('theme', 'system')}
            />
          </div>
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">主题颜色</span>
          <div className="flex items-center gap-2.5">
            {ACCENT_PRESETS.map((preset) => {
              const selected = prefs.accentColor.toUpperCase() === preset.color.toUpperCase();
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => prefs.setPreference('accentColor', preset.color)}
                  title={preset.label}
                  style={{ backgroundColor: preset.color }}
                  className={`w-5 h-5 shrink-0 rounded-full transition-transform cursor-pointer ${
                    selected ? 'ring-2 ring-offset-2 ring-[var(--ink)] ring-offset-[var(--surface-1)] scale-110' : 'hover:scale-110'
                  }`}
                />
              );
            })}

            {/* Custom Color Swatch Picker */}
            <label
              className="relative w-7 h-7 shrink-0 rounded-[8px] border border-[var(--border-strong)] bg-[var(--surface-2)] p-1 flex items-center justify-center cursor-pointer overflow-hidden"
              title="自定义取色"
            >
              <span
                style={{ backgroundColor: prefs.accentColor }}
                className="w-full h-full rounded-[4px]"
              />
              <input
                type="color"
                value={prefs.accentColor}
                onChange={(e) => prefs.setPreference('accentColor', e.target.value)}
                className="absolute inset-0 opacity-0 cursor-pointer"
              />
            </label>

            {/* Hex Code Input */}
            <input
              type="text"
              value={hexDraft}
              onChange={(e) => setHexDraft(e.target.value)}
              onBlur={(e) => commitHex(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') commitHex(hexDraft);
              }}
              maxLength={7}
              className="studio-input w-[96px] py-1.5 px-2.5 text-xs font-mono-num text-center"
            />
          </div>
        </div>
      </section>

      {/* Card 2: Display — Exact 1:1 match to Reference Images #2 & #5 */}
      <section className="settings-group-card">
        <div className="settings-group-title">显示</div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">缩放</span>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => stepZoom(-0.05)}
              disabled={prefs.zoom <= 0.8}
              className="w-7 h-7 rounded-md flex items-center justify-center text-[var(--ink-soft)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] disabled:opacity-35 cursor-pointer"
              title="缩小"
            >
              <Minus className="w-3.5 h-3.5" />
            </button>
            <span className="w-12 text-center text-[13px] font-mono-num text-[var(--ink)]">
              {Math.round(prefs.zoom * 100)}%
            </span>
            <button
              type="button"
              onClick={() => stepZoom(0.05)}
              disabled={prefs.zoom >= 1.3}
              className="w-7 h-7 rounded-md flex items-center justify-center text-[var(--ink-soft)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] disabled:opacity-35 cursor-pointer"
              title="放大"
            >
              <Plus className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">右键菜单样式</span>
          <SegmentedControl
            value={prefs.contextMenuStyle}
            onChange={(val) => prefs.setPreference('contextMenuStyle', val)}
            options={[
              { value: 'studio', label: 'Studio' },
              { value: 'native', label: '原生' },
            ]}
          />
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">任务与项目列表位置</span>
          <SegmentedControl
            value={prefs.taskSide}
            onChange={(val) => prefs.setPreference('taskSide', val)}
            options={[
              { value: 'left', label: '左侧' },
              { value: 'right', label: '右侧' },
            ]}
          />
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">参数与详情栏位置</span>
          <SegmentedControl
            value={prefs.inspectorSide}
            onChange={(val) => prefs.setPreference('inspectorSide', val)}
            options={[
              { value: 'left', label: '左侧' },
              { value: 'right', label: '右侧' },
            ]}
          />
        </div>
      </section>

      {/* Card 3: Font & 3D Viewport Shading */}
      <section className="settings-group-card">
        <div className="settings-group-title">字体与 3D 视窗</div>

        <div className="settings-row">
          <div>
            <div className="text-[13.5px] text-[var(--ink)]">界面与数据字体</div>
            <div className="text-xs text-[var(--muted)] mt-0.5">本地离线打包 IBM Plex Sans & IBM Plex Mono</div>
          </div>
          <span className="text-xs font-mono-num text-[var(--muted)] px-2.5 py-1 rounded-lg bg-[var(--surface-2)]">
            IBM Plex (Built-in)
          </span>
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">默认 3D 模型着色模式</span>
          <SegmentedControl<ShadingMode>
            value={prefs.defaultShading}
            onChange={(val) => prefs.setPreference('defaultShading', val)}
            options={[
              { value: 'clay', label: '灰模' },
              { value: 'original', label: '原材质' },
              { value: 'wireframe', label: '线框' },
            ]}
          />
        </div>
      </section>
    </div>
  );
}
