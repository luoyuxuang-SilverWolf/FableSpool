import { useState } from 'react';
import {
  Archive,
  Box,
  Cloud,
  Database,
  Download,
  FileBox,
  FileText,
  Palette,
  Search,
  SlidersHorizontal,
  Wrench,
  X,
} from 'lucide-react';
import { useLayoutStore, type SettingsSection } from '@/stores/layout';
import { CloudProvidersSection } from './CloudProvidersSection';
import { DefaultModelsSection } from './DefaultModelsSection';
import { LocalModelsSection } from './LocalModelsSection';
import { EnvironmentSection } from './EnvironmentSection';
import { GeneralSection } from './GeneralSection';
import { AppearanceSection } from './AppearanceSection';
import { StorageMigrationSection } from './StorageMigrationSection';
import { ArchiveSection } from './ArchiveSection';
import { UpdatesSection } from './UpdatesSection';
import { ActivityLogSection } from './ActivityLogSection';

interface NavEntry {
  id: SettingsSection;
  label: string;
  group?: string;
  keywords: string;
  icon: typeof Cloud;
}

const NAV_GROUPS: Array<{ title?: string; items: NavEntry[] }> = [
  {
    items: [
      {
        id: 'providers',
        label: '模型服务',
        keywords: '模型服务 云端 api key tokenhub 百炼 dashscope tripo meshy fal 混元',
        icon: Cloud,
      },
      {
        id: 'defaults',
        label: '默认模型',
        keywords: '默认模型 规划 几何 手办 云端 本地',
        icon: Box,
      },
      {
        id: 'local',
        label: '本地模型',
        keywords: '本地模型 权重 下载 hunyuan triposr huggingface 魔搭',
        icon: FileBox,
      },
    ],
  },
  {
    title: '工具',
    items: [
      {
        id: 'tools',
        label: '内置工具',
        keywords: '内置工具 运行环境 ollama comfyui blender freecad 诊断 端口',
        icon: Wrench,
      },
    ],
  },
  {
    title: '偏好',
    items: [
      {
        id: 'general',
        label: '通用',
        keywords: '通用 语言 视窗 热床 日志 自动 唤醒 性能',
        icon: SlidersHorizontal,
      },
      {
        id: 'appearance',
        label: '外观',
        keywords: '外观 主题 浅色 深色 系统 主题颜色 缩放 列表位置',
        icon: Palette,
      },
      {
        id: 'updates',
        label: '关于与更新',
        keywords: '更新 版本 下载 安装 GitHub 发布',
        icon: Download,
      },
    ],
  },
  {
    title: '数据',
    items: [
      {
        id: 'data',
        label: '数据',
        keywords: '数据 存储 导出目录 迁移 备份 空间 回滚',
        icon: Database,
      },
      {
        id: 'archive',
        label: '归档',
        keywords: '归档 保存记录 历史密钥 旧任务 导入 打印记录',
        icon: Archive,
      },
      {
        id: 'logs',
        label: '操作日志',
        keywords: '离线日志 诊断 排查 导出 ZIP',
        icon: FileText,
      },
    ],
  },
];

export function SettingsStudio() {
  const section = useLayoutStore((s) => s.settingsSection);
  const setSection = useLayoutStore((s) => s.setSettingsSection);
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState('');

  const q = query.trim().toLowerCase();

  return (
    <div className="flex-1 flex overflow-hidden bg-[var(--bg)]">
      {/* Left Settings Rail — Exact 216px layout matching Reference Images #1-#10 */}
      <aside className="w-[216px] shrink-0 bg-[var(--surface-rail)] border-r border-[var(--border)] flex flex-col select-none">
        <div className="px-4 pt-4 pb-2">
          {searchOpen ? (
            <div className="relative flex items-center">
              <Search className="w-3.5 h-3.5 text-[var(--muted)] absolute left-2.5 pointer-events-none" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜索设置..."
                autoFocus
                className="studio-input pl-8 pr-7 py-1.5 text-xs rounded-lg"
              />
              <button
                type="button"
                onClick={() => {
                  setQuery('');
                  setSearchOpen(false);
                }}
                className="absolute right-2 text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          ) : (
            <div className="flex items-center justify-between">
              <span className="text-[14px] font-semibold text-[var(--ink)]">设置</span>
              <button
                type="button"
                onClick={() => setSearchOpen(true)}
                className="w-7 h-7 flex items-center justify-center rounded-lg text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] transition-colors cursor-pointer"
                title="搜索设置项"
              >
                <Search className="w-4 h-4" />
              </button>
            </div>
          )}
        </div>

        <nav className="flex-1 overflow-y-auto px-2.5 pb-4 space-y-4">
          {NAV_GROUPS.map((group, gIdx) => {
            const items = q
              ? group.items.filter(
                  (it) => it.label.toLowerCase().includes(q) || it.keywords.toLowerCase().includes(q),
                )
              : group.items;
            if (items.length === 0) return null;

            return (
              <div key={gIdx} className="space-y-0.5">
                {group.title && (
                  <div className="px-2.5 pt-1 pb-1 text-[11.5px] font-medium text-[var(--muted)]">
                    {group.title}
                  </div>
                )}
                {items.map((item) => {
                  const Icon = item.icon;
                  const active = section === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setSection(item.id)}
                      className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-[10px] text-[13px] transition-colors cursor-pointer ${
                        active
                          ? 'bg-[var(--surface-2)] text-[var(--ink)] font-medium'
                          : 'text-[var(--ink-soft)] hover:bg-[var(--surface-2)]/60 hover:text-[var(--ink)]'
                      }`}
                    >
                      <Icon className="w-4 h-4 shrink-0 opacity-85" />
                      <span className="truncate">{item.label}</span>
                    </button>
                  );
                })}
              </div>
            );
          })}
        </nav>
      </aside>

      {/* Main Content Stage */}
      {section === 'providers' ? (
        <main className="flex-1 min-w-0 flex overflow-hidden bg-[var(--bg)]">
          <CloudProvidersSection />
        </main>
      ) : (
        <main className="flex-1 min-w-0 overflow-y-auto bg-[var(--bg)] px-8 py-6">
          <div className="max-w-4xl">
            {section === 'defaults' && <DefaultModelsSection />}
            {section === 'local' && <LocalModelsSection />}
            {section === 'tools' && <EnvironmentSection />}
            {section === 'general' && <GeneralSection />}
            {section === 'appearance' && <AppearanceSection />}
            {section === 'updates' && <UpdatesSection />}
            {section === 'data' && <StorageMigrationSection />}
            {section === 'archive' && <ArchiveSection />}
            {section === 'logs' && <ActivityLogSection />}
          </div>
        </main>
      )}
    </div>
  );
}
