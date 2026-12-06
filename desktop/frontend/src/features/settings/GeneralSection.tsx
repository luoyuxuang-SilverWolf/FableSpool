import { Info } from 'lucide-react';
import { usePreferencesStore } from '@/stores/preferences';
import { useLayoutStore } from '@/stores/layout';
import { Switch } from '@/components/ui/Switch';

// Exact 1:1 grouped switch-row layout matching Reference Image #6
export function GeneralSection() {
  const prefs = usePreferencesStore();
  const setSettingsSection = useLayoutStore((s) => s.setSettingsSection);

  return (
    <div className="space-y-5">
      {/* Group 1: Language */}
      <section className="settings-group-card">
        <div className="settings-group-title">语言</div>
        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">界面语言</span>
          <select
            value="zh-CN"
            onChange={() => {}}
            className="studio-select w-44 py-1.5 text-xs"
          >
            <option value="zh-CN">🇨🇳 简体中文</option>
          </select>
        </div>
      </section>

      {/* Group 2: Workbench & Interaction */}
      <section className="settings-group-card">
        <div className="settings-group-title">工作台与交互</div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">启动任务后自动切换至实时日志面板</span>
          <Switch
            checked={prefs.autoSwitchLiveTab}
            onChange={(v) => prefs.setPreference('autoSwitchLiveTab', v)}
          />
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">实时引擎日志自动跟随底部滚动</span>
          <Switch
            checked={prefs.followLog}
            onChange={(v) => prefs.setPreference('followLog', v)}
          />
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">3D 视窗默认显示 Bambu Lab A1 (256³ mm) 热床网格</span>
          <Switch
            checked={prefs.showA1Plate}
            onChange={(v) => prefs.setPreference('showA1Plate', v)}
          />
        </div>
      </section>

      {/* Group 3: Local Services & IPC */}
      <section className="settings-group-card">
        <div className="settings-group-title">本地服务与连接</div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">引擎通信模式</span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setSettingsSection('tools')}
              className="studio-btn py-1.5 px-3 text-xs"
            >
              检测环境
            </button>
            <span className="px-3 py-1.5 rounded-[9px] bg-[var(--surface-2)] text-xs text-[var(--ink-soft)] border border-[var(--border)]">
              原生 Stdio IPC
            </span>
          </div>
        </div>

        <div className="settings-row">
          <span className="inline-flex items-center gap-1.5 text-[13.5px] text-[var(--ink)]">
            允许自动连接本机回环服务 (Ollama / ComfyUI)
            <span title="仅监听 127.0.0.1 本机端口，不暴露局域网" className="text-[var(--muted)]">
              <Info className="w-3.5 h-3.5" />
            </span>
          </span>
          <span className="text-xs text-[var(--muted)]">按任务启动</span>
        </div>
      </section>

      {/* Group 4: Runtime & Performance */}
      <section className="settings-group-card">
        <div className="settings-group-title">运行与性能</div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">3D 视窗优先使用高性能图形设备</span>
          <Switch
            checked={prefs.hardwareAccelerationHint}
            onChange={(v) => prefs.setPreference('hardwareAccelerationHint', v)}
          />
        </div>

        <div className="settings-row">
          <span className="text-[13.5px] text-[var(--ink)]">生产或修复期间防止 Windows 自动休眠</span>
          <Switch
            checked={prefs.keepAwakeDuringJob}
            onChange={(v) => prefs.setPreference('keepAwakeDuringJob', v)}
          />
        </div>
      </section>
    </div>
  );
}
