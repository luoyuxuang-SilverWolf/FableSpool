const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');

function loadModule(name, modules = {}) {
  const filename = path.join(__dirname, '..', 'src', name);
  const source = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const jsx = (type, props) => ({ type, props });
  const mockModules = {
    react: { useState: (value) => [value, () => {}], useEffect: () => {} },
    'react/jsx-runtime': { jsx, jsxs: jsx },
    'lucide-react': {},
    ...modules,
  };
  const exports = {};
  new Function('exports', 'require', source)(exports, (key) => mockModules[key] ?? {});
  return exports;
}

function elements(node) {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (node && typeof node === 'object' && node.props) return [node, ...elements(node.props.children)];
  return [];
}

function renderedText(node) {
  if (Array.isArray(node)) return node.map(renderedText).join('');
  if (node && typeof node === 'object' && node.props) return renderedText(node.props.children);
  return typeof node === 'string' || typeof node === 'number' ? String(node) : '';
}

test('size-part form sends numbers and planner consent without a geometry model', async () => {
  const draft = { title: 'Part', description: 'Keep bore', mode: 'local', kind: 'dimension', heightMm: '100',
    lengthMm: '80', widthMm: '60', holeMm: '', toleranceMm: '.1', images: {}, cloudUrls: {},
    setField(key, value) { this[key] = value; } };
  const draftStore = Object.assign(() => draft, { getState: () => draft });
  const preferences = { enabledProviders: {}, providerPreferenceRevision: 0 };
  const noop = () => {};
  const submits = [];
  const { useSubmitGenerateTask } = loadModule('features/generate/useSubmitGenerateTask.ts', {
    './generationModels': { useGenerationModels: () => ({
      config: { cloud_settings_revision: 'snapshot', cloud_catalog: { providers: { dashscope: { configured: true } } } },
      activeLocalModel: { id: 'hunyuan3d-turbo' }, activeCloudModel: { id: 'hy-3d-3.6', provider: 'tokenhub' },
    }) },
    '@/stores/generateDraft': { useGenerateDraftStore: draftStore },
    '@/stores/preferences': { usePreferencesStore: Object.assign((select) => select(preferences), { getState: () => preferences }) },
    '@/stores/layout': { useLayoutStore: () => noop },
    '@/api/queries': { queryKeys: { jobDetail: (id) => [id] } },
    '@/api/tauri': { mutateJob: async (_route, body) => { submits.push(body); return { id: 'fixture' }; }, normalizeError: (error) => error },
    '@tanstack/react-query': { useQueryClient: () => ({ invalidateQueries: noop, setQueryData: noop }) },
  });
  await useSubmitGenerateTask().submitTask();
  assert.equal(submits[0].hole_mm, 0);
  assert.equal(submits[0].length_mm, 80);
  assert.equal(submits[0].local_model, undefined);
  draft.mode = 'cloud_api';
  await useSubmitGenerateTask().submitTask();
  assert.equal(submits.length, 1);
  useSubmitGenerateTask().setCloudConfirmed(true);
  await useSubmitGenerateTask().submitTask();
  assert.equal(submits[1].confirmed_planner, 'dashscope');
  assert.equal(submits[1].cloud_model, undefined);
  assert.equal(submits[1].confirmed_provider, undefined);
  draft.widthMm = '';
  await useSubmitGenerateTask().submitTask();
  assert.equal(submits.length, 2);
});

test('repair panel displays nested metrics and requires review before adopting', async () => {
  const requests = [];
  const confirmations = [];
  let accept = false;
  const noop = () => {};
  const layout = { confirm: async (options) => { confirmations.push(options); return accept; }, pushToast: noop };
  const { RepairReportPanel } = loadModule('features/repair/RepairReportPanel.tsx', {
    './repairReport': loadModule('features/repair/repairReport.ts'),
    '@/stores/layout': { useLayoutStore: (select) => select(layout) },
    '@/api/queries': { queryKeys: { repairDetail: (id) => [id], repairs: ['repairs'] } },
    '@/api/tauri': { workbenchRequest: async (route, body) => requests.push({ route, body }) },
    '@tanstack/react-query': { useQueryClient: () => ({ invalidateQueries: noop }) },
  });
  const report = { after: { dimensions_mm: [80, 60, 100] }, adoption: { blocking: [], review: ['需复核曲面偏差'], automatic: false } };
  const project = { id: 'repair', previous: ['previous'], versions: {
    candidate: { id: 'candidate', report }, adopted: { id: 'current', report, files: ['model.stl'] },
  } };
  const panel = () => RepairReportPanel({ project, activeRole: 'candidate', onRoleChange: noop });
  assert.ok(renderedText(panel()).includes('80.00 × 60.00 × 100.00 mm'));
  const button = (label) => elements(panel()).find((element) => element.type === 'button' && renderedText(element).includes(label));
  await button('采用此候选版').props.onClick();
  assert.deepEqual(requests, []);
  assert.equal(confirmations[0].message, '需复核曲面偏差');
  accept = true;
  await button('采用此候选版').props.onClick();
  assert.deepEqual(requests[0].body, { version: 'candidate', confirmed: true });
  await button('回退上一版').props.onClick();
  assert.deepEqual(requests[1].body, { version: 'current' });
  report.adoption.blocking.push('阻断项');
  assert.equal(button('采用此候选版').props.disabled, true);
  assert.equal(button('分件 STL ZIP'), undefined);
});

test('generation detail polls through active states and stops at the terminal state', () => {
  const { useJobDetail, useJobLive } = loadModule('api/queries.ts', {
    '@tanstack/react-query': { useQuery: (config) => config },
    '@/api/tauri': { isTauriRuntime: () => true },
  });
  const state = (status) => ({ state: { data: { status } } });
  assert.equal(useJobDetail('job').refetchInterval(state('running')), 3000);
  assert.equal(useJobDetail('job').refetchInterval(state('completed')), false);
  assert.equal(useJobLive('job', true).refetchInterval(state('queued')), 1500);
  assert.equal(useJobLive('job', true).refetchInterval(state('blocked')), false);
});

test('planning card reconnects to the engine transfer and offers retry with diagnostics', async () => {
  let state = { model: 'qwen2.5:3b', service: 'ready', installed: false, phase: 'downloading', downloaded: 1024, total: 2048 };
  const actions = [];
  const noop = () => {};
  const { LocalModelsSection } = loadModule('features/settings/LocalModelsSection.tsx', {
    '@/api/queries': { useLocalModels: () => ({ data: { models: [] } }), usePlanningModel: () => ({ data: state, refetch: noop }),
      queryKeys: { planningModel: ['planning-model'] } },
    '@/api/tauri': { workbenchRequest: async (route, body) => { actions.push([route, body]); return state; } },
    '@/stores/layout': { useLayoutStore: () => noop },
    '@/stores/preferences': { usePreferencesStore: () => noop },
    '@/components/ui/DiagnosticActions': { DiagnosticActions: function DiagnosticActions() {} },
    '@tanstack/react-query': { useQueryClient: () => ({ setQueryData: noop }) },
  });
  const card = () => elements(LocalModelsSection()).find((element) => element.type?.name === 'PlanningModelCard').type();
  const progress = () => elements(card()).find((element) => element.type === 'progress');
  assert.equal(progress().props.value, 1024);
  state = { ...state, downloaded: 1700 };
  assert.equal(progress().props.value, 1700);
  state = { ...state, phase: 'failed', error: '模型仓库连接中断', diagnostic_id: 'a'.repeat(32) };
  assert.match(renderedText(card()), /模型仓库连接中断/);
  assert.equal(elements(card()).find((element) => element.type?.name === 'DiagnosticActions').props.caseId, 'a'.repeat(32));
  elements(card()).find((element) => element.type === 'button' && renderedText(element) === '重试下载').props.onClick();
  assert.deepEqual(actions, [['/api/local-models/planning', { action: 'download' }]]);
});

test('environment progress reconnects to a running download after leaving the tools page', async (t) => {
  const tick = () => new Promise((resolve) => setImmediate(resolve));
  const originalWindow = global.window;
  global.window = { setTimeout: () => 1, clearTimeout: () => {} };
  t.after(() => { global.window = originalWindow; });
  let effects = [];
  let progress = { tool: 'ollama', phase: 'downloading', downloaded: 25, total: 100 };
  let finishRepair;
  let requests = 0;
  const checked = { checks: [{ id: 'ollama', label: 'Ollama', repair_action: 'install_ollama' }] };
  const { createStore } = require('zustand/vanilla');
  const { EnvironmentSection } = loadModule('features/settings/EnvironmentSection.tsx', {
    react: { useEffect: (effect) => effects.push(effect) },
    zustand: { create: (initializer) => {
      const store = createStore(initializer);
      return Object.assign(() => store.getState(), store);
    } },
    '@tanstack/react-query': { useQueryClient: () => ({ invalidateQueries: async () => {} }) },
    '@/api/queries': { queryKeys: {} },
    '@/stores/layout': { useLayoutStore: () => () => {} },
    '@/stores/generateDraft': { useGenerateDraftStore: { getState: () => ({ mode: 'local', kind: 'dimension' }) } },
    '@/features/generate/generationModels': { useGenerationModels: () => ({ localModels: [], cloudModels: [] }) },
    '@/api/tauri': {
      isTauriRuntime: () => true,
      workbenchRequest: async (route) => {
        if (route === '/api/diagnostics/tool-install') {
          requests += 1;
          return progress;
        }
        if (route.startsWith('/api/diagnostics/repair?')) return await new Promise((resolve) => { finishRepair = resolve; });
        return checked;
      },
    },
  });

  const mount = () => {
    effects = [];
    const view = EnvironmentSection();
    const cleanups = effects.map((effect) => effect());
    return { view, unmount: () => cleanups.forEach((cleanup) => cleanup?.()) };
  };
  const first = mount();
  const configure = elements(first.view).find((element) => element.props['data-log-action'] === 'configure-tools');
  configure.props.onClick();
  await tick();
  assert.equal(typeof finishRepair, 'function');
  assert.ok(renderedText(EnvironmentSection()).includes('25%'));
  first.unmount();

  progress = { ...progress, downloaded: 80 };
  const returned = mount();
  await tick();
  assert.equal(requests, 2);
  assert.ok(renderedText(EnvironmentSection()).includes('80%'));
  assert.equal(elements(EnvironmentSection()).find((element) => element.props['data-log-action'] === 'configure-tools').props.disabled, true);
  finishRepair({ checks: [{ id: 'ollama', label: 'Ollama', status: 'ready' }] });
  await tick();
  returned.unmount();
});

test('activity preview follows new entries and holds the view when reading older logs', async (t) => {
  const tick = () => new Promise((resolve) => setImmediate(resolve));
  const originalWindow = global.window;
  let timer;
  global.window = { setTimeout: (next) => { timer = next; return 1; }, clearTimeout: () => {} };
  t.after(() => { global.window = originalWindow; });
  const initial = { key: 'file:0', time: '2026-12-07T12:00:00Z', event: 'desktop_started' };
  let response = [initial];
  const slots = [];
  let hookIndex = 0;
  let effects = [];
  let layoutEffects = [];
  const scroller = { scrollHeight: 400, clientHeight: 100, scrollTop: 0 };
  const { ActivityLogSection } = loadModule('features/settings/ActivityLogSection.tsx', {
    react: {
      useState: (initialValue) => {
        const index = hookIndex++;
        if (!(index in slots)) slots[index] = initialValue;
        return [slots[index], (value) => { slots[index] = value; }];
      },
      useRef: (initialValue) => {
        const index = hookIndex++;
        return slots[index] ??= { current: initialValue };
      },
      useEffect: (effect) => effects.push(effect),
      useLayoutEffect: (effect) => layoutEffects.push(effect),
    },
    '@/api/tauri': { desktopCommands: { activityPreview: async () => response } },
    '@/stores/layout': { useLayoutStore: (select) => select({ diagnosticFocus: null, pushToast: () => {} }) },
  });
  const render = () => {
    effects = [];
    layoutEffects = [];
    hookIndex = 0;
    const view = ActivityLogSection();
    const log = elements(view).find((item) => item.props['aria-label'] === '操作日志实时预览');
    log.props.ref.current = scroller;
    layoutEffects.forEach((effect) => effect());
    return { view, log };
  };
  render();
  const unmount = effects[0]();
  await tick();
  const opened = render();
  assert.match(renderedText(opened.view), /应用启动/);
  assert.equal(scroller.scrollTop, 400);

  scroller.scrollTop = 20;
  opened.log.props.onScroll();
  response = [initial, { ...initial, key: 'file:70', event: 'tool_setup', tool: 'ComfyUI', phase: 'completed' }];
  await timer();
  const older = render();
  assert.doesNotMatch(renderedText(older.log), /ComfyUI/);
  assert.equal(scroller.scrollTop, 20);
  elements(older.view).find((item) => item.type === 'button' && renderedText(item) === '回到最新').props.onClick();
  assert.match(renderedText(render().log), /ComfyUI/);
  assert.equal(scroller.scrollTop, 400);
  unmount();
});
