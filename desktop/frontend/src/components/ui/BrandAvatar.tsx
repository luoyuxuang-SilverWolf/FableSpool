import { Box, Cloud, Cpu, Flame, Layers, Sparkles, Zap } from 'lucide-react';

interface BrandStyle {
  bg: string;
  fg: string;
  text?: string;
  kind?: 'cloud' | 'spark' | 'cube' | 'layers' | 'zap' | 'cpu' | 'flame';
}

const BRAND_STYLES: Record<string, BrandStyle> = {
  tokenhub: { bg: '#22a6f2', fg: '#ffffff', kind: 'cloud' },
  dashscope: { bg: '#4f46e5', fg: '#ffffff', kind: 'spark' },
  tripo: { bg: '#00b96b', fg: '#ffffff', kind: 'cube' },
  meshy: { bg: '#f43f5e', fg: '#ffffff', kind: 'layers' },
  fal: { bg: '#7c3aed', fg: '#ffffff', kind: 'zap' },
  tencent: { bg: '#0284c7', fg: '#ffffff', text: 'HY' },
  hunyuan: { bg: '#0ea5e9', fg: '#ffffff', text: '混' },
  rodin: { bg: '#f59e0b', fg: '#ffffff', text: 'R' },
  ollama: { bg: '#262626', fg: '#ffffff', text: 'OL' },
  comfy: { bg: '#eab308', fg: '#111111', text: 'C' },
  blender: { bg: '#ea580c', fg: '#ffffff', kind: 'flame' },
  freecad: { bg: '#dc2626', fg: '#ffffff', text: 'FC' },
  local: { bg: '#10b981', fg: '#ffffff', kind: 'cpu' },
};

export function BrandAvatar({
  brand,
  size = 'md',
}: {
  brand: string;
  size?: 'sm' | 'md' | 'lg';
}) {
  const key = brand.toLowerCase();
  const meta =
    BRAND_STYLES[key] ??
    (key.startsWith('hy') || key.includes('hunyuan')
      ? BRAND_STYLES.hunyuan
      : key.startsWith('rodin') || key.startsWith('hi3d')
      ? BRAND_STYLES.rodin
      : key.startsWith('meshy')
      ? BRAND_STYLES.meshy
      : key.startsWith('tripo')
      ? BRAND_STYLES.tripo
      : key.startsWith('trellis')
      ? BRAND_STYLES.fal
      : { bg: '#3b82f6', fg: '#ffffff', text: brand.slice(0, 2).toUpperCase() });

  const dim =
    size === 'sm'
      ? 'w-5 h-5 rounded-full text-[9.5px]'
      : size === 'lg'
      ? 'w-8 h-8 rounded-[9px] text-xs'
      : 'w-6 h-6 rounded-[7px] text-[10.5px]';

  const iconClass = size === 'sm' ? 'w-3 h-3' : size === 'lg' ? 'w-4 h-4' : 'w-3.5 h-3.5';

  return (
    <span
      style={{ backgroundColor: meta.bg, color: meta.fg }}
      className={`${dim} inline-flex items-center justify-center font-bold shrink-0 shadow-xs select-none`}
    >
      {meta.text ? (
        meta.text
      ) : meta.kind === 'cloud' ? (
        <Cloud className={iconClass} />
      ) : meta.kind === 'spark' ? (
        <Sparkles className={iconClass} />
      ) : meta.kind === 'cube' ? (
        <Box className={iconClass} />
      ) : meta.kind === 'layers' ? (
        <Layers className={iconClass} />
      ) : meta.kind === 'zap' ? (
        <Zap className={iconClass} />
      ) : meta.kind === 'flame' ? (
        <Flame className={iconClass} />
      ) : (
        <Cpu className={iconClass} />
      )}
    </span>
  );
}
