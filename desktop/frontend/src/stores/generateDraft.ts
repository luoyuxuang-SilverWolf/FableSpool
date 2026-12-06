import { create } from 'zustand';
import { usePreferencesStore } from '@/stores/preferences';
import type { DeliveryMode, ExecutionMode, MaterialMode, TaskKind } from '@/types/api';

export type ReferenceSlot = 'front' | 'left' | 'back' | 'right';
export type CloudUrlSlot = 'front' | 'left' | 'back' | 'right' | 'left_front';

export interface ReferenceImageFile {
  file: File;
  previewUrl: string;
  name: string;
  size: number;
}

export interface GenerateDraftState {
  mode: ExecutionMode;
  kind: TaskKind;
  title: string;
  description: string;
  localModel: string;
  cloudModel: string;
  delivery: DeliveryMode;
  materialMode: MaterialMode;
  bindRig: boolean;
  heightMm: string;
  lengthMm: string;
  widthMm: string;
  holeMm: string;
  toleranceMm: string;
  images: Partial<Record<ReferenceSlot, ReferenceImageFile>>;
  cloudUrls: Record<CloudUrlSlot, string>;
  cloudConfirmation: string | null;

  setField: <K extends keyof Omit<
    GenerateDraftState,
    'setField' | 'setImage' | 'removeImage' | 'setCloudUrl' | 'resetDraft'
  >>(
    key: K,
    value: GenerateDraftState[K],
  ) => void;
  setImage: (slot: ReferenceSlot, file: File) => void;
  removeImage: (slot: ReferenceSlot) => void;
  setCloudUrl: (slot: CloudUrlSlot, url: string) => void;
  resetDraft: () => void;
}

const EMPTY_URLS: Record<CloudUrlSlot, string> = {
  front: '',
  left: '',
  back: '',
  right: '',
  left_front: '',
};

function defaults() {
  const { defaultMode, defaultKind } = usePreferencesStore.getState();
  return {
    mode: defaultMode,
    kind: defaultKind,
    title: '',
    description: '',
    localModel: '',
    cloudModel: '',
    delivery: 'print' as const,
    materialMode: 'geometry' as const,
    bindRig: false,
    heightMm: '120',
    lengthMm: '',
    widthMm: '',
    holeMm: '',
    toleranceMm: '0.15',
    images: {},
    cloudUrls: { ...EMPTY_URLS },
    cloudConfirmation: null,
  };
}

export const useGenerateDraftStore = create<GenerateDraftState>((set, get) => ({
  ...defaults(),

  setField: (key, value) => {
    set((state) => ({
      ...state,
      [key]: value,
      ...(key === 'cloudConfirmation' ? {} : { cloudConfirmation: null }),
    }));
  },

  setImage: (slot, file) => {
    const prev = get().images[slot];
    if (prev?.previewUrl) URL.revokeObjectURL(prev.previewUrl);
    const previewUrl = URL.createObjectURL(file);
    set((state) => ({
      images: {
        ...state.images,
        [slot]: { file, previewUrl, name: file.name, size: file.size },
      },
      cloudConfirmation: null,
    }));
  },

  removeImage: (slot) => {
    const prev = get().images[slot];
    if (prev?.previewUrl) URL.revokeObjectURL(prev.previewUrl);
    set((state) => {
      const next = { ...state.images };
      delete next[slot];
      return { images: next, cloudConfirmation: null };
    });
  },

  setCloudUrl: (slot, url) => {
    set((state) => ({
      cloudUrls: { ...state.cloudUrls, [slot]: url },
      cloudConfirmation: null,
    }));
  },

  resetDraft: () => {
    const current = get().images;
    Object.values(current).forEach((item) => {
      if (item?.previewUrl) URL.revokeObjectURL(item.previewUrl);
    });
    set(defaults());
  },
}));

export async function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = typeof reader.result === 'string' ? reader.result : '';
      const comma = result.indexOf(',');
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.onerror = () => reject(new Error(`无法读取参考图：${file.name}`));
    reader.readAsDataURL(file);
  });
}

export function validateReferenceImage(file: File): string | null {
  if (!file || file.size === 0) return '图片文件为空。';
  if (file.size > 5 * 1024 * 1024) return '单张参考图不能超过 5 MiB。';
  const validMime = file.type === 'image/png' || file.type === 'image/jpeg';
  const validExt = /\.(png|jpe?g)$/i.test(file.name);
  if (!validMime && !validExt) return '仅支持 PNG 或 JPEG 格式参考图。';
  return null;
}
