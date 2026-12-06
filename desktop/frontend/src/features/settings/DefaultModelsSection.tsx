import { useMemo } from 'react';
import {
  Box,
  Cpu,
  HelpCircle,
  MessageSquare,
  Rocket,
  SlidersHorizontal,
} from 'lucide-react';
import { useAppConfig } from '@/api/queries';
import { useLayoutStore } from '@/stores/layout';
import { usePreferencesStore } from '@/stores/preferences';
import {
  ModelDropdown,
  type ModelCapabilityTag,
  type ModelDropdownOption,
} from '@/components/ui/ModelDropdown';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import type { ExecutionMode, TaskKind } from '@/types/api';
import { cloudModelEnabled } from '@/features/generate/generationModels';

// Exact 1:1 row + pill dropdown + companion settings button layout matching Reference Image #1
export function DefaultModelsSection() {
  const { data: config } = useAppConfig();
  const prefs = usePreferencesStore();
  const setSettingsSection = useLayoutStore((s) => s.setSettingsSection);

  const cloudOptions = useMemo<ModelDropdownOption[]>(() => {
    const models = config?.cloud_catalog?.models ?? [];
    const providers = config?.cloud_catalog?.providers ?? {};
    return models.filter((model) => cloudModelEnabled(model, prefs.enabledProviders)).map((m) => {
      const pName = providers[m.provider]?.label ?? m.provider;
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
  }, [config, prefs.enabledProviders]);

  const localOptions = useMemo<ModelDropdownOption[]>(() => {
    const models = config?.local?.models ?? [];
    return models.map((m) => {
      const tags: ModelCapabilityTag[] = [];
      if ((m.max_views ?? 1) > 1) tags.push('multi');
      else tags.push('single');
      tags.push('clay');
      if (m.precision_supported) tags.push('precision');
      if (m.installed) tags.push('ready');
      return {
        id: m.id,
        label: m.label,
        providerLabel: '本地引擎',
        group: '本机几何生成引擎',
        brand: m.id.includes('tripo') ? 'local' : 'hunyuan',
        tags,
      };
    });
  }, [config]);

  const cloudPlanningModel = config?.cloud_api?.planning ?? 'qwen3.7-plus';
  const localPlanningModel = config?.local?.planning ?? 'qwen2.5:3b';

  const cloudPlanningOptions: ModelDropdownOption[] = [
    {
      id: cloudPlanningModel,
      label: `DashScope: ${cloudPlanningModel}`,
      providerLabel: '千问百炼',
      group: '阿里云百炼 (DashScope)',
      brand: 'dashscope',
      tags: ['precision', ...(config?.cloud_api?.configured ? (['ready'] as const) : [])],
    },
  ];

  const localPlanningOptions: ModelDropdownOption[] = [
    {
      id: localPlanningModel,
      label: `Ollama: ${localPlanningModel}`,
      providerLabel: 'Ollama',
      group: '本机规划服务',
      brand: 'ollama',
      tags: ['ready'],
    },
  ];

  return (
    <div className="space-y-5">
      {/* Main Default Models Card — Exact match to Reference Image #1 */}
      <section className="settings-group-card">
        <div className="settings-group-title">默认模型</div>

        {/* Row 1: Cloud 3D Generation Model */}
        <div className="settings-row">
          <div className="flex items-center gap-2 text-[13.5px] text-[var(--ink)]">
            <Box className="w-4 h-4 text-[var(--ink-soft)]" />
            <span>云端 3D 生成模型</span>
            <span
              title="新建云端 API 手办任务时默认选用的 3D 几何/贴图生成模型"
              className="text-[var(--muted)] cursor-help"
            >
              <HelpCircle className="w-3.5 h-3.5" />
            </span>
          </div>

          <div className="flex items-center gap-2">
            <ModelDropdown
              value={prefs.defaultCloudModel}
              onChange={(id) => prefs.setPreference('defaultCloudModel', id)}
              options={cloudOptions}
              placeholder="请选择模型"
              allowEmptyLabel="自动推荐默认模型"
              footerLabel="配置云端模型服务与密钥"
              onFooterAction={() => setSettingsSection('providers')}
              className="w-[316px]"
            />
            <button
              type="button"
              onClick={() => setSettingsSection('providers')}
              className="studio-btn w-9 h-9 p-0 rounded-[10px]"
              title="管理云端模型服务"
            >
              <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--ink-soft)]" />
            </button>
          </div>
        </div>

        {/* Row 2: Local 3D Geometry Model */}
        <div className="settings-row">
          <div className="flex items-center gap-2 text-[13.5px] text-[var(--ink)]">
            <Rocket className="w-4 h-4 text-[var(--ink-soft)]" />
            <span>本地几何生成模型</span>
            <span
              title="新建本地离线手办任务时默认选用的本机 GPU 3D 模型"
              className="text-[var(--muted)] cursor-help"
            >
              <HelpCircle className="w-3.5 h-3.5" />
            </span>
          </div>

          <div className="flex items-center gap-2">
            <ModelDropdown
              value={prefs.defaultLocalModel}
              onChange={(id) => prefs.setPreference('defaultLocalModel', id)}
              options={localOptions}
              placeholder="请选择模型"
              allowEmptyLabel="自动推荐本地模型"
              footerLabel="下载与管理本地模型权重"
              onFooterAction={() => setSettingsSection('local')}
              className="w-[316px]"
            />
            <button
              type="button"
              onClick={() => setSettingsSection('local')}
              className="studio-btn w-9 h-9 p-0 rounded-[10px]"
              title="管理本地模型权重"
            >
              <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--ink-soft)]" />
            </button>
          </div>
        </div>

        {/* Row 3: Cloud Planning Assistant Model */}
        <div className="settings-row">
          <div className="flex items-center gap-2 text-[13.5px] text-[var(--ink)]">
            <MessageSquare className="w-4 h-4 text-[var(--ink-soft)]" />
            <span>云端任务规划模型</span>
            <span
              title="负责解析质量要求、尺寸件参数与生成配方的云端大模型"
              className="text-[var(--muted)] cursor-help"
            >
              <HelpCircle className="w-3.5 h-3.5" />
            </span>
          </div>

          <div className="flex items-center gap-2">
            <ModelDropdown
              value={cloudPlanningModel}
              onChange={() => {}}
              options={cloudPlanningOptions}
              footerLabel="前往千问百炼修改规划模型名"
              onFooterAction={() => setSettingsSection('providers')}
              className="w-[316px]"
            />
            <button
              type="button"
              onClick={() => setSettingsSection('providers')}
              className="studio-btn w-9 h-9 p-0 rounded-[10px]"
              title="配置百炼规划模型"
            >
              <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--ink-soft)]" />
            </button>
          </div>
        </div>

        {/* Row 4: Local Offline Planning Model */}
        <div className="settings-row">
          <div className="flex items-center gap-2 text-[13.5px] text-[var(--ink)]">
            <Cpu className="w-4 h-4 text-[var(--ink-soft)]" />
            <span>本地离线规划模型</span>
            <span
              title="由本机 Ollama 提供的断网可用任务规划模型"
              className="text-[var(--muted)] cursor-help"
            >
              <HelpCircle className="w-3.5 h-3.5" />
            </span>
          </div>

          <div className="flex items-center gap-2">
            <ModelDropdown
              value={localPlanningModel}
              onChange={() => {}}
              options={localPlanningOptions}
              footerLabel="检测本机 Ollama 运行环境"
              onFooterAction={() => setSettingsSection('tools')}
              className="w-[360px]"
            />
          </div>
        </div>
      </section>

      {/* Secondary Card: Default Task Mode & Kind */}
      <section className="settings-group-card">
        <div className="settings-group-title">新建任务默认选项</div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">默认推理通道</span>
          <SegmentedControl<ExecutionMode>
            value={prefs.defaultMode}
            onChange={(v) => prefs.setPreference('defaultMode', v)}
            options={[
              { value: 'local', label: '本地引擎' },
              { value: 'cloud_api', label: '云端 API' },
            ]}
          />
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">默认任务类型</span>
          <SegmentedControl<TaskKind>
            value={prefs.defaultKind}
            onChange={(v) => prefs.setPreference('defaultKind', v)}
            options={[
              { value: 'figurine', label: '角色手办' },
              { value: 'dimension', label: '参数尺寸件' },
            ]}
          />
        </div>
      </section>
    </div>
  );
}
