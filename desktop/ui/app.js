import '/vendor/model-viewer.min.js';

const desktop = window.__TAURI__?.core;
const $ = id => document.getElementById(id);
const imports = new Map();
let current;
let ready = false;
let busy = false;
let hasSource = false;

function status(id, message, state = '') {
  const element = $(id);
  element.textContent = message;
  element.dataset.state = state;
}

function updateControls() {
  $('choose-source').disabled = !ready || busy;
  $('source-job').disabled = busy;
  $('import-job').disabled = busy || !hasSource;
  $('imported-job').disabled = busy || !imports.size;
  $('export').disabled = busy || !ready || !current || Boolean(current.compatibility_error);
}

function assetUri(path) {
  return desktop.convertFileSrc(path);
}

function setGrayMaterial(model) {
  for (const material of model.model.materials) {
    if (!material.isActive) continue;
    const surface = material.pbrMetallicRoughness;
    surface.baseColorTexture.setTexture(null);
    surface.metallicRoughnessTexture.setTexture(null);
    material.normalTexture.setTexture(null);
    material.occlusionTexture.setTexture(null);
    material.emissiveTexture.setTexture(null);
    surface.setBaseColorFactor([.56, .56, .56, 1]);
    surface.setMetallicFactor(0);
    surface.setRoughnessFactor(.85);
    material.setEmissiveFactor([0, 0, 0]);
    material.setAlphaMode('OPAQUE');
  }
}

function showJob(job) {
  current = job;
  const modes = { local: '本地模式', cloud_api: 'API 模式' };
  $('asset-title').textContent = job.title;
  if (job.compatibility_error) {
    $('asset-meta').textContent = job.compatibility_error;
    $('viewport').textContent = job.compatibility_error;
    status('preview-state', '版本不兼容', 'error');
    updateControls();
    return;
  }
  $('asset-meta').textContent = [modes[job.mode], job.geometry, job.height_mm && `高 ${job.height_mm} mm`,
    `${job.files.length} 个文件`, '拖动旋转 · 滚轮缩放'].filter(Boolean).join(' · ');
  status('preview-state', '正在载入模型');
  const viewport = $('viewport');
  const model = document.createElement('model-viewer');
  model.setAttribute('camera-controls', '');
  model.setAttribute('interaction-prompt', 'none');
  model.setAttribute('loading', 'eager');
  model.setAttribute('alt', job.title + ' 的灰模');
  model.dataset.loading = '';
  function fallback() {
    if (current !== job || viewport.firstChild !== model) return;
    const content = document.createElement(job.poster_path ? 'img' : 'p');
    if (job.poster_path) {
      content.src = assetUri(job.poster_path);
      content.alt = job.title + ' 的静态预览';
      content.addEventListener('error', () => {
        if (viewport.firstChild === content) viewport.textContent = '模型和静态预览暂不可用。';
      });
    } else {
      content.textContent = '交互预览暂不可用。';
    }
    viewport.replaceChildren(content);
    status('preview-state', job.poster_path ? '静态预览' : '预览不可用');
  }
  model.addEventListener('load', () => {
    if (current !== job || viewport.firstChild !== model) return;
    try {
      setGrayMaterial(model);
      delete model.dataset.loading;
      status('preview-state', '灰模预览');
    } catch { fallback(); }
  }, { once: true });
  model.addEventListener('error', fallback, { once: true });
  viewport.replaceChildren(model);
  model.src = assetUri(job.model_path);
  updateControls();
}

function refreshImports(selected) {
  $('imported-job').replaceChildren(...[...imports.values()].map(job => new Option(job.title, job.id)));
  if (!imports.size) $('imported-job').append(new Option('暂无已导入任务', ''));
  if (selected) {
    $('imported-job').value = selected.id;
    showJob(selected);
  }
}

async function perform(message, action) {
  busy = true;
  updateControls();
  status('source-message', message);
  try {
    await action();
  } catch (error) {
    status('source-message', typeof error?.message === 'string' ? error.message : String(error), 'error');
  } finally {
    busy = false;
    updateControls();
  }
}

async function boot() {
  $('retry').hidden = true;
  status('connection', '正在启动引擎');
  try {
    if (!desktop) throw new Error('请从 FableSpool 桌面应用打开。');
    const result = await desktop.invoke('engine_status');
    for (const job of result.imports) imports.set(job.id, job);
    ready = true;
    refreshImports(imports.values().next().value);
    status('connection', '本机引擎已连接', 'ready');
  } catch (error) {
    ready = false;
    status('connection', '引擎不可用', 'error');
    status('source-message', String(error), 'error');
    $('retry').hidden = !desktop;
  }
  updateControls();
}

$('retry').addEventListener('click', boot);
$('choose-source').addEventListener('click', () => perform('正在读取旧任务…', async () => {
  const source = await desktop.invoke('choose_source');
  if (!source) {
    status('source-message', '已取消选择。');
    return;
  }
  hasSource = Boolean(source.jobs.length);
  $('source-job').replaceChildren(...source.jobs.map(job =>
    new Option(job.compatibility_error ? job.title + ' · 版本不兼容' : job.title, job.id)));
  $('source-items').hidden = !hasSource;
  status('source-message', hasSource ? `找到 ${source.jobs.length} 条带完整模型的任务。` : '此目录暂无可导入的已完成任务。');
}));
$('import-job').addEventListener('click', () => perform('正在复制并校验模型资产…', async () => {
  const job = await desktop.invoke('import_job', { id: $('source-job').value });
  imports.set(job.id, job);
  refreshImports(job);
  status('source-message', '已导入任务副本。');
}));
$('imported-job').addEventListener('change', () => showJob(imports.get($('imported-job').value)));
$('export').addEventListener('click', () => perform('正在另存资产…', async () => {
  let result = await desktop.invoke('export_zip', { id: current.id, filename: current.title });
  if (result?.operation_id) {
    const id = result.operation_id;
    while (true) {
      const operation = await desktop.invoke('engine_operation_status', {id});
      if (operation.state === 'completed') { result = operation.value; break; }
      await new Promise(resolve => setTimeout(resolve, 400));
    }
  }
  status('source-message', result ? `已保存 ${result.name}。` : '已取消保存。');
}));
boot();
