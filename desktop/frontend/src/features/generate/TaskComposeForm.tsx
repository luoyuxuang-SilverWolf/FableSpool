import { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, SlidersHorizontal } from 'lucide-react';
import { useGenerateDraftStore } from '@/stores/generateDraft';
import { useLayoutStore } from '@/stores/layout';
import { useGenerationModels } from './generationModels';
import {
  ModelDropdown,
  type ModelCapabilityTag,
  type ModelDropdownOption,
} from '@/components/ui/ModelDropdown';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { Switch } from '@/components/ui/Switch';
import type { DeliveryMode, ExecutionMode, TaskKind } from '@/types/api';

// Right Inspector "参数" Column — Clean parameter-only layout matching 0.2 Reference Image #2
export function TaskComposeForm() {
  const { config, localModels, cloudModels, activeLocalModel, activeCloudModel } = useGenerationModels();
  const draft = useGenerateDraftStore();
  const selectedJobId = useLayoutStore((s) => s.selectedJobId);
  const setSelectedJobId = useLayoutStore((s) => s.setSelectedJobId);
  const openSettings = useLayoutStore((s) => s.openSettings);

  const [envelopeOpen, setEnvelopeOpen] = useState(false);

  const cloudProviders = config?.cloud_catalog?.providers ?? {};

  const localDropdownOptions = useMemo<ModelDropdownOption[]>(() => {
    return localModels.map((m) => {
      const tags: ModelCapabilityTag[] = [];
      if ((m.max_views ?? 1) > 1) tags.push('multi');
      else tags.push('single');
      tags.push('clay');
      if (m.precision_supported) tags.push('precision');
      if (m.installed) tags.push('ready');
      return {
        id: m.id,
        label: m.label,
        providerLabel: m.installed ? '已安装' : '本地',
        group: '本地几何引擎',
        brand: m.id.includes('tripo') ? 'local' : 'hunyuan',
        tags,
      };
    });
  }, [localModels]);

  const cloudDropdownOptions = useMemo<ModelDropdownOption[]>(() => {
    return cloudModels.map((m) => {
      const pName = cloudProviders[m.provider]?.label ?? m.provider;
      const tags: ModelCapabilityTag[] = [];
      if ((m.max_views ?? 1) > 1) tags.push('multi');
      else tags.push('single');
      if (m.source_material) tags.push('textured');
      else tags.push('clay');
      if (m.configured) tags.push('ready');
      return {
        id: m.id,
        label: m.label,
        providerLabel: pName,
        group: pName,
        brand: m.id,
        subtitle: m.cost,
        tags,
      };
    });
  }, [cloudModels, cloudProviders]);

  const maxViews =
    draft.mode === 'local'
      ? activeLocalModel?.max_views ?? 4
      : activeCloudModel?.max_views ?? 4;

  const showCloudDelivery = draft.mode === 'cloud_api' && draft.kind === 'figurine';
  const supportsOriginalMaterial = Boolean(activeCloudModel?.source_material);

  return (
    <div className="h-full overflow-y-auto p-4 space-y-4 select-none">
      {/* Helpful jump back to Reference Upload stage if a historical job is currently displayed in center */}
      {selectedJobId && (
        <div className="rounded-[12px] bg-[var(--accent-soft)] border border-[var(--accent-border)] px-3.5 py-2.5 flex items-center justify-between gap-2 text-xs">
          <span className="text-[var(--ink)]">中间正预览历史任务</span>
          <button
            type="button"
            onClick={() => setSelectedJobId(null)}
            className="font-semibold text-[var(--accent)] hover:underline cursor-pointer shrink-0"
          >
            切回添加参考图 →
          </button>
        </div>
      )}

      {/* 1. Execution Mode */}
      <div className="space-y-1.5">
        <label className="block text-xs font-medium text-[var(--ink-soft)]">执行模式</label>
        <SegmentedControl<ExecutionMode>
          fullWidth
          size="md"
          value={draft.mode}
          onChange={(v) => draft.setField('mode', v)}
          options={[
            { value: 'local', label: '本地模式' },
            { value: 'cloud_api', label: 'API 模式' },
          ]}
        />
      </div>

      {/* 2. Task Name & Task Kind (2-column row matching Image #2) */}
      <div className="grid grid-cols-2 gap-2.5">
        <div className="space-y-1.5">
          <label className="block text-xs font-medium text-[var(--ink-soft)]">任务名称</label>
          <input
            type="text"
            value={draft.title}
            onChange={(e) => draft.setField('title', e.target.value)}
            placeholder={draft.kind === 'dimension' ? '例如：法兰支架' : '例如：yl05'}
            maxLength={100}
            className="studio-input py-2 text-xs"
          />
        </div>

        <div className="space-y-1.5">
          <label className="block text-xs font-medium text-[var(--ink-soft)]">任务类型</label>
          <select
            value={draft.kind}
            onChange={(e) => draft.setField('kind', e.target.value as TaskKind)}
            className="studio-select py-2 text-xs"
          >
            <option value="figurine">角色手办</option>
            <option value="dimension">参数尺寸件</option>
          </select>
        </div>
      </div>

      {/* 3. Model Selector & Precision / Delivery */}
      {draft.kind === 'figurine' && draft.mode === 'local' && (
        <div className="space-y-3">
          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-[var(--ink-soft)]">本地几何模型</label>
            <div className="flex items-center gap-1.5">
              <ModelDropdown
                value={activeLocalModel?.id ?? ''}
                onChange={(id) => draft.setField('localModel', id)}
                options={localDropdownOptions}
                placeholder="请选择本地模型"
                footerLabel="下载与管理本地模型权重"
                onFooterAction={() => openSettings('local')}
                className="flex-1 min-w-0"
              />
              <button
                type="button"
                onClick={() => openSettings('local')}
                className="studio-btn w-9 h-9 p-0 rounded-[10px] shrink-0"
                title="管理本地模型权重"
              >
                <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--ink-soft)]" />
              </button>
            </div>
            <p className="text-[11.5px] text-[var(--muted)]">
              {maxViews > 1 ? `最多四张参考图` : '单张正面参考图'}
            </p>
          </div>

          <p className="text-[11.5px] text-[var(--muted)] leading-relaxed">
            高精度 · 3D 打印 / 通用。流程会比较三个候选模型，请让各张参考图保持同一姿态。
          </p>
        </div>
      )}

      {draft.kind === 'figurine' && draft.mode === 'cloud_api' && (
        <div className="space-y-3">
          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-[var(--ink-soft)]">API 几何模型</label>
            <div className="flex items-center gap-1.5">
              <ModelDropdown
                value={activeCloudModel?.id ?? ''}
                onChange={(id) => draft.setField('cloudModel', id)}
                options={cloudDropdownOptions}
                placeholder="请选择云端模型"
                footerLabel="配置云端模型服务与 API 密钥"
                onFooterAction={() => openSettings('providers')}
                className="flex-1 min-w-0"
              />
              <button
                type="button"
                onClick={() => openSettings('providers')}
                className="studio-btn w-9 h-9 p-0 rounded-[10px] shrink-0"
                title="配置云端模型服务"
              >
                <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--ink-soft)]" />
              </button>
            </div>
            <p className="text-[11.5px] text-[var(--muted)]">
              {maxViews > 1 ? `支持最多 ${maxViews} 张参考图` : '单张正面参考图'}
              {activeCloudModel?.cost ? ` · ${activeCloudModel.cost}` : ''}
            </p>
          </div>

          {showCloudDelivery && (
            <div className="space-y-2.5">
              <div className="grid grid-cols-2 gap-2.5">
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium text-[var(--ink-soft)]">交付用途</label>
                  <select
                    value={draft.delivery}
                    onChange={(e) => draft.setField('delivery', e.target.value as DeliveryMode)}
                    className="studio-select py-2 text-xs"
                  >
                    <option value="print">3D 打印模型</option>
                    <option value="digital">数字资产 (GLB)</option>
                  </select>
                </div>

                {draft.delivery === 'digital' && (
                  <div className="space-y-1.5">
                    <label className="block text-xs font-medium text-[var(--ink-soft)]">贴图策略</label>
                    <select
                      value={draft.materialMode}
                      onChange={(e) =>
                        draft.setField('materialMode', e.target.value as 'geometry' | 'original' | 'reference')
                      }
                      className="studio-select py-2 text-xs"
                    >
                      <option value="geometry">仅几何</option>
                      <option value="reference">参考图贴图</option>
                      {supportsOriginalMaterial && <option value="original">云端原贴图</option>}
                    </select>
                  </div>
                )}
              </div>

              {draft.delivery === 'digital' && (
                <div className="flex items-center justify-between pt-1">
                  <span className="text-xs text-[var(--ink-soft)]">自动添加骨骼绑定 (Rig)</span>
                  <Switch
                    checked={draft.bindRig}
                    onChange={(v) => draft.setField('bindRig', v)}
                  />
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* 4. Quality Requirements */}
      <div className="space-y-1.5">
        <label className="block text-xs font-medium text-[var(--ink-soft)]">质量要求</label>
        <textarea
          rows={3}
          value={draft.description}
          onChange={(e) => draft.setField('description', e.target.value)}
          placeholder="例如：模型闭合，保留正面服饰细节..."
          maxLength={3000}
          className="studio-textarea resize-none text-xs leading-relaxed"
        />
      </div>

      {/* 5. Model Dimensions (Matches "模型尺寸: 高度 mm / 尺寸公差 mm + ▶ 指定模型的长和宽" in Image #2) */}
      <div className="space-y-2.5 pt-1 border-t border-[var(--border)]">
        <div className="text-xs font-semibold text-[var(--ink)]">模型尺寸</div>

        <div className="grid grid-cols-2 gap-2.5">
          <div className="space-y-1.5">
            <label className="block text-xs text-[var(--muted)]">高度 mm</label>
            <input
              type="number"
              step="0.5"
              min="1"
              value={draft.heightMm}
              onChange={(e) => draft.setField('heightMm', e.target.value)}
              className="studio-input py-2 text-xs font-mono-num"
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs text-[var(--muted)]">尺寸公差 mm</label>
            <input
              type="number"
              step="0.05"
              min="0.01"
              value={draft.toleranceMm}
              onChange={(e) => draft.setField('toleranceMm', e.target.value)}
              className="studio-input py-2 text-xs font-mono-num"
            />
          </div>
        </div>

        {draft.kind === 'dimension' ? (
          <div className="grid grid-cols-2 gap-2.5 pt-1">
            <div className="space-y-1.5">
              <label className="block text-xs text-[var(--muted)]">长度 X mm</label>
              <input
                type="number"
                step="0.5"
                min="1"
                value={draft.lengthMm}
                onChange={(e) => draft.setField('lengthMm', e.target.value)}
                placeholder="必填"
                className="studio-input py-2 text-xs font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              <label className="block text-xs text-[var(--muted)]">宽度 Y mm</label>
              <input
                type="number"
                step="0.5"
                min="1"
                value={draft.widthMm}
                onChange={(e) => draft.setField('widthMm', e.target.value)}
                placeholder="必填"
                className="studio-input py-2 text-xs font-mono-num"
              />
            </div>
            <div className="col-span-2 space-y-1.5">
              <label className="block text-xs text-[var(--muted)]">中心通孔直径 mm (选填)</label>
              <input
                type="number"
                step="0.1"
                min="0.5"
                value={draft.holeMm}
                onChange={(e) => draft.setField('holeMm', e.target.value)}
                placeholder="无通孔留空"
                className="studio-input py-2 text-xs font-mono-num"
              />
            </div>
          </div>
        ) : (
          <div className="pt-1">
            <button
              type="button"
              onClick={() => setEnvelopeOpen((o) => !o)}
              className="inline-flex items-center gap-1 text-xs text-[var(--ink-soft)] hover:text-[var(--ink)] cursor-pointer"
            >
              {envelopeOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
              <span>指定模型的长和宽</span>
            </button>

            {envelopeOpen && (
              <div className="grid grid-cols-2 gap-2.5 mt-2.5">
                <div className="space-y-1">
                  <label className="block text-[11px] text-[var(--muted)]">长度 X mm (选填)</label>
                  <input
                    type="number"
                    step="0.5"
                    min="1"
                    value={draft.lengthMm}
                    onChange={(e) => draft.setField('lengthMm', e.target.value)}
                    placeholder="随比例缩放"
                    className="studio-input py-1.5 text-xs font-mono-num"
                  />
                </div>
                <div className="space-y-1">
                  <label className="block text-[11px] text-[var(--muted)]">宽度 Y mm (选填)</label>
                  <input
                    type="number"
                    step="0.5"
                    min="1"
                    value={draft.widthMm}
                    onChange={(e) => draft.setField('widthMm', e.target.value)}
                    placeholder="随比例缩放"
                    className="studio-input py-1.5 text-xs font-mono-num"
                  />
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
