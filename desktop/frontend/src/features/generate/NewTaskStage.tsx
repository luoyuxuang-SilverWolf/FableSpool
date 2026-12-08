import { useState, type DragEvent } from 'react';
import { AlertCircle, Loader2, Plus, Trash2 } from 'lucide-react';
import {
  useGenerateDraftStore,
  validateReferenceImage,
  type CloudUrlSlot,
  type ReferenceSlot,
} from '@/stores/generateDraft';
import { useLayoutStore } from '@/stores/layout';
import { Switch } from '@/components/ui/Switch';
import { useSubmitGenerateTask } from './useSubmitGenerateTask';

const VIEW_SLOTS: Array<{ id: ReferenceSlot; label: string; hint: string; required?: boolean }> = [
  { id: 'front', label: '正面', hint: '选择正面参考图', required: true },
  { id: 'left', label: '左侧', hint: '可选' },
  { id: 'back', label: '背面', hint: '可选' },
  { id: 'right', label: '右侧', hint: '可选' },
];

const URL_SLOTS: Array<{ id: CloudUrlSlot; label: string }> = [
  { id: 'front', label: '正面 HTTPS 参考图地址' },
  { id: 'left', label: '左侧 HTTPS 参考图地址' },
  { id: 'back', label: '背面 HTTPS 参考图地址' },
  { id: 'right', label: '右侧 HTTPS 参考图地址' },
  { id: 'left_front', label: '左前 45° HTTPS 参考图地址' },
];

// Center Main Stage in New Task Mode — Exact layout match to 0.2 Reference Image #2
export function NewTaskStage({
  clearedNotice,
  onClearCase,
}: {
  clearedNotice: boolean;
  onClearCase: () => void;
}) {
  const draft = useGenerateDraftStore();
  const openSettings = useLayoutStore((s) => s.openSettings);

  const {
    submitting,
    submitError,
    submitSettings,
    setSubmitError,
    submitTask,
    showExtraViews,
    urlMode,
    cloudDisclosure,
    cloudConfirmed,
    cloudUnavailable,
    setCloudConfirmed,
  } = useSubmitGenerateTask();

  const [dragSlot, setDragSlot] = useState<ReferenceSlot | null>(null);

  const handleFileSelected = (slot: ReferenceSlot, file: File | undefined | null) => {
    if (!file) return;
    const err = validateReferenceImage(file);
    if (err) {
      setSubmitError(err);
      return;
    }
    setSubmitError(null);
    draft.setImage(slot, file);
  };

  const handleDrop = (slot: ReferenceSlot, e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setDragSlot(null);
    if (e.dataTransfer.files.length > 1) {
      setSubmitError('每个视角槽位一次只能拖入一张图片。');
      return;
    }
    handleFileSelected(slot, e.dataTransfer.files[0]);
  };

  const statusPrompt = (() => {
    if (draft.kind === 'figurine' && !draft.images.front) return '请添加正面参考图';
    if (!draft.title.trim()) return '请在右侧参数栏填写任务名称';
    if (!draft.description.trim()) return '请在右侧参数栏填写质量要求';
    if (draft.mode === 'cloud_api' && !cloudConfirmed) return '请确认云端外发内容与计费说明';
    return '可点击「开始任务」提交参数与参考图';
  })();

  const visibleSlots = VIEW_SLOTS.filter((s) => s.id === 'front' || showExtraViews);

  return (
    <div className="h-full flex flex-col overflow-hidden bg-[var(--bg)] select-none">
      {/* Top Sub-Header Bar — Matches "新建任务 [本地模式] ........ 清空案例" in Image #2 */}
      <div className="h-11 shrink-0 px-5 border-b border-[var(--border)] bg-[var(--surface-rail)] flex items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <h2 className="text-[15px] font-semibold text-[var(--ink)] truncate">
            {draft.title.trim() || '新建任务'}
          </h2>
          <span className="px-2.5 py-0.5 rounded-full text-[11.5px] bg-[var(--surface-2)] text-[var(--ink-soft)] border border-[var(--border)] shrink-0">
            {draft.mode === 'cloud_api' ? 'API 模式' : '本地模式'}
          </span>
        </div>

        <button
          type="button"
          onClick={() => {
            setSubmitError(null);
            onClearCase();
          }}
          className="text-[13px] text-[var(--ink-soft)] hover:text-[var(--ink)] px-2.5 py-1 rounded-lg hover:bg-[var(--surface-2)] transition-colors cursor-pointer"
        >
          清空案例
        </button>
      </div>

      {/* Center Reference Upload Workspace — Matches Center Card of Image #2 */}
      <div className="flex-1 min-h-0 overflow-y-auto p-4 flex flex-col">
        <div className="flex-1 rounded-[18px] bg-[var(--surface-0)] border border-[var(--border)] px-7 py-6 flex flex-col justify-center">
          <div className="max-w-3xl w-full mx-auto space-y-5">
            <div>
              <h3 className="text-[20px] font-semibold tracking-tight text-[var(--ink)]">添加参考图</h3>
              <p className="mt-1 text-[13px] text-[var(--muted)]">
                {draft.kind === 'dimension'
                  ? '参数尺寸件参考图可选；也可直接在右侧填写长宽高与通孔参数生成。PNG 或 JPEG，每张最大 5 MiB。'
                  : '将图片拖到对应视角，或点击选择。PNG 或 JPEG，每张最大 5 MiB。'}
              </p>
            </div>

            {submitError && (
              <div role="alert" className="rounded-[12px] bg-[var(--danger-soft)] border border-[var(--danger)]/35 px-3.5 py-2.5 flex flex-wrap items-center gap-2 text-xs text-[var(--danger)]">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{submitError}</span>
                {submitSettings && (
                  <button type="button" className="studio-btn px-2 py-1 text-xs" onClick={() => openSettings(submitSettings)}>
                    {submitSettings === 'local' ? '打开本地模型' : '打开内置工具'}
                  </button>
                )}
              </div>
            )}

            {/* Large 2x2 (or Single) Reference View Cards */}
            <div className={`grid gap-3.5 ${visibleSlots.length > 1 ? 'grid-cols-2' : 'grid-cols-1 max-w-md'}`}>
              {visibleSlots.map((slot) => {
                const entry = draft.images[slot.id];
                const isOver = dragSlot === slot.id;
                return (
                  <div key={slot.id} className="relative group">
                    <label
                      onDragOver={(e) => {
                        e.preventDefault();
                        setDragSlot(slot.id);
                      }}
                      onDragLeave={() => setDragSlot(null)}
                      onDrop={(e) => handleDrop(slot.id, e)}
                      className={`relative flex flex-col justify-between rounded-[16px] p-4 min-h-[164px] border transition-all cursor-pointer overflow-hidden ${
                        isOver
                          ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                          : entry
                          ? 'border-[var(--border-strong)] bg-[var(--surface-1)] hover:border-[var(--muted)]'
                          : 'border-dashed border-[var(--border-strong)] bg-[var(--surface-1)] hover:border-[var(--muted)] hover:bg-[var(--surface-2)]/45'
                      }`}
                    >
                      <input
                        type="file"
                        accept="image/png,image/jpeg"
                        className="sr-only"
                        onChange={(e) => {
                          handleFileSelected(slot.id, e.target.files?.[0]);
                          e.target.value = '';
                        }}
                      />

                      {entry ? (
                        <div className="flex-1 flex items-center justify-center py-1">
                          <img
                            src={entry.previewUrl}
                            alt={slot.label}
                            className="max-h-[116px] max-w-full object-contain rounded-lg"
                          />
                        </div>
                      ) : (
                        <div className="flex-1 flex items-center justify-center">
                          <span className="w-10 h-10 rounded-full bg-[var(--surface-2)] border border-[var(--border-strong)] flex items-center justify-center text-[var(--ink-soft)] group-hover:scale-105 group-hover:text-[var(--ink)] transition-transform">
                            <Plus className="w-4 h-4" />
                          </span>
                        </div>
                      )}

                      <div className="pt-2">
                        <div className="text-[13.5px] font-semibold text-[var(--ink)]">
                          {slot.label}
                        </div>
                        <div className="text-xs text-[var(--muted)] truncate mt-0.5">
                          {entry
                            ? `${entry.name} · ${(entry.size / 1024).toFixed(0)} KB`
                            : slot.required && draft.kind === 'figurine'
                            ? slot.hint
                            : '可选'}
                        </div>
                      </div>
                    </label>

                    {entry && (
                      <button
                        type="button"
                        onClick={() => draft.removeImage(slot.id)}
                        className="absolute top-3 right-3 p-1.5 rounded-lg bg-black/70 text-white opacity-0 group-hover:opacity-100 transition-opacity cursor-pointer"
                        title={`移除${slot.label}参考图`}
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                );
              })}
            </div>

            {/* Cloud HTTPS View URLs when urlMode is active */}
            {urlMode && (
              <div className="rounded-[14px] bg-[var(--surface-1)] border border-[var(--border)] p-4 space-y-2">
                <div className="text-xs font-semibold text-[var(--ink)]">
                  云端多视角 HTTPS 图片地址
                </div>
                <div className="grid grid-cols-2 gap-2">
                  {URL_SLOTS.filter((s) =>
                    (urlMode !== 'sides' || s.id !== 'front') && (urlMode === 'required' || s.id !== 'left_front'),
                  ).map((slot) => (
                    <input
                      key={slot.id}
                      type="url"
                      value={draft.cloudUrls[slot.id]}
                      onChange={(e) => draft.setCloudUrl(slot.id, e.target.value)}
                      placeholder={slot.label}
                      className="studio-input py-1.5 text-xs"
                    />
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Bottom Action Dock — Exact match to Bottom Card of Image #2 */}
      <div className="shrink-0 px-4 pb-4">
        <div className="rounded-[16px] bg-[var(--surface-1)] border border-[var(--border)] px-5 py-3.5 flex items-center justify-between gap-4">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="text-[13px] font-medium text-[var(--ink-soft)] truncate">{statusPrompt}</div>
            {draft.mode === 'cloud_api' ? (
              <div className="flex items-center gap-3 pt-0.5">
                <Switch
                  checked={cloudConfirmed}
                  disabled={Boolean(cloudUnavailable)}
                  onChange={setCloudConfirmed}
                  label="确认云端外发内容与计费"
                />
                <span className="text-xs text-[var(--muted)] leading-relaxed">
                  {cloudDisclosure}
                </span>
              </div>
            ) : clearedNotice ? (
              <div className="text-xs text-[var(--accent)] font-medium">案例已清空。</div>
            ) : (
              <div className="text-xs text-[var(--muted)]">
                右侧填写任务名称、质量要求与目标尺寸后即可开始生产。
              </div>
            )}
          </div>

          <div className="flex flex-col items-stretch gap-2 shrink-0 w-[164px]">
            <button
              type="button"
              onClick={() => openSettings('tools')}
              className="studio-btn w-full py-1.5 rounded-full text-xs"
            >
              运行环境 · 查看诊断
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={submitTask}
              className="studio-btn studio-btn-contrast w-full py-2 rounded-full text-[13px] font-semibold"
            >
              {submitting ? <Loader2 className="w-4 h-4 animate-spin" /> : null}
              <span>{submitting ? '正在提交...' : '开始任务'}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
