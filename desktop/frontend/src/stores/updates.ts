import { create } from 'zustand';
import {
  desktopCommands, isTauriRuntime, normalizeError, type UpdateOffer, type UpdateProgress,
} from '@/api/tauri';
import { version } from '../../package.json';

export const RELEASES_URL = 'https://github.com/luoyuxuang-SilverWolf/FableSpool/releases';

interface UpdateState {
  current: string;
  available: UpdateOffer | null;
  enabled: boolean;
  checking: boolean;
  checked: boolean;
  installing: boolean;
  progress: UpdateProgress | null;
  message: string;
  check: (manual?: boolean) => Promise<void>;
  install: () => Promise<void>;
}

export const useUpdateStore = create<UpdateState>((set, get) => ({
  current: version,
  available: null,
  enabled: true,
  checking: false,
  checked: false,
  installing: false,
  progress: null,
  message: '',
  async check(manual = false) {
    if (!isTauriRuntime() || get().checking || get().installing) return;
    set({ checking: true, ...(manual ? { message: '' } : {}) });
    try {
      const result = await desktopCommands.checkUpdate();
      set({ ...result, checked: true, message: '' });
    } catch (error) {
      const message = normalizeError(error).message;
      if (manual) set({ message, checked: false });
    } finally {
      set({ checking: false });
    }
  },
  async install() {
    const { available, checking, installing } = get();
    if (!available || checking || installing) return;
    set({ installing: true, progress: null, message: '' });
    const timer = window.setInterval(() => {
      void desktopCommands.updateProgress().then((progress) => {
        if (get().installing) set({ progress });
      }).catch(() => {});
    }, 350);
    try {
      await desktopCommands.installUpdate(available.version);
    } catch (error) {
      set({ message: normalizeError(error).message });
    } finally {
      window.clearInterval(timer);
      set({ installing: false, progress: null });
    }
  },
}));
