import { create } from 'zustand';
import type { JobFilter } from '@/types/api';

export type WorkspaceArea = 'generate' | 'repair' | 'settings';
export type GenerateInspectorTab = 'compose' | 'live' | 'assets';
export type RepairInspectorTab = 'params' | 'live' | 'report';
export type SettingsSection =
  | 'providers'
  | 'defaults'
  | 'local'
  | 'tools'
  | 'general'
  | 'updates'
  | 'appearance'
  | 'data'
  | 'archive'
  | 'logs';

export interface ConfirmOptions {
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
}

interface ActiveConfirm extends ConfirmOptions {
  resolve: (confirmed: boolean) => void;
}

export interface ToastItem {
  id: string;
  kind: 'info' | 'success' | 'warning' | 'error';
  title: string;
  detail?: string;
}

interface LayoutState {
  area: WorkspaceArea;
  previousWorkbench: 'generate' | 'repair';
  settingsSection: SettingsSection;
  diagnosticFocus: string | null;

  // Generation workbench state
  selectedJobId: string | null;
  generateTab: GenerateInspectorTab;
  jobSearch: string;
  jobFilter: JobFilter;

  // Repair workbench state
  selectedRepairId: string | null;
  repairTab: RepairInspectorTab;
  repairSearch: string;
  repairFilter: 'all' | 'active' | 'attention' | 'done';

  // Panel widths
  sidebarWidth: number;
  inspectorWidth: number;
  sidebarCollapsed: boolean;
  inspectorCollapsed: boolean;

  // Global confirm dialog & toasts
  confirmModal: ActiveConfirm | null;
  toasts: ToastItem[];

  setArea: (area: WorkspaceArea) => void;
  openSettings: (section?: SettingsSection) => void;
  closeSettings: () => void;
  setSettingsSection: (section: SettingsSection) => void;
  setDiagnosticFocus: (id: string | null) => void;

  setSelectedJobId: (id: string | null) => void;
  setGenerateTab: (tab: GenerateInspectorTab) => void;
  setJobSearch: (q: string) => void;
  setJobFilter: (filter: JobFilter) => void;

  setSelectedRepairId: (id: string | null) => void;
  setRepairTab: (tab: RepairInspectorTab) => void;
  setRepairSearch: (q: string) => void;
  setRepairFilter: (filter: 'all' | 'active' | 'attention' | 'done') => void;

  setSidebarWidth: (w: number) => void;
  setInspectorWidth: (w: number) => void;
  toggleSidebar: () => void;
  toggleInspector: () => void;

  confirm: (options: ConfirmOptions) => Promise<boolean>;
  resolveConfirm: (accepted: boolean) => void;
  pushToast: (toast: Omit<ToastItem, 'id'>) => void;
  dismissToast: (id: string) => void;
}

export const useLayoutStore = create<LayoutState>((set, get) => ({
  area: 'generate',
  previousWorkbench: 'generate',
  settingsSection: 'providers',
  diagnosticFocus: null,

  selectedJobId: null,
  generateTab: 'compose',
  jobSearch: '',
  jobFilter: 'all',

  selectedRepairId: null,
  repairTab: 'params',
  repairSearch: '',
  repairFilter: 'all',

  sidebarWidth: 256,
  inspectorWidth: 392,
  sidebarCollapsed: false,
  inspectorCollapsed: false,

  confirmModal: null,
  toasts: [],

  setArea: (area) =>
    set((s) => ({
      area,
      previousWorkbench: area === 'generate' || area === 'repair' ? area : s.previousWorkbench,
    })),

  openSettings: (section) =>
    set((s) => ({
      area: 'settings',
      settingsSection: section ?? s.settingsSection,
    })),

  closeSettings: () =>
    set((s) => ({
      area: s.previousWorkbench,
    })),

  setSettingsSection: (settingsSection) => set({ settingsSection }),
  setDiagnosticFocus: (diagnosticFocus) => set({ diagnosticFocus }),

  setSelectedJobId: (selectedJobId) => set({ selectedJobId }),
  setGenerateTab: (generateTab) => set({ generateTab }),
  setJobSearch: (jobSearch) => set({ jobSearch }),
  setJobFilter: (jobFilter) => set({ jobFilter }),

  setSelectedRepairId: (selectedRepairId) => set({ selectedRepairId }),
  setRepairTab: (repairTab) => set({ repairTab }),
  setRepairSearch: (repairSearch) => set({ repairSearch }),
  setRepairFilter: (repairFilter) => set({ repairFilter }),

  setSidebarWidth: (w) => set({ sidebarWidth: Math.max(220, Math.min(380, w)) }),
  setInspectorWidth: (w) => set({ inspectorWidth: Math.max(320, Math.min(560, w)) }),
  toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
  toggleInspector: () => set((s) => ({ inspectorCollapsed: !s.inspectorCollapsed })),

  confirm: (options) =>
    new Promise<boolean>((resolve) => {
      const current = get().confirmModal;
      if (current) current.resolve(false);
      set({ confirmModal: { ...options, resolve } });
    }),

  resolveConfirm: (accepted) => {
    const current = get().confirmModal;
    set({ confirmModal: null });
    current?.resolve(accepted);
  },

  pushToast: (toast) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    set((s) => ({ toasts: [...s.toasts.slice(-4), { ...toast, id }] }));
    window.setTimeout(() => {
      get().dismissToast(id);
    }, toast.kind === 'error' ? 6500 : 4000);
  },

  dismissToast: (id) =>
    set((s) => ({ toasts: s.toasts.filter((item) => item.id !== id) })),
}));
