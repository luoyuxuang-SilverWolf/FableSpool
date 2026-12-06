import { create } from 'zustand';
import { desktopCommands, isTauriRuntime } from '@/api/tauri';
import type { ExecutionMode, TaskKind } from '@/types/api';

export type ThemeMode = 'light' | 'dark' | 'system';
export type ShadingMode = 'clay' | 'original' | 'wireframe';

export interface AccentPreset {
  id: string;
  label: string;
  color: string;
}

// Exact 5 circular color dots shown in Reference Images #2 & #5
export const ACCENT_PRESETS: AccentPreset[] = [
  { id: 'green', label: '经典翠绿', color: '#00B96B' },
  { id: 'red', label: '珊瑚红', color: '#EF4444' },
  { id: 'amber', label: '琥珀橙', color: '#F59E0B' },
  { id: 'blue', label: '科技蓝', color: '#3B82F6' },
  { id: 'purple', label: '星云紫', color: '#8B5CF6' },
];

export interface PreferencesState {
  theme: ThemeMode;
  accentColor: string;
  zoom: number;
  taskSide: 'left' | 'right';
  inspectorSide: 'right' | 'left';
  contextMenuStyle: 'studio' | 'native';
  defaultMode: ExecutionMode;
  defaultKind: TaskKind;
  defaultLocalModel: string;
  defaultCloudModel: string;
  downloadSource: string;
  followLog: boolean;
  showA1Plate: boolean;
  defaultShading: ShadingMode;
  hardwareAccelerationHint: boolean;
  keepAwakeDuringJob: boolean;
  autoSwitchLiveTab: boolean;
  enabledProviders: Record<string, boolean>;
  providerPreferenceRevision: number;
  pinnedCloudModels: string[];

  setPreference: <
    K extends keyof Omit<PreferencesState, 'setPreference' | 'toggleProviderEnabled' | 'togglePinnedModel' | 'setPinnedModels' | 'applyToDom' | 'providerPreferenceRevision'>
  >(
    key: K,
    value: PreferencesState[K],
  ) => void;
  toggleProviderEnabled: (providerId: string, force?: boolean) => void;
  togglePinnedModel: (modelId: string) => void;
  setPinnedModels: (modelIds: string[]) => void;
  applyToDom: () => void;
}

const STORAGE_KEY = 'fablespool.studio.preferences.v2';
const PREV_STORAGE_KEY = 'fablespool.studio.preferences.v1';
const LEGACY_STORAGE_KEY = 'fablespool.desktop.preferences';

function normalizeHex(input: string): string {
  const cleaned = input.trim();
  if (/^#[0-9a-fA-F]{6}$/.test(cleaned)) return cleaned.toUpperCase();
  if (/^[0-9a-fA-F]{6}$/.test(cleaned)) return `#${cleaned.toUpperCase()}`;
  return '#00B96B';
}

function computeContrastInk(hex: string): string {
  const clean = normalizeHex(hex).slice(1);
  const r = parseInt(clean.slice(0, 2), 16) / 255;
  const g = parseInt(clean.slice(2, 4), 16) / 255;
  const b = parseInt(clean.slice(4, 6), 16) / 255;
  const toLinear = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  const lum = 0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(b);
  return lum > 0.42 ? '#111111' : '#FFFFFF';
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = normalizeHex(hex).slice(1);
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function loadInitialPreferences(): Partial<PreferencesState> {
  try {
    const raw = localStorage.getItem(STORAGE_KEY) ?? localStorage.getItem(PREV_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<PreferencesState> & { accentId?: string };
      return {
        ...parsed,
        accentColor: parsed.accentColor ? normalizeHex(parsed.accentColor) : '#00B96B',
      };
    }
    const legacy = localStorage.getItem(LEGACY_STORAGE_KEY);
    if (legacy) {
      const parsed = JSON.parse(legacy) as Record<string, unknown>;
      return {
        theme: parsed.theme === 'light' || parsed.theme === 'dark' || parsed.theme === 'system' ? parsed.theme : 'dark',
        accentColor: typeof parsed.accent === 'string' ? normalizeHex(parsed.accent) : '#00B96B',
        zoom: typeof parsed.zoom === 'number' && parsed.zoom >= 0.8 && parsed.zoom <= 1.3 ? parsed.zoom : 1,
        taskSide: parsed.taskSide === 'right' ? 'right' : 'left',
        defaultMode: parsed.mode === 'cloud_api' ? 'cloud_api' : 'local',
        defaultKind: parsed.kind === 'dimension' ? 'dimension' : 'figurine',
        defaultLocalModel: typeof parsed.localModel === 'string' ? parsed.localModel : '',
        defaultCloudModel: typeof parsed.cloudModel === 'string' ? parsed.cloudModel : '',
        downloadSource: typeof parsed.downloadSource === 'string' ? parsed.downloadSource : 'auto',
        followLog: parsed.followLog !== false,
      };
    }
  } catch {
    // Ignore corrupt localStorage
  }
  return {};
}

function persistState(state: PreferencesState): void {
  try {
    const data = {
      theme: state.theme,
      accentColor: state.accentColor,
      zoom: state.zoom,
      taskSide: state.taskSide,
      inspectorSide: state.inspectorSide,
      contextMenuStyle: state.contextMenuStyle,
      defaultMode: state.defaultMode,
      defaultKind: state.defaultKind,
      defaultLocalModel: state.defaultLocalModel,
      defaultCloudModel: state.defaultCloudModel,
      downloadSource: state.downloadSource,
      followLog: state.followLog,
      showA1Plate: state.showA1Plate,
      defaultShading: state.defaultShading,
      hardwareAccelerationHint: state.hardwareAccelerationHint,
      keepAwakeDuringJob: state.keepAwakeDuringJob,
      autoSwitchLiveTab: state.autoSwitchLiveTab,
      enabledProviders: state.enabledProviders,
      pinnedCloudModels: state.pinnedCloudModels,
    };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch {
    // Ignore quota errors
  }
}

function applyPreferencesToDom(state: Pick<PreferencesState, 'theme' | 'accentColor' | 'zoom'>): void {
  if (typeof document === 'undefined') return;
  const resolvedTheme =
    state.theme === 'system'
      ? window.matchMedia('(prefers-color-scheme: light)').matches
        ? 'light'
        : 'dark'
      : state.theme;

  const root = document.documentElement;
  root.dataset.theme = resolvedTheme;

  const color = normalizeHex(state.accentColor);
  const ink = computeContrastInk(color);
  root.style.setProperty('--accent', color);
  root.style.setProperty('--accent-ink', ink);
  root.style.setProperty('--accent-soft', hexToRgba(color, resolvedTheme === 'light' ? 0.11 : 0.15));
  root.style.setProperty('--accent-border', hexToRgba(color, 0.45));

  if (isTauriRuntime()) {
    desktopCommands.setWebviewZoom(state.zoom).catch(() => {});
  }
}

const initial = loadInitialPreferences();

export const usePreferencesStore = create<PreferencesState>((set, get) => ({
  theme: initial.theme ?? 'dark',
  accentColor: initial.accentColor ?? '#00B96B',
  zoom: initial.zoom ?? 1,
  taskSide: initial.taskSide ?? 'left',
  inspectorSide: initial.inspectorSide ?? 'right',
  contextMenuStyle: initial.contextMenuStyle ?? 'studio',
  defaultMode: initial.defaultMode ?? 'local',
  defaultKind: initial.defaultKind ?? 'figurine',
  defaultLocalModel: initial.defaultLocalModel ?? '',
  defaultCloudModel: initial.defaultCloudModel ?? '',
  downloadSource: initial.downloadSource ?? 'auto',
  followLog: initial.followLog ?? true,
  showA1Plate: initial.showA1Plate ?? true,
  defaultShading: initial.defaultShading ?? 'clay',
  hardwareAccelerationHint: initial.hardwareAccelerationHint ?? true,
  keepAwakeDuringJob: initial.keepAwakeDuringJob ?? true,
  autoSwitchLiveTab: initial.autoSwitchLiveTab ?? true,
  enabledProviders: initial.enabledProviders ?? {
    dashscope: true,
    tokenhub: true,
    tripo: true,
    meshy: true,
    fal: true,
    tencent: false,
  },
  providerPreferenceRevision: 0,
  pinnedCloudModels: initial.pinnedCloudModels ?? [
    'hy-3d-3.6',
    'hy-3d-3.1-multiview',
    'tripo-h3.1',
    'meshy-7.1',
    'trellis-2',
  ],

  setPreference: (key, value) => {
    const normalizedVal = key === 'accentColor' ? (normalizeHex(String(value)) as PreferencesState[typeof key]) : value;
    set({ [key]: normalizedVal } as Partial<PreferencesState>);
    const next = get();
    persistState(next);
    if (key === 'theme' || key === 'accentColor' || key === 'zoom') {
      applyPreferencesToDom(next);
    }
  },

  toggleProviderEnabled: (providerId, force) => {
    set((s) => {
      const current = s.enabledProviders[providerId] ?? false;
      return {
        providerPreferenceRevision: s.providerPreferenceRevision + 1,
        enabledProviders: {
          ...s.enabledProviders,
          [providerId]: force !== undefined ? force : !current,
        },
      };
    });
    persistState(get());
  },

  togglePinnedModel: (modelId) => {
    set((s) => {
      const exists = s.pinnedCloudModels.includes(modelId);
      return {
        pinnedCloudModels: exists
          ? s.pinnedCloudModels.filter((m) => m !== modelId)
          : [...s.pinnedCloudModels, modelId],
      };
    });
    persistState(get());
  },

  setPinnedModels: (modelIds) => {
    set({ pinnedCloudModels: Array.from(new Set(modelIds)) });
    persistState(get());
  },

  applyToDom: () => {
    applyPreferencesToDom(get());
  },
}));
