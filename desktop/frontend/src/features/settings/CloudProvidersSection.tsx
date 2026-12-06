import { useMemo, useState } from 'react';
import {
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  Eye,
  EyeOff,
  Filter,
  Inbox,
  KeyRound,
  Layers,
  Loader2,
  Minus,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  Sparkles,
  X,
  Zap,
} from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { desktopCommands, normalizeError, workbenchRequest } from '@/api/tauri';
import { queryKeys, useAppConfig, useCloudSettings } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';
import { BrandAvatar } from '@/components/ui/BrandAvatar';
import { Switch } from '@/components/ui/Switch';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { StatusBadge } from '@/components/ui/StatusBadge';
import type { CloudModelOption } from '@/types/api';

interface FieldSpec {
  key: string;
  label: string;
  secret?: boolean;
  type?: 'text' | 'number';
  placeholder?: string;
}

interface ProviderSpec {
  id: string;
  name: string;
  subtitle: string;
  defaultEndpoint: string;
  endpointKey?: string;
  consoleUrl: string;
  secretKey: string;
  extraFields?: FieldSpec[];
}

const PROVIDERS: ProviderSpec[] = [
  {
    id: 'tokenhub',
    name: 'TokenHub',
    subtitle: '腾讯混元 HY-3D 3.0 / 3.1 / 3.6 / Express、Rodin、Hi3D',
    defaultEndpoint: 'https://tokenhub.tencentmaas.com/v1',
    consoleUrl: 'https://console.cloud.tencent.com/tokenhub/apikey?regionId=1',
    secretKey: 'tokenhub_key',
    extraFields: [
      { key: 'tokenhub_model', label: '默认模型 ID', placeholder: 'hy-3d-3.1' },
      { key: 'tokenhub_face_count', label: '目标面数上限', type: 'number', placeholder: '150000' },
    ],
  },
  {
    id: 'dashscope',
    name: '千问 AI 平台 (百炼)',
    subtitle: '云端尺寸件与手办规划大模型（默认 qwen3.7-plus）',
    defaultEndpoint: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    endpointKey: 'ali_url',
    consoleUrl: 'https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key',
    secretKey: 'ali_key',
    extraFields: [{ key: 'ali_model', label: '规划模型名称', placeholder: 'qwen3.7-plus' }],
  },
  {
    id: 'tripo',
    name: 'Tripo 中国站',
    subtitle: 'Tripo H3.1 高精度白模与 P2 四边面 FBX',
    defaultEndpoint: 'https://openapi.tripo3d.com/v3',
    consoleUrl: 'https://developers.tripo3d.com/en/keys',
    secretKey: 'tripo_key',
  },
  {
    id: 'meshy',
    name: 'Meshy',
    subtitle: 'Meshy 7.1 Ultra 2K / 标准 / 6 Lite / T2.5',
    defaultEndpoint: 'https://api.meshy.ai/openapi/v1',
    consoleUrl: 'https://www.meshy.ai/developers/keys',
    secretKey: 'meshy_key',
  },
  {
    id: 'fal',
    name: 'fal (TRELLIS.2)',
    subtitle: 'TRELLIS.2 原生带 PBR 贴图 GLB 生成',
    defaultEndpoint: 'https://queue.fal.run',
    consoleUrl: 'https://fal.ai/dashboard/keys',
    secretKey: 'fal_key',
  },
  {
    id: 'tencent',
    name: '腾讯云混元原接口',
    subtitle: '兼容旧版 SecretId / SecretKey 原生接口续查',
    defaultEndpoint: 'https://ai3d.tencentcloudapi.com',
    consoleUrl: 'https://console.cloud.tencent.com/cam/capi',
    secretKey: 'tencent_key',
    extraFields: [
      { key: 'tencent_id', label: 'SecretId', secret: true, placeholder: 'AKID...' },
      { key: 'tencent_region', label: '地域 (Region)', placeholder: 'ap-guangzhou' },
      { key: 'tencent_model', label: '默认版本', placeholder: '3.0' },
      { key: 'face_count', label: '默认面数', type: 'number', placeholder: '100000' },
    ],
  },
];

function groupFamilyName(modelId: string): string {
  if (modelId.startsWith('hy-3d-3.6') || modelId.startsWith('hy-3d-express')) return 'hy3d-next';
  if (modelId.startsWith('hy-3d')) return 'hy3d';
  if (modelId.startsWith('rodin')) return 'rodin';
  if (modelId.startsWith('hi3d')) return 'hi3d';
  if (modelId.startsWith('tripo')) return 'tripo';
  if (modelId.startsWith('meshy-7')) return 'meshy-7';
  if (modelId.startsWith('meshy')) return 'meshy-lite';
  if (modelId.startsWith('trellis')) return 'trellis';
  return 'default';
}

export function CloudProvidersSection() {
  const qc = useQueryClient();
  const pushToast = useLayoutStore((s) => s.pushToast);
  const setSettingsSection = useLayoutStore((s) => s.setSettingsSection);

  const { data: config, refetch: refetchConfig } = useAppConfig();
  const { data: cloudSettings } = useCloudSettings();

  const enabledProviders = usePreferencesStore((s) => s.enabledProviders);
  const toggleProviderEnabled = usePreferencesStore((s) => s.toggleProviderEnabled);
  const pinnedCloudModels = usePreferencesStore((s) => s.pinnedCloudModels);
  const togglePinnedModel = usePreferencesStore((s) => s.togglePinnedModel);
  const setPinnedModels = usePreferencesStore((s) => s.setPinnedModels);
  const defaultCloudModel = usePreferencesStore((s) => s.defaultCloudModel);
  const setPreference = usePreferencesStore((s) => s.setPreference);

  const [selectedId, setSelectedId] = useState<string>('tokenhub');
  const [providerSearch, setProviderSearch] = useState('');
  const [onlyConfigured, setOnlyConfigured] = useState(false);

  const [endpointDraft, setEndpointDraft] = useState<Record<string, string>>({});
  const [extraDrafts, setExtraDrafts] = useState<Record<string, Record<string, string>>>({});
  const [extraOpen, setExtraOpen] = useState(false);

  // Key Modal State (Matches Reference Images #8 & #9)
  const [keyModalOpen, setKeyModalOpen] = useState(false);
  const [keyInput, setKeyInput] = useState('');
  const [secondaryIdInput, setSecondaryIdInput] = useState('');
  const [revealModalKey, setRevealModalKey] = useState(false);
  const [savingKey, setSavingKey] = useState(false);

  // Model Selector Modal State (Matches Reference Image #1)
  const [modelModalOpen, setModelModalOpen] = useState(false);
  const [modelSearch, setModelSearch] = useState('');
  const [modelFilterTab, setModelFilterTab] = useState<'all' | 'single' | 'multi'>('all');
  const [modalSelection, setModalSelection] = useState<string[]>([]);
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});

  // Inline test state
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ status: string; message: string } | null>(null);

  const activeProvider = PROVIDERS.find((p) => p.id === selectedId) ?? PROVIDERS[0];
  const savedState = cloudSettings?.providers?.[activeProvider.id] ?? {};
  const isConfigured = savedState[activeProvider.secretKey] === true;
  const isEnabled = enabledProviders[activeProvider.id] ?? isConfigured;

  const allCatalogModels = useMemo<CloudModelOption[]>(() => {
    const catalog = config?.cloud_catalog?.models ?? [];
    if (activeProvider.id === 'dashscope') {
      const modelName = String(savedState.ali_model ?? config?.cloud_api?.planning ?? 'qwen3.7-plus');
      return [{ id: modelName, provider: 'dashscope', label: `${modelName} · 规划模型`, max_views: 1 }];
    }
    return catalog.filter((m) => m.provider === activeProvider.id);
  }, [config, activeProvider.id, savedState.ali_model]);

  const displayedModels = useMemo(() => {
    if (activeProvider.id === 'dashscope') return allCatalogModels;
    return allCatalogModels.filter((m) => pinnedCloudModels.includes(m.id));
  }, [allCatalogModels, pinnedCloudModels, activeProvider.id]);

  const groupedDisplayed = useMemo(() => {
    const map = new Map<string, CloudModelOption[]>();
    for (const m of displayedModels) {
      const g = groupFamilyName(m.id);
      map.set(g, [...(map.get(g) ?? []), m]);
    }
    return Array.from(map.entries());
  }, [displayedModels]);

  const filteredProviders = PROVIDERS.filter((p) => {
    const configured = cloudSettings?.providers?.[p.id]?.[p.secretKey] === true;
    if (onlyConfigured && !configured) return false;
    const q = providerSearch.trim().toLowerCase();
    if (!q) return true;
    return p.name.toLowerCase().includes(q) || p.id.toLowerCase().includes(q) || p.subtitle.toLowerCase().includes(q);
  });

  const currentEndpoint =
    activeProvider.endpointKey && activeProvider.id in endpointDraft
      ? endpointDraft[activeProvider.id]
      : activeProvider.endpointKey && typeof savedState[activeProvider.endpointKey] === 'string'
      ? String(savedState[activeProvider.endpointKey])
      : activeProvider.defaultEndpoint;

  const openKeyModal = () => {
    setKeyInput('');
    setSecondaryIdInput('');
    setRevealModalKey(false);
    setKeyModalOpen(true);
  };

  const openModelPicker = () => {
    const initialIds = allCatalogModels
      .map((m) => m.id)
      .filter((id) => pinnedCloudModels.includes(id));
    setModalSelection(initialIds.length > 0 ? initialIds : allCatalogModels.map((m) => m.id));
    setModelSearch('');
    setModelFilterTab('all');
    setModelModalOpen(true);
  };

  const saveCredentials = async (openModelsNext: boolean) => {
    setSavingKey(true);
    setTestResult(null);
    try {
      const values: Record<string, unknown> = {
        [activeProvider.secretKey]: keyInput.trim(),
      };
      if (activeProvider.id === 'tencent' && secondaryIdInput.trim()) {
        values.tencent_id = secondaryIdInput.trim();
      }
      if (activeProvider.endpointKey && currentEndpoint.trim()) {
        values[activeProvider.endpointKey] = currentEndpoint.trim();
      }
      const extras = extraDrafts[activeProvider.id] ?? {};
      for (const f of activeProvider.extraFields ?? []) {
        if (f.key in extras && extras[f.key].trim()) {
          values[f.key] = f.type === 'number' ? Number(extras[f.key]) : extras[f.key].trim();
        }
      }

      await workbenchRequest('/api/cloud-settings', {
        provider: activeProvider.id,
        values,
      });
      toggleProviderEnabled(activeProvider.id, true);
      await qc.invalidateQueries({ queryKey: queryKeys.cloudSettings });
      await qc.invalidateQueries({ queryKey: queryKeys.cloudHistory });
      await qc.invalidateQueries({ queryKey: queryKeys.config });
      setKeyModalOpen(false);
      setKeyInput('');
      pushToast({ kind: 'success', title: `${activeProvider.name} 密钥已加密保存` });

      if (openModelsNext && allCatalogModels.length > 0) {
        openModelPicker();
      }
    } catch (err) {
      pushToast({ kind: 'error', title: '保存失败', detail: normalizeError(err).message });
    } finally {
      setSavingKey(false);
    }
  };

  const handleSaveEndpointOrExtras = async () => {
    try {
      const values: Record<string, unknown> = { [activeProvider.secretKey]: '' };
      if (activeProvider.endpointKey) {
        values[activeProvider.endpointKey] = currentEndpoint.trim();
      }
      const extras = extraDrafts[activeProvider.id] ?? {};
      for (const f of activeProvider.extraFields ?? []) {
        if (f.key in extras) {
          const raw = extras[f.key].trim();
          if (raw) values[f.key] = f.type === 'number' ? Number(raw) : raw;
        }
      }
      await workbenchRequest('/api/cloud-settings', {
        provider: activeProvider.id,
        values,
      });
      await qc.invalidateQueries({ queryKey: queryKeys.cloudSettings });
      await qc.invalidateQueries({ queryKey: queryKeys.config });
      pushToast({ kind: 'success', title: '端点与附加参数已更新' });
    } catch (err) {
      pushToast({ kind: 'error', title: '保存失败', detail: normalizeError(err).message });
    }
  };

  const handleTestConnection = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await workbenchRequest<{ status: string; message: string }>('/api/cloud-settings/test', {
        provider: activeProvider.id,
        values: {},
      });
      setTestResult(res);
    } catch (err) {
      setTestResult({ status: 'error', message: normalizeError(err).message });
    } finally {
      setTesting(false);
    }
  };

  // Filtered models inside Modal #2 (Image #1)
  const modalFilteredModels = useMemo(() => {
    const q = modelSearch.trim().toLowerCase();
    return allCatalogModels.filter((m) => {
      if (modelFilterTab === 'single' && (m.max_views ?? 1) > 1) return false;
      if (modelFilterTab === 'multi' && (m.max_views ?? 1) <= 1) return false;
      if (!q) return true;
      return m.label.toLowerCase().includes(q) || m.id.toLowerCase().includes(q);
    });
  }, [allCatalogModels, modelSearch, modelFilterTab]);

  const modalGrouped = useMemo(() => {
    const map = new Map<string, CloudModelOption[]>();
    for (const m of modalFilteredModels) {
      const g = groupFamilyName(m.id);
      map.set(g, [...(map.get(g) ?? []), m]);
    }
    return Array.from(map.entries());
  }, [modalFilteredModels]);

  const handleConfirmModelSelection = () => {
    const otherProvidersPinned = pinnedCloudModels.filter(
      (id) => !allCatalogModels.some((m) => m.id === id),
    );
    setPinnedModels([...otherProvidersPinned, ...modalSelection]);
    setModelModalOpen(false);
    pushToast({ kind: 'success', title: `已更新 ${activeProvider.name} 可用模型列表` });
  };

  return (
    <div className="flex-1 flex overflow-hidden">
      {/* Middle Column: Provider Directory (Exact match to Images #4, #7, #10) */}
      <div className="w-[254px] shrink-0 border-r border-[var(--border)] bg-[var(--bg)] flex flex-col">
        <div className="p-3">
          <div className="relative flex items-center">
            <Search className="w-3.5 h-3.5 text-[var(--muted)] absolute left-3 pointer-events-none" />
            <input
              type="text"
              value={providerSearch}
              onChange={(e) => setProviderSearch(e.target.value)}
              placeholder="搜索模型平台..."
              className="studio-input pl-8 pr-8 py-1.5 text-xs rounded-[10px]"
            />
            <button
              type="button"
              onClick={() => setOnlyConfigured((v) => !v)}
              className={`absolute right-2 p-1 rounded cursor-pointer transition-colors ${
                onlyConfigured ? 'text-[var(--accent)]' : 'text-[var(--muted)] hover:text-[var(--ink)]'
              }`}
              title={onlyConfigured ? '显示全部平台' : '仅显示已配置平台'}
            >
              <Filter className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto px-2.5 space-y-1">
          {filteredProviders.map((p) => {
            const configured = cloudSettings?.providers?.[p.id]?.[p.secretKey] === true;
            const enabled = enabledProviders[p.id] ?? configured;
            const selected = p.id === activeProvider.id;

            return (
              <button
                key={p.id}
                type="button"
                onClick={() => {
                  setSelectedId(p.id);
                  setTestResult(null);
                  setExtraOpen(false);
                }}
                className={`w-full flex items-center justify-between gap-2.5 px-3 py-2.5 rounded-[11px] text-left transition-colors cursor-pointer ${
                  selected
                    ? 'bg-[var(--surface-2)] text-[var(--ink)] font-medium'
                    : 'text-[var(--ink-soft)] hover:bg-[var(--surface-2)]/55 hover:text-[var(--ink)]'
                }`}
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <BrandAvatar brand={p.id} size="md" />
                  <span className="text-[13px] truncate">{p.name}</span>
                </div>
                {configured && enabled && (
                  <span
                    style={{ backgroundColor: 'var(--accent)' }}
                    className="w-1.5 h-1.5 rounded-full shrink-0"
                  />
                )}
              </button>
            );
          })}
        </div>

        <div className="p-3 border-t border-[var(--border)]">
          <button
            type="button"
            onClick={() => setSettingsSection('archive')}
            className="studio-btn w-full py-2 rounded-[10px] text-xs text-[var(--ink-soft)]"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>查看凭据保存记录</span>
          </button>
        </div>
      </div>

      {/* Right Column: Provider Detail & Models (Exact match to Images #4, #7, #10) */}
      <div className="flex-1 min-w-0 overflow-y-auto px-8 py-6 space-y-6">
        {/* Header Row */}
        <div className="flex items-center justify-between gap-4">
          <div className="flex items-center gap-2.5">
            <h2 className="text-[17px] font-semibold text-[var(--ink)]">{activeProvider.name}</h2>
            {activeProvider.extraFields && activeProvider.extraFields.length > 0 && (
              <button
                type="button"
                onClick={() => setExtraOpen((v) => !v)}
                className={`p-1 rounded-md transition-colors cursor-pointer ${
                  extraOpen ? 'text-[var(--accent)] bg-[var(--accent-soft)]' : 'text-[var(--muted)] hover:text-[var(--ink)]'
                }`}
                title="高级模型参数"
              >
                <Settings2 className="w-4 h-4" />
              </button>
            )}
          </div>
          <Switch
            checked={isEnabled}
            onChange={(val) => toggleProviderEnabled(activeProvider.id, val)}
            label={`启用 ${activeProvider.name}`}
          />
        </div>

        {/* Section 1: API Key */}
        <div className="space-y-2">
          <div className="flex items-center gap-2.5 text-[13px]">
            <span className="font-medium text-[var(--ink)]">API 密钥</span>
            <button
              type="button"
              onClick={() =>
                desktopCommands.openProvider(activeProvider.consoleUrl).catch((err) => {
                  pushToast({ kind: 'error', title: '无法打开浏览器', detail: normalizeError(err).message });
                })
              }
              className="text-xs text-[var(--link)] hover:underline cursor-pointer"
            >
              获取密钥
            </button>
          </div>

          {isConfigured ? (
            <div className="flex items-center gap-2">
              <div className="relative flex-1">
                <input
                  type="text"
                  readOnly
                  value="sk•••••••••••••••••••• (Windows DPAPI 已加密保存)"
                  onClick={openKeyModal}
                  className="studio-input pr-9 font-mono-num text-xs cursor-pointer"
                />
                <button
                  type="button"
                  onClick={openKeyModal}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
                  title="修改 API 密钥"
                >
                  <Eye className="w-4 h-4" />
                </button>
              </div>
              <button
                type="button"
                onClick={openKeyModal}
                className="studio-btn p-2.5"
                title="更换 API 密钥"
              >
                <KeyRound className="w-4 h-4 text-[var(--ink-soft)]" />
              </button>
              <button
                type="button"
                disabled={testing}
                onClick={handleTestConnection}
                className="studio-btn px-4 py-2 text-xs"
              >
                {testing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : '检测'}
              </button>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={openKeyModal}
                className="flex-1 h-[38px] rounded-[10px] border border-[var(--border-strong)] bg-[var(--surface-1)] hover:bg-[var(--surface-2)] flex items-center justify-center gap-2 text-xs font-medium text-[var(--ink-soft)] hover:text-[var(--ink)] transition-colors cursor-pointer"
              >
                <KeyRound className="w-3.5 h-3.5" />
                <span>添加 API 密钥</span>
              </button>
              <button
                type="button"
                onClick={openKeyModal}
                className="studio-btn p-2.5"
                title="添加 API 密钥"
              >
                <KeyRound className="w-4 h-4 text-[var(--muted)]" />
              </button>
            </div>
          )}

          {testResult && (
            <div className="rounded-[10px] bg-[var(--surface-1)] border border-[var(--border)] px-3.5 py-2 flex items-center justify-between gap-3 text-xs">
              <span className="text-[var(--ink-soft)]">{testResult.message}</span>
              <StatusBadge status={testResult.status} />
            </div>
          )}
        </div>

        {/* Section 2: API Endpoint */}
        <div className="space-y-2">
          <div className="flex items-center gap-2.5 text-[13px]">
            <span className="font-medium text-[var(--ink)]">API 地址</span>
            <span className="text-xs text-[var(--muted)]">{activeProvider.subtitle}</span>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="text"
              readOnly={!activeProvider.endpointKey}
              value={currentEndpoint}
              onChange={(e) =>
                activeProvider.endpointKey &&
                setEndpointDraft((prev) => ({ ...prev, [activeProvider.id]: e.target.value }))
              }
              className="studio-input flex-1 font-mono-num text-xs"
            />
            <button
              type="button"
              onClick={() => {
                if (activeProvider.endpointKey || (activeProvider.extraFields?.length ?? 0) > 0) {
                  setExtraOpen((v) => !v);
                }
              }}
              className="studio-btn p-2.5"
              title="端点与默认参数设置"
            >
              <Settings2 className="w-4 h-4 text-[var(--muted)]" />
            </button>
          </div>
        </div>

        {/* Collapsible Extra Provider Parameters */}
        {extraOpen && activeProvider.extraFields && (
          <div className="studio-card p-4 space-y-3">
            <div className="text-xs font-semibold text-[var(--ink)]">服务商附加参数</div>
            <div className="grid grid-cols-2 gap-3">
              {activeProvider.extraFields
                .filter((f) => !f.secret)
                .map((f) => {
                  const val =
                    extraDrafts[activeProvider.id]?.[f.key] ??
                    (savedState[f.key] !== undefined ? String(savedState[f.key]) : '');
                  return (
                    <div key={f.key} className="space-y-1">
                      <label className="text-xs text-[var(--muted)]">{f.label}</label>
                      <input
                        type={f.type ?? 'text'}
                        value={val}
                        placeholder={f.placeholder}
                        onChange={(e) =>
                          setExtraDrafts((prev) => ({
                            ...prev,
                            [activeProvider.id]: {
                              ...(prev[activeProvider.id] ?? {}),
                              [f.key]: e.target.value,
                            },
                          }))
                        }
                        className="studio-input text-xs py-1.5"
                      />
                    </div>
                  );
                })}
            </div>
            <div className="flex justify-end">
              <button
                type="button"
                onClick={handleSaveEndpointOrExtras}
                className="studio-btn studio-btn-primary py-1.5 px-3.5 text-xs"
              >
                保存参数
              </button>
            </div>
          </div>
        )}

        {/* Section 3: Models List (Exact match to Images #4, #7, #10) */}
        <div className="space-y-3 pt-1">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span className="text-[14px] font-semibold text-[var(--ink)]">模型</span>
              <span className="text-xs font-mono-num text-[var(--muted)]">{displayedModels.length}</span>
            </div>

            <div className="flex items-center">
              <button
                type="button"
                onClick={() => {
                  refetchConfig();
                  openModelPicker();
                }}
                className="studio-btn rounded-r-none border-r-0 px-3 py-1.5 text-xs"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                <span>同步模型</span>
              </button>
              <button
                type="button"
                onClick={openModelPicker}
                className="studio-btn rounded-l-none px-2.5 py-1.5 text-xs"
                title="选择启用模型"
              >
                <Plus className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          {groupedDisplayed.length === 0 ? (
            <div className="py-16 flex flex-col items-center justify-center text-center">
              <div className="w-12 h-12 rounded-2xl bg-[var(--surface-1)] border border-[var(--border)] flex items-center justify-center mb-3 text-[var(--muted)]">
                <Inbox className="w-6 h-6 opacity-60" />
              </div>
              <div className="text-[13px] font-medium text-[var(--ink-soft)]">请选择模型</div>
              <div className="text-xs text-[var(--muted)] mt-1">点击上方的“同步模型”或“+”添加模型</div>
            </div>
          ) : (
            <div className="space-y-3">
              {groupedDisplayed.map(([groupName, models]) => {
                const collapsed = Boolean(collapsedGroups[groupName]);
                return (
                  <div
                    key={groupName}
                    className="rounded-[14px] bg-[var(--surface-1)] border border-[var(--border)] overflow-hidden"
                  >
                    <button
                      type="button"
                      onClick={() =>
                        setCollapsedGroups((prev) => ({ ...prev, [groupName]: !prev[groupName] }))
                      }
                      className="w-full px-4 py-2.5 flex items-center gap-2 text-xs font-medium text-[var(--ink-soft)] bg-[var(--surface-2)]/45 hover:bg-[var(--surface-2)] transition-colors cursor-pointer"
                    >
                      {collapsed ? (
                        <ChevronRight className="w-3.5 h-3.5 text-[var(--muted)]" />
                      ) : (
                        <ChevronDown className="w-3.5 h-3.5 text-[var(--muted)]" />
                      )}
                      <span className="font-mono-num">{groupName}</span>
                      <span className="text-[11px] text-[var(--muted)] font-mono-num">{models.length}</span>
                    </button>

                    {!collapsed && (
                      <div className="divide-y divide-[var(--border)]">
                        {models.map((m) => {
                          const isDefault = defaultCloudModel === m.id;
                          return (
                            <div
                              key={m.id}
                              className="px-4 py-3 flex items-center justify-between gap-3 hover:bg-[var(--surface-2)]/30 transition-colors"
                            >
                              <div className="flex items-center gap-2.5 min-w-0">
                                <BrandAvatar brand={m.id} size="sm" />
                                <span className="text-[13px] font-medium text-[var(--ink)] truncate">
                                  {m.label}
                                </span>
                                {isDefault && (
                                  <span className="text-[10.5px] px-2 py-0.5 rounded-full bg-[var(--accent-soft)] text-[var(--accent)] font-medium">
                                    默认
                                  </span>
                                )}
                              </div>

                              {/* Capability Badges + Row Actions (Matches Images #1, #4, #7) */}
                              <div className="flex items-center gap-1.5 shrink-0">
                                <span
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-[var(--ok-soft)] text-[var(--ok)]"
                                  title={(m.max_views ?? 1) > 1 ? `支持最多 ${m.max_views} 张多视角参考图` : '单张正面图生成'}
                                >
                                  <Eye className="w-3 h-3" />
                                  <span>{(m.max_views ?? 1) > 1 ? `${m.max_views}视角` : '单图'}</span>
                                </span>

                                <span
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-[var(--info-soft)] text-[var(--info)]"
                                  title={m.source_material ? '包含原生 PBR 贴图' : '高精度几何白模'}
                                >
                                  <Layers className="w-3 h-3" />
                                  <span>{m.source_material ? '带贴图' : '白模'}</span>
                                </span>

                                {m.cost && (
                                  <span
                                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-[var(--warn-soft)] text-[var(--warn)]"
                                    title={m.cost}
                                  >
                                    <Zap className="w-3 h-3" />
                                  </span>
                                )}

                                {activeProvider.id !== 'dashscope' && (
                                  <>
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setPreference('defaultCloudModel', m.id);
                                        pushToast({ kind: 'success', title: `已设为默认云端模型：${m.label}` });
                                      }}
                                      className={`p-1.5 rounded-md cursor-pointer transition-colors ${
                                        isDefault
                                          ? 'text-[var(--accent)]'
                                          : 'text-[var(--muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-2)]'
                                      }`}
                                      title="设为默认云端模型"
                                    >
                                      <Sparkles className="w-3.5 h-3.5" />
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => togglePinnedModel(m.id)}
                                      className="p-1.5 rounded-md text-[var(--muted)] hover:text-[var(--danger)] hover:bg-[var(--danger-soft)] transition-colors cursor-pointer"
                                      title="从列表移除"
                                    >
                                      <Minus className="w-3.5 h-3.5" />
                                    </button>
                                  </>
                                )}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* MODAL 1: Add / Edit API Key (Exact 1:1 match to Reference Images #8 & #9) */}
      {keyModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--modal-backdrop)] backdrop-blur-[2px] p-4"
          onClick={() => setKeyModalOpen(false)}
        >
          <div
            style={{ boxShadow: 'var(--shadow-modal)' }}
            className="w-full max-w-[460px] rounded-[16px] bg-[var(--surface-1)] border border-[var(--border-strong)] p-5 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <BrandAvatar brand={activeProvider.id} size="md" />
                <span className="text-[15px] font-semibold text-[var(--ink)]">{activeProvider.name}</span>
                <span className="text-xs text-[var(--muted)]">· {isConfigured ? '更新 API 密钥' : '添加 API 密钥'}</span>
              </div>
              <button
                type="button"
                onClick={() => setKeyModalOpen(false)}
                className="p-1 rounded-md text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-3">
              {activeProvider.id === 'tencent' && (
                <input
                  type="text"
                  value={secondaryIdInput}
                  onChange={(e) => setSecondaryIdInput(e.target.value)}
                  placeholder="输入腾讯云 SecretId (AKID...)"
                  className="studio-input font-mono-num text-xs"
                />
              )}

              <div className="relative">
                <input
                  type={revealModalKey ? 'text' : 'password'}
                  value={keyInput}
                  onChange={(e) => setKeyInput(e.target.value)}
                  placeholder={activeProvider.id === 'tencent' ? '输入腾讯云 SecretKey' : '输入 API 密钥'}
                  autoFocus
                  className="studio-input pr-10 font-mono-num text-[13px] border-[var(--accent)]"
                />
                <button
                  type="button"
                  onClick={() => setRevealModalKey((v) => !v)}
                  className="absolute right-3 top-1/2 -translate-y-1/2 text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
                >
                  {revealModalKey ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>

              <div>
                <button
                  type="button"
                  onClick={() => desktopCommands.openProvider(activeProvider.consoleUrl).catch(() => {})}
                  className="text-xs text-[var(--link)] hover:underline cursor-pointer"
                >
                  获取密钥
                </button>
              </div>
            </div>

            <div className="pt-2 flex items-center justify-between">
              <button
                type="button"
                disabled={savingKey || !keyInput.trim()}
                onClick={() => saveCredentials(false)}
                className="studio-btn px-3.5 py-2 text-xs"
              >
                保存并关闭
              </button>
              <button
                type="button"
                disabled={savingKey || !keyInput.trim()}
                onClick={() => saveCredentials(true)}
                className="studio-btn studio-btn-contrast px-4 py-2 text-xs"
              >
                {savingKey ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : '下一步'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* MODAL 2: Select Models Browser (Exact 1:1 match to Reference Image #1) */}
      {modelModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--modal-backdrop)] backdrop-blur-[2px] p-4"
          onClick={() => setModelModalOpen(false)}
        >
          <div
            style={{ boxShadow: 'var(--shadow-modal)' }}
            className="w-full max-w-[600px] max-h-[82vh] flex flex-col rounded-[18px] bg-[var(--surface-1)] border border-[var(--border-strong)] overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header */}
            <div className="px-5 pt-4 pb-3 flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  onClick={() => {
                    setModelModalOpen(false);
                    openKeyModal();
                  }}
                  className="p-1 rounded-md text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
                  title="返回修改密钥"
                >
                  <ArrowLeft className="w-4 h-4" />
                </button>
                <BrandAvatar brand={activeProvider.id} size="md" />
                <span className="text-[15px] font-semibold text-[var(--ink)]">{activeProvider.name}</span>
                <span className="text-xs text-[var(--muted)]">· 选择模型</span>
              </div>
              <button
                type="button"
                onClick={() => setModelModalOpen(false)}
                className="p-1 rounded-md text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Search & Filter Bar */}
            <div className="px-5 pb-3 space-y-2.5">
              <div className="flex items-center gap-2">
                <div className="relative flex-1">
                  <Search className="w-3.5 h-3.5 text-[var(--muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                  <input
                    type="text"
                    value={modelSearch}
                    onChange={(e) => setModelSearch(e.target.value)}
                    placeholder="搜索模型..."
                    className="studio-input pl-8 py-2 text-xs"
                  />
                </div>
                <button
                  type="button"
                  onClick={() => {
                    const allIds = modalFilteredModels.map((m) => m.id);
                    const allChecked = allIds.every((id) => modalSelection.includes(id));
                    setModalSelection(
                      allChecked
                        ? modalSelection.filter((id) => !allIds.includes(id))
                        : Array.from(new Set([...modalSelection, ...allIds])),
                    );
                  }}
                  className="studio-btn py-2 px-3.5 text-xs"
                >
                  全选
                </button>
              </div>

              <SegmentedControl
                fullWidth
                value={modelFilterTab}
                onChange={setModelFilterTab}
                options={[
                  { value: 'all', label: '全部', badge: allCatalogModels.length },
                  {
                    value: 'single',
                    label: '单图生成',
                    badge: allCatalogModels.filter((m) => (m.max_views ?? 1) <= 1).length,
                  },
                  {
                    value: 'multi',
                    label: '多视角生成',
                    badge: allCatalogModels.filter((m) => (m.max_views ?? 1) > 1).length,
                  },
                ]}
              />
            </div>

            {/* Grouped Scrollable Model List */}
            <div className="flex-1 overflow-y-auto px-5 py-2 space-y-3">
              {modalGrouped.map(([gName, models]) => (
                <div key={gName} className="space-y-1">
                  <div className="flex items-center justify-between py-1 text-xs font-semibold text-[var(--ink-soft)]">
                    <span className="flex items-center gap-1.5 font-mono-num">
                      <ChevronDown className="w-3.5 h-3.5 text-[var(--muted)]" />
                      {gName}
                      <span className="px-1.5 py-0.2 rounded-full bg-[var(--surface-2)] text-[10.5px] text-[var(--muted)]">
                        {models.length}
                      </span>
                    </span>
                  </div>

                  {models.map((m) => {
                    const checked = modalSelection.includes(m.id);
                    return (
                      <label
                        key={m.id}
                        className="flex items-center justify-between gap-3 px-2.5 py-2 rounded-[10px] hover:bg-[var(--surface-2)]/60 cursor-pointer transition-colors"
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          <BrandAvatar brand={m.id} size="sm" />
                          <div className="min-w-0">
                            <div className="text-[13px] font-medium text-[var(--ink)] truncate">{m.label}</div>
                            {m.cost && <div className="text-[11px] text-[var(--muted)]">{m.cost}</div>}
                          </div>
                        </div>

                        <div className="flex items-center gap-2 shrink-0">
                          <span className="px-2 py-0.5 rounded-full text-[10.5px] bg-[var(--ok-soft)] text-[var(--ok)]">
                            {(m.max_views ?? 1) > 1 ? `${m.max_views}视角` : '单图'}
                          </span>
                          <span className="px-2 py-0.5 rounded-full text-[10.5px] bg-[var(--info-soft)] text-[var(--info)]">
                            {m.source_material ? '贴图' : '白模'}
                          </span>
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() =>
                              setModalSelection((prev) =>
                                checked ? prev.filter((id) => id !== m.id) : [...prev, m.id],
                              )
                            }
                            className="w-4 h-4 rounded accent-[var(--accent)] cursor-pointer"
                          />
                        </div>
                      </label>
                    );
                  })}
                </div>
              ))}
            </div>

            {/* Footer */}
            <div className="px-5 py-3.5 border-t border-[var(--border)] flex items-center justify-between">
              <button
                type="button"
                onClick={() => {
                  setModelModalOpen(false);
                  openKeyModal();
                }}
                className="text-xs text-[var(--ink-soft)] hover:text-[var(--ink)] cursor-pointer"
              >
                修改密钥
              </button>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setModelModalOpen(false)}
                  className="studio-btn py-1.5 px-3.5 text-xs"
                >
                  跳过
                </button>
                <button
                  type="button"
                  onClick={handleConfirmModelSelection}
                  className="studio-btn studio-btn-contrast py-1.5 px-4 text-xs"
                >
                  添加所选模型
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
