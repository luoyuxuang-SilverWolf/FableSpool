import { useEffect, useRef, useState } from 'react';
import {
  Box,
  Compass,
  Grid3x3,
  Layers,
  Loader2,
  Palette,
  RotateCcw,
  TriangleAlert,
} from 'lucide-react';
import {
  ThreeViewportEngine,
  type CameraPreset,
  type ModelMetrics,
  type OrbitSnapshot,
  type ProjectedPin,
} from '@/viewer/ThreeViewportEngine';
import { usePreferencesStore, type ShadingMode } from '@/stores/preferences';
import type { DefectPoint, RepairUnit } from '@/types/api';

interface ModelViewportProps {
  modelUrl: string | null;
  formatHint?: string;
  inputUnit?: RepairUnit;
  fallbackImageUrl?: string | null;
  label?: string;
  emptyTitle?: string;
  emptySubtitle?: string;
  defects?: DefectPoint[];
  externalOrbit?: OrbitSnapshot | null;
  onOrbitChange?: (snapshot: OrbitSnapshot) => void;
  compact?: boolean;
  className?: string;
}

const PRESETS: Array<{ id: CameraPreset; label: string }> = [
  { id: 'iso', label: '等轴' },
  { id: 'front', label: '正' },
  { id: 'back', label: '背' },
  { id: 'left', label: '左' },
  { id: 'right', label: '右' },
  { id: 'top', label: '顶' },
];

const NO_DEFECTS: DefectPoint[] = [];
const DEFECT_NAMES: Record<string, string> = {
  boundary: '开放边界', wall: '薄壁', overhang: '悬垂', intersection: '自相交',
  nonmanifold_edge: '非流形边', nonmanifold_vertex: '非流形顶点',
};

export function ModelViewport({
  modelUrl,
  formatHint = 'glb',
  inputUnit = 'mm',
  fallbackImageUrl,
  label,
  emptyTitle = '暂无 3D 模型',
  emptySubtitle = '提交生成任务或导入本机 STL / OBJ / GLB / 3MF 文件后在此交互预览',
  defects = NO_DEFECTS,
  externalOrbit,
  onOrbitChange,
  compact = false,
  className = '',
}: ModelViewportProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const engineRef = useRef<ThreeViewportEngine | null>(null);
  const lastOrbitRef = useRef<OrbitSnapshot | null>(null);
  const onOrbitChangeRef = useRef(onOrbitChange);
  onOrbitChangeRef.current = onOrbitChange;

  const theme = usePreferencesStore((s) => s.theme);
  const accentColor = usePreferencesStore((s) => s.accentColor);
  const showA1Plate = usePreferencesStore((s) => s.showA1Plate);
  const defaultShading = usePreferencesStore((s) => s.defaultShading);
  const highPerformance = usePreferencesStore((s) => s.hardwareAccelerationHint);
  const contextMenuStyle = usePreferencesStore((s) => s.contextMenuStyle);
  const setPreference = usePreferencesStore((s) => s.setPreference);

  const [shading, setShading] = useState<ShadingMode>(defaultShading);
  const [loading, setLoading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [rendererError, setRendererError] = useState<string | null>(null);
  const [metrics, setMetrics] = useState<ModelMetrics | null>(null);
  const [pins, setPins] = useState<ProjectedPin[]>([]);
  const [activePin, setActivePin] = useState<number | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);

  // Initialize Three.js engine once
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    let engine: ThreeViewportEngine;
    try {
      engine = new ThreeViewportEngine(el, {
        highPerformance,
        onOrbitChange: (snap) => {
          lastOrbitRef.current = snap;
          onOrbitChangeRef.current?.(snap);
        },
        onPinsUpdate: setPins,
      });
      setRendererError(null);
    } catch {
      setRendererError('当前 Windows 图形环境无法初始化 WebGL 视窗。');
      return;
    }
    engineRef.current = engine;
    return () => {
      engine.dispose();
      engineRef.current = null;
    };
  }, [highPerformance]);

  // Sync plate visibility & theme
  useEffect(() => {
    engineRef.current?.setShowPlate(showA1Plate);
  }, [showA1Plate, highPerformance]);

  useEffect(() => {
    const isLight =
      theme === 'light' ||
      (theme === 'system' && window.matchMedia('(prefers-color-scheme: light)').matches);
    engineRef.current?.setTheme(isLight);
  }, [theme, highPerformance]);

  useEffect(() => {
    engineRef.current?.setAccentColor(accentColor);
  }, [accentColor, highPerformance]);

  // Sync defect markers
  useEffect(() => {
    engineRef.current?.setDefects(defects);
    setActivePin(null);
  }, [defects, highPerformance]);

  // Sync external orbit (for dual compare view)
  useEffect(() => {
    if (externalOrbit && engineRef.current) {
      engineRef.current.setOrbitSnapshot(externalOrbit);
    }
  }, [externalOrbit]);

  // Load model whenever URL changes
  useEffect(() => {
    const engine = engineRef.current;
    if (!engine) return;
    if (!modelUrl) {
      engine.clearModel();
      setMetrics(null);
      setLoadError(null);
      setLoading(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setProgress(0);
    setLoadError(null);

    engine
      .loadModel(modelUrl, formatHint, shading, (ratio) => {
        if (!cancelled) setProgress(Math.round(ratio * 100));
      }, externalOrbit, inputUnit)
      .then((m) => {
        if (cancelled) return;
        setMetrics(m);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled || (err instanceof Error && err.message === 'stale_load')) return;
        setLoadError(err instanceof Error ? err.message : '3D 模型加载失败');
        setLoading(false);
      });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modelUrl, formatHint, inputUnit, highPerformance]);

  // Apply shading switch live
  useEffect(() => {
    engineRef.current?.applyShading(shading, metrics?.hasTextures);
  }, [shading, metrics?.hasTextures]);

  const viewportError = rendererError ?? loadError;
  const show3d = Boolean(modelUrl && !viewportError);
  const showFallbackImage = Boolean(!show3d && fallbackImageUrl);

  return (
    <div
      className={`relative w-full h-full overflow-hidden viewport-backdrop select-none ${className}`}
      onPointerDown={() => menu && setMenu(null)}
      onKeyDown={(event) => { if (event.key === 'Escape') setMenu(null); }}
      onContextMenuCapture={(event) => {
        if (contextMenuStyle === 'native') {
          event.stopPropagation();
          return;
        }
        if (!show3d) return;
        event.preventDefault();
        const bounds = event.currentTarget.getBoundingClientRect();
        setMenu({ x: Math.max(0, Math.min(event.clientX - bounds.left, bounds.width - 150)),
          y: Math.max(0, Math.min(event.clientY - bounds.top, bounds.height - 92)) });
      }}
    >
      {/* WebGL Canvas Host */}
      <div
        ref={containerRef}
        className={`w-full h-full transition-opacity duration-200 ${show3d ? 'opacity-100' : 'opacity-0 pointer-events-none'}`}
      />

      {/* 2D Fallback Image */}
      {showFallbackImage && (
        <div className="absolute inset-0 flex flex-col items-center justify-center p-6">
          <img
            src={fallbackImageUrl!}
            alt={label ?? '预览图'}
            className="max-h-full max-w-full object-contain rounded-lg border border-[var(--border)] shadow-lg"
          />
          {viewportError && (
            <div className="mt-3 flex items-center gap-2 rounded-lg bg-[var(--warn-soft)] border border-[var(--border-strong)] px-3 py-1.5 text-xs text-[var(--warn)]">
              <TriangleAlert className="w-3.5 h-3.5 shrink-0" />
              <span>{viewportError}</span>
            </div>
          )}
        </div>
      )}

      {/* Empty State */}
      {!show3d && !showFallbackImage && (!loading || viewportError) && (
        <div className="absolute inset-0 flex flex-col items-center justify-center p-8 text-center">
          <div className="w-14 h-14 rounded-2xl bg-[var(--surface-2)] border border-[var(--border-strong)] flex items-center justify-center mb-4">
            <Box className="w-6 h-6 text-[var(--accent)]" />
          </div>
          <p className="text-sm font-semibold text-[var(--ink)]">{modelUrl && viewportError ? '模型加载失败' : emptyTitle}</p>
          <p className="mt-1.5 max-w-sm text-xs text-[var(--muted)]">{modelUrl ? viewportError ?? emptySubtitle : emptySubtitle}</p>
        </div>
      )}

      {/* Loading Overlay */}
      {loading && !viewportError && (
        <div className="absolute inset-0 flex flex-col items-center justify-center bg-[var(--bg)]/55 backdrop-blur-[2px] z-20">
          <Loader2 className="w-6 h-6 animate-spin text-[var(--accent)]" />
          <p className="mt-2.5 text-xs font-medium text-[var(--ink)] font-mono-num">
            正在解析 3D 网格{progress > 0 ? ` · ${progress}%` : '...'}
          </p>
        </div>
      )}

      {/* Projected 3D Defect Pins */}
      {show3d && pins.length > 0 && (
        <div className="absolute inset-0 pointer-events-none z-10 overflow-hidden">
          {pins.map((pin) => {
            if (!pin.visible) return null;
            const isSelected = activePin === pin.index;
            const pinLabel = pin.defect.label ?? DEFECT_NAMES[pin.defect.kind ?? ''] ?? `异常点 ${pin.index + 1}`;
            return (
              <div
                key={pin.index}
                style={{ transform: `translate(${pin.x}px, ${pin.y}px)` }}
                className="absolute top-0 left-0 -translate-x-1/2 -translate-y-1/2 pointer-events-auto"
              >
                <button
                  type="button"
                  onClick={() => setActivePin(isSelected ? null : pin.index)}
                  className={`w-5 h-5 rounded-full text-[10px] font-bold font-mono-num flex items-center justify-center border shadow-md transition-transform cursor-pointer ${
                    isSelected
                      ? 'bg-[var(--danger)] text-white border-white scale-125'
                      : 'bg-[var(--danger)]/90 text-white border-white/80 hover:scale-110'
                  }`}
                  title={pinLabel}
                >
                  {pin.index + 1}
                </button>
                {isSelected && (
                  <div className="absolute left-6 top-1/2 -translate-y-1/2 z-30 w-52 rounded-lg bg-[var(--surface-1)] border border-[var(--border-strong)] p-2.5 text-left shadow-xl">
                    <div className="text-xs font-semibold text-[var(--danger)]">
                      {pinLabel}
                    </div>
                    {pin.defect.part && (
                      <div className="mt-0.5 text-[11px] text-[var(--muted)]">部件：{pin.defect.part}</div>
                    )}
                    {pin.defect.detail && (
                      <div className="mt-1 text-[11px] text-[var(--ink-soft)] leading-relaxed">{pin.defect.detail}</div>
                    )}
                    {typeof pin.defect.value_mm === 'number' && <div className="mt-1 text-xs">{pin.defect.value_mm} mm</div>}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Top-Left Badge */}
      {label && (
        <div className="absolute top-3 left-3 z-10 flex items-center gap-2 rounded-lg bg-[var(--surface-1)]/85 backdrop-blur-md border border-[var(--border)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--ink)]">
          <span className="w-1.5 h-1.5 rounded-full bg-[var(--accent)]" />
          <span>{label}</span>
          {defects.length > 0 && (
            <span className="ml-1 rounded bg-[var(--danger-soft)] px-1.5 py-0.2 text-[10.5px] text-[var(--danger)] font-mono-num">
              {defects.length} 处标注
            </span>
          )}
        </div>
      )}

      {/* Top-Right Metrics Pill */}
      {show3d && metrics && !compact && (
        <div className="absolute top-3 right-3 z-10 flex items-center gap-3 rounded-lg bg-[var(--surface-1)]/85 backdrop-blur-md border border-[var(--border)] px-3 py-1.5 text-[11px] text-[var(--ink-soft)] font-mono-num">
          <span>
            {metrics.sizeX} × {metrics.sizeY} × {metrics.sizeZ} {metrics.unitLabel}
          </span>
          <span className="text-[var(--border-strong)]">|</span>
          <span>{metrics.triangles.toLocaleString()} 面</span>
        </div>
      )}

      {/* Bottom Floating Studio Controls */}
      {show3d && (
        <div className="absolute bottom-3 left-3 right-3 z-10 flex flex-wrap items-center justify-between gap-2 pointer-events-none">
          {/* Left: Shading & Plate Controls */}
          <div className="pointer-events-auto flex items-center gap-1 rounded-lg bg-[var(--surface-1)]/88 backdrop-blur-md border border-[var(--border)] p-1 shadow-md">
            <button
              type="button"
              onClick={() => setShading('clay')}
              className={`px-2 py-1 rounded-md text-[11px] font-medium flex items-center gap-1 cursor-pointer transition-colors ${
                shading === 'clay'
                  ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                  : 'text-[var(--ink-soft)] hover:bg-[var(--surface-2)]'
              }`}
              title="灰模视图（检查几何形体）"
            >
              <Layers className="w-3 h-3" />
              <span>灰模</span>
            </button>
            <button
              type="button"
              onClick={() => setShading('original')}
              disabled={!metrics?.hasTextures}
              className={`px-2 py-1 rounded-md text-[11px] font-medium flex items-center gap-1 cursor-pointer transition-colors disabled:opacity-40 disabled:cursor-not-allowed ${
                shading === 'original'
                  ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                  : 'text-[var(--ink-soft)] hover:bg-[var(--surface-2)]'
              }`}
              title={metrics?.hasTextures ? '原材质视图' : '当前模型无贴图材质'}
            >
              <Palette className="w-3 h-3" />
              <span>原材质</span>
            </button>
            <button
              type="button"
              onClick={() => setShading('wireframe')}
              className={`px-2 py-1 rounded-md text-[11px] font-medium flex items-center gap-1 cursor-pointer transition-colors ${
                shading === 'wireframe'
                  ? 'bg-[var(--accent)] text-[var(--accent-ink)]'
                  : 'text-[var(--ink-soft)] hover:bg-[var(--surface-2)]'
              }`}
              title="网格线框视图"
            >
              <Grid3x3 className="w-3 h-3" />
              <span>线框</span>
            </button>
            <div className="w-px h-4 bg-[var(--border-strong)] mx-0.5" />
            <button
              type="button"
              onClick={() => setPreference('showA1Plate', !showA1Plate)}
              className={`px-2 py-1 rounded-md text-[11px] font-medium flex items-center gap-1 cursor-pointer transition-colors ${
                showA1Plate
                  ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                  : 'text-[var(--muted)] hover:bg-[var(--surface-2)]'
              }`}
              title="切换 Bambu Lab A1 256×256×256mm 热床网格"
            >
              <Compass className="w-3 h-3" />
              <span>A1 热床</span>
            </button>
          </div>

          {/* Right: Camera Presets */}
          {!compact && (
            <div className="pointer-events-auto flex items-center gap-0.5 rounded-lg bg-[var(--surface-1)]/88 backdrop-blur-md border border-[var(--border)] p-1 shadow-md">
              {PRESETS.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => engineRef.current?.setCameraPreset(preset.id)}
                  className="px-2 py-1 rounded-md text-[11px] font-medium text-[var(--ink-soft)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] cursor-pointer transition-colors"
                >
                  {preset.label}
                </button>
              ))}
              <button
                type="button"
                onClick={() => engineRef.current?.setCameraPreset('iso')}
                className="p-1 rounded-md text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] cursor-pointer"
                title="重置相机"
              >
                <RotateCcw className="w-3.5 h-3.5" />
              </button>
            </div>
          )}
        </div>
      )}
      {menu && contextMenuStyle === 'studio' && show3d && (
        <div className="absolute z-30 w-36 rounded-lg border border-[var(--border)] bg-[var(--surface-1)] p-1 shadow" style={{ left: menu.x, top: menu.y }} onPointerDown={(event) => event.stopPropagation()}>
          <button type="button" autoFocus className="studio-btn w-full justify-start px-2 py-1 text-xs" onClick={() => {
            engineRef.current?.setCameraPreset('iso');
            setMenu(null);
          }}>重置相机</button>
          <button type="button" className="studio-btn w-full justify-start px-2 py-1 text-xs" onClick={() => {
            setPreference('showA1Plate', !showA1Plate);
            setMenu(null);
          }}>{showA1Plate ? '隐藏 A1 热床' : '显示 A1 热床'}</button>
        </div>
      )}
    </div>
  );
}
