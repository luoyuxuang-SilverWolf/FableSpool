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
