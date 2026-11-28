const $ = (id) => document.getElementById(id);
const form = $('create');
const runsDialog = $('runs-dialog');
const desktopLayout = window.fableWorkbenchLayout;
const submit = form.elements.namedItem('start-task');
const field = (name) => form.elements.namedItem(name);
const viewNames = { front: '正面', left: '左侧', back: '背面', right: '右侧' };
const sideViews = ['left', 'back', 'right'];
const nativeCloudModel = 'hy-3d-3.1-multiview';
const meshyCloudModel = 'meshy-7.1';
const tripoCloudModel = 'tripo-h3.1';
let fileCloudModels = {
  [tripoCloudModel]: { id: 'tripo', label: 'Tripo', cost: '预计 40 Tripo 积分（约 ¥2.80）' },
  [meshyCloudModel]: { id: 'meshy', label: 'Meshy', cost: '预计 25 Meshy 积分' },
};
const viewAngles = { front: '0deg 80deg auto', back: '180deg 80deg auto' };
const cloudServiceNames = { tokenhub: '腾讯 TokenHub', tencent: '腾讯混元', tripo: 'Tripo', meshy: 'Meshy' };
const modeNames = { local: '本地模式', cloud_api: 'API 模式' };
const statusNames = {
  queued: '排队中', running: '运行中', blocked: '需处理', failed: '失败',
  import_held: '导入后待恢复', incompatible: '版本不兼容',
  completed: '资产已输出', awaiting_slice: '旧版资产已输出', sliced: '旧版资产已输出', printed: '旧版资产已输出',
};
function stageName(job, stage) {
  return job?.workflow?.find((step) => step.id === stage)?.label || '当前任务';
}
let config = null;
let jobs = [];
let jobDetail;
let detailRead;
let detailNotice = '';
let queueRequestRevision = 0;
let queueCursors = [''];
let queuePage = 0;
let nextCursor;
let activeCount = 0;
let workerOnline = true;
let queueMarker;
let queueTimer;
let liveTimer;
let elapsedTimer;
let searchTimer;
const activeStates = new Set(['queued', 'running']);
let queueSignature;
let detailSignature;
let submitting = false;
let caseRevision = 0;
let draftRevision = 0;
let refreshRun;
let refreshAgain = false;
let configRevision = 0;
const pendingActions = new Set();
let shownJobId;
let viewChoice;
let viewerSignature;
let viewerModule;
const desktopCameras = new Map();
const originalMaterials = new WeakMap();
let originalMaterial = false;
let pendingDesktopView;
let activeLive;
let liveJobId;
let liveReceivedAt;
let liveRequest;
let lastEventId = -1;
let diagnosticsPending = false;
let diagnosticsSelection;
let listedLocalModels;
let listedCloudCatalog;
const diagnosticNames = {
  ready: '就绪', configured: '已配置，待联调', missing_config: '缺少配置', invalid_config: '配置无效',
  unreachable: '服务不可达', starting: '启动中', start_failed: '启动失败',
  invalid_response: '服务响应异常', not_executable: '无法执行', missing_dependency: '缺少依赖',
};

function displayStatus(job) {
  return job.display_status || (job.compatibility_error ? 'incompatible' : job.migration?.held ? 'import_held' : job.status);
}

function selectedRun() {
  const hash = location.hash.slice(1);
  return /^[a-f0-9]{32}$/.test(hash) ? hash : '';
}

function selectedDetails() {
  return jobDetail?.id === selectedRun() ? jobDetail : undefined;
}

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value) node.textContent = value;
  if (className) node.className = className;
  return node;
}

const {request: api, mutateTask, confirmAction, attachReferences} = window.fableClient;
attachReferences(form, $('reference-fields'));

function invalidateConfig() {
  config = null;
  configRevision += 1;
}

function environmentSelection() {
  const mode = field('mode').value;
  const kind = field('kind').value;
  const choice = kind === 'figurine' ? field(mode === 'local' ? 'local_model' : 'cloud_model').value : '';
  return [mode, kind, choice].join('/');
}

async function checkEnvironment() {
  const selection = environmentSelection();
  const [mode, kind, cloudModel] = selection.split('/');
  const results = $('environment-results');
  const message = $('environment-message');
  const button = $('check-environment');
  diagnosticsSelection = selection;
  diagnosticsPending = true;
  button.disabled = true;
  message.textContent = '正在检查当前模式和任务类型的依赖。';
  results.hidden = true;
  try {
    const query = new URLSearchParams({ mode, kind });
    if (cloudModel) query.set(mode === 'local' ? 'local_model' : 'cloud_model', cloudModel);
    const response = await api('/api/diagnostics?' + query);
    if (diagnosticsSelection !== selection) return;
    const environment = $('environment-effective-paths');
    if (response.environment) {
      const {workspace, tools, ollama, comfy, warning} = response.environment;
      environment.textContent = ['工作区 ' + workspace, '工具目录 ' + tools, 'Ollama ' + ollama,
        'ComfyUI ' + comfy, warning].filter(Boolean).join('\n');
      environment.hidden = false;
    } else environment.hidden = true;
    results.replaceChildren(...response.checks.map((check) => {
      const item = element('li');
      const head = element('div', '', 'diagnostic-result-head');
      const status = element('span', diagnosticNames[check.status] || check.status);
      status.dataset.status = check.status;
      head.append(element('strong', check.label), status);
      item.append(head, element('p', check.message));
      return item;
    }));
    results.hidden = false;
    message.textContent = '环境检查完成。';
  } catch (error) {
    if (diagnosticsSelection === selection) message.textContent = `环境检查失败。${error.message}`;
  } finally {
    diagnosticsPending = false;
    button.disabled = !config;
  }
}

function selectedFiles() {
  return Object.keys(viewNames).flatMap((view) => {
    const input = field(view);
    return !input.disabled && input.files[0] ? [[view, input.files[0]]] : [];
  });
}

function geometryProvider(mode, kind, model) {
  if (mode !== 'cloud_api' || kind === 'dimension') return null;
  return config?.cloud_catalog?.models.find(choice => choice.id === model)?.provider || fileCloudModels[model]?.id ||
    (model ? 'tokenhub' : config?.cloud_catalog?.default_provider || (config?.cloud_api.tokenhub_configured ? 'tokenhub' : 'tencent'));
}

function cloudDisclosure({
  kind, provider, images, links = [], planning = true, geometry = true,
}) {
  const names = images.map(([view, name]) => name ? `${viewNames[view]}（${name}）` : viewNames[view]);
  const references = names.length ? `${names.join('、')}参考图` : '';
  const scope = [];
  const estimate = Object.values(fileCloudModels).find(({ id }) => id === provider)?.cost;
  if (planning) {
    if (estimate) scope.push('Agent 在本机规划。');
    else scope.push(`百炼接收任务要求、尺寸${references ? '及' + references : ''}，规划可能产生费用。`);
  }
  if (!geometry) return scope.join('');
  if (kind === 'dimension') {
    scope.push('FreeCAD 在本机生成尺寸件。');
  } else if (provider === 'tokenhub') {
    const front = images.find(([view]) => view === 'front')?.[1];
    const addresses = links.length ? `，并读取所填的${links.map((view) => viewNames[view]).join('、')} HTTPS 图片地址` : '';
    scope.push(`腾讯 TokenHub 接收正面参考图${front ? '（' + front + '）' : ''}${addresses}。`);
    scope.push('每次云端生成可能产生费用。');
  } else {
    scope.push(`${cloudServiceNames[provider]}接收${references || '所选参考图'}。`);
    scope.push(estimate ? `生成白模，${estimate}，实际费用以服务账单为准。` : '每次云端生成可能产生费用。');
  }
  return scope.join('');
}

function retryNotice(job) {
  const { request, models, details, artifacts } = job;
  if (request.mode === 'local') return {};
  const provider = request.kind === 'dimension' ? null :
    Object.values(fileCloudModels).find(({ id }) => models[id + '_model'])?.id ||
    (models.tokenhub_model ? 'tokenhub' : 'tencent');
  const attempt = provider && details[provider + '_attempt'];
  const saved = artifacts.includes('raw.glb');
  const paid = Boolean(details.paid_confirmation_required);
  const planning = !artifacts.includes('plan.json');
  if (!paid && !saved && attempt?.job_id) {
    const message = `恢复时会续查并下载原${cloudServiceNames[provider]}任务。原任务失效后，重新提交需要另行确认。`;
    return { message, prompt: job.migration?.held ? message : '' };
  }
  if (!paid && (saved || !provider) && !planning) {
    const message = saved ? '恢复时使用已保存的几何文件。' : '恢复时沿用已有规划，由 FreeCAD 继续处理尺寸件。';
    return { message, prompt: job.migration?.held ? message : '' };
  }
  const disclosure = cloudDisclosure({
    kind: request.kind, provider, images: Object.keys(request.source_views).map((view) => [view]),
    links: request.cloud_views, planning, geometry: !saved || paid,
  });
  return {
    prompt: paid ? `原云端任务无法继续，重新提交可能产生额外费用。\n\n${disclosure}` : disclosure,
  };
}

function updateLocalModelOptions() {
  const models = config?.local.models;
  if (!models || listedLocalModels === models) return;
  const select = field('local_model');
  const selected = select.value;
  const preference = window.fablePreferences?.get('localModel');
  const fallback = models.some(model => model.id === preference) ? preference : config.local.default_model;
  select.replaceChildren(...models.map((model) => {
    const option = element('option', model.label);
    option.value = model.id;
    option.defaultSelected = model.id === fallback;
    return option;
  }));
  select.value = models.some((model) => model.id === selected) ? selected : fallback;
  listedLocalModels = models;
  window.fableDesktopSettings?.localChoices(models);
}

function updateCloudChoices() {
  const catalog = config?.cloud_catalog;
  if (!catalog || catalog === listedCloudCatalog) return;
  const select = field('cloud_model');
  const selected = select.value;
  const defaultOption = select.options[0].cloneNode(true);
  select.replaceChildren(defaultOption, ...catalog.models.map(model => {
    const option = element('option', model.label);
    option.value = model.id;
    return option;
  }));
  fileCloudModels = Object.fromEntries(catalog.models.filter(model => model.local_planning)
    .map(model => [model.id, {id: model.provider, label: catalog.providers[model.provider].label, cost: model.cost}]));
  for (const [id, provider] of Object.entries(catalog.providers)) cloudServiceNames[id] = provider.label;
  const preferred = desktopLayout?.draftEdited() ? selected : window.fablePreferences?.get('cloudModel') || selected;
  select.value = catalog.models.some(model => model.id === preferred) ? preferred : '';
  listedCloudCatalog = catalog;
  window.fableDesktopSettings?.cloudChoices?.(catalog);
}

function applyDraftDefaults() {
  const preferences = window.fablePreferences;
  if (!preferences) return;
  field('mode').value = preferences.get('mode');
  field('kind').value = preferences.get('kind');
  const chooseModel = (name, value, fallback) => {
    const select = field(name);
    select.value = [...select.options].some(option => option.value === value) ? value : fallback;
  };
  chooseModel('cloud_model', preferences.get('cloudModel'), '');
  if (config?.local) chooseModel('local_model', preferences.get('localModel'), config.local.default_model);
}

function updateForm() {
  updateLocalModelOptions();
  updateCloudChoices();
  const dimensions = field('kind').value === 'dimension';
  const mode = field('mode').value;
  const cloud = mode === 'cloud_api';
  const chooseLocalModel = !cloud && !dimensions;
  const localModel = chooseLocalModel ? config?.local.models.find(({ id }) => id === field('local_model').value) : null;
  $('local-model-field').hidden = !chooseLocalModel;
  field('local_model').disabled = !chooseLocalModel;
  const precisionSupported = Boolean(localModel?.precision_supported);
  const precision = precisionSupported && field('quality_preset').value === 'precision';
  $('quality-preset-field').hidden = !precisionSupported;
  field('quality_preset').disabled = !precisionSupported;
  $('delivery-field').hidden = !precision;
  $('precision-note').hidden = !precision;
  field('delivery').disabled = !precision;
  if (!selectedRun()) showStages(undefined);
  $('local-model-note').textContent = localModel ? (localModel.max_views === 1 ? '正面单图 · 快速白模' :
    localModel.id.endsWith('-standard') ? '最多四张参考图 · 标准采样' : '最多四张参考图') : '';
  const cloudChoice = cloud && !dimensions ? field('cloud_model').value : '';
  const native = config?.cloud_catalog?.models.find(model => model.id === cloudChoice)?.side_urls || cloudChoice === nativeCloudModel;
  const fileProvider = fileCloudModels[cloudChoice];
  const kind = field('kind').value;
  const provider = geometryProvider(mode, kind, cloudChoice);
  const tokenhub = cloud && provider === 'tokenhub';
  const fileProviderConfigured = fileProvider && config?.cloud_api[fileProvider.id + '_configured'];
  $('cloud-model-field').hidden = !cloud || dimensions;
  field('cloud_model').disabled = !cloud || dimensions;
  $('cloud-view-links').hidden = !native;
  const singleView = (tokenhub && !native) || localModel?.max_views === 1;
  $('extra-views').hidden = singleView;
  for (const view of sideViews) {
    field(view).disabled = singleView;
    field(view + '_url').disabled = !native;
    field(view + '_url').required = native && Boolean(field(view).files[0]);
  }
  const cloudSides = native ? sideViews.filter((view) => field(view + '_url').value.trim()) : [];
  $('dimension-fields').hidden = !dimensions;
  $('figurine-envelope').hidden = dimensions;
  field('front').required = !dimensions;
  for (const name of ['length_mm', 'width_mm', 'hole_mm']) field(name).disabled = !dimensions;
  for (const name of ['figurine_length', 'figurine_width']) field(name).disabled = dimensions;
  $('consent').hidden = !cloud;
  field('cloud_confirmed').disabled = !cloud;
  field('cloud_confirmed').required = cloud;
  $('outbound').textContent = cloud ? cloudDisclosure({
    kind, provider, images: selectedFiles().map(([view, file]) => [view, file.name]),
    links: cloudSides,
  }) : '';
  $('config-mode').textContent = modeNames[mode];
  if (config) {
    const active = config[mode];
    const missing = [];
    if (cloud && !fileProvider && !active.planning_configured) missing.push('百炼凭据');
    if (fileProvider && !fileProviderConfigured) missing.push(fileProvider.label + ' API Key');
    if (cloud && !dimensions && !fileProvider && (cloudChoice ? !active.tokenhub_configured : !active.geometry_configured)) missing.push('TokenHub API Key');
    if (localModel?.id === 'comfy-custom' && !active.workflow_configured) missing.push('ComfyUI 工作流');
    if (localModel?.id === 'triposr' && !localModel.installed) missing.push('TripoSR 运行环境或权重');
    if (dimensions && !config.freecad) missing.push('FreeCAD');
    if (!config.blender) missing.push('Blender');
    $('config-plan').textContent = fileProvider ? '本机规划' : active.planning;
    $('config-geometry').textContent = dimensions ? '参数化尺寸件' : cloudChoice ? field('cloud_model').selectedOptions[0].textContent : localModel?.label || active.geometry;
    $('config-tool').textContent = dimensions
      ? `FreeCAD ${config.freecad ? '已配置' : '待配置'} / Blender ${config.blender ? '已配置' : '待配置'}`
      : `Blender ${config.blender ? '已配置' : '待配置'}`;
    $('models').textContent = missing.length ? `待配置 ${missing.join('、')}` : '';
    $('draft-environment').textContent = missing.length ? '运行环境 · ' + missing[0] + '待配置' : '运行环境 · 查看诊断';
  } else {
    for (const id of ['config-plan', 'config-geometry', 'config-tool']) $(id).textContent = '配置暂不可用';
    $('models').textContent = '';
    $('draft-environment').textContent = '运行环境 · 配置暂不可用';
  }
  $('draft-environment').disabled = !config;
  submit.disabled = submitting || !config || !workerOnline
    || (Boolean(cloudChoice) && !(fileProvider ? fileProviderConfigured : config.cloud_api.tokenhub_configured));
  $('check-environment').disabled = diagnosticsPending || !config;
  if (diagnosticsSelection && diagnosticsSelection !== environmentSelection()) {
    diagnosticsSelection = undefined;
    $('environment-message').textContent = '';
    $('environment-results').hidden = true;
  }
  desktopLayout?.updateCaption();
}

form.addEventListener('input', (event) => {
  draftRevision += 1;
  if (event.target.name !== 'cloud_confirmed') field('cloud_confirmed').checked = false;
  updateForm();
});
form.addEventListener('invalid', (event) => {
  const details = event.target.closest('details');
  if (details) details.open = true;
}, true);

function encodeFile(file) {
  if (file.size > 5 * 1024 * 1024) return Promise.reject(new Error(`${file.name} 超过 5 MiB。`));
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener('load', () => resolve(reader.result.split(',', 2)[1]));
    reader.addEventListener('error', () => reject(new Error('无法读取参考图。')));
    reader.readAsDataURL(file);
  });
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (submitting) return;
  const revision = caseRevision;
  const draft = draftRevision;
  const startedFrom = selectedRun();
  submitting = true;
  submit.textContent = '正在保存';
  $('create-message').textContent = '';
  delete $('create-message').dataset.state;
  updateForm();
  try {
    const kind = field('kind').value;
    const files = selectedFiles();
    const optionalNumber = name => Number.isFinite(field(name).valueAsNumber) ? field(name).valueAsNumber : null;
    const request = {
      pipeline: 'asset', title: field('title').value, description: field('description').value, kind, mode: field('mode').value,
      cloud_confirmed: field('cloud_confirmed').checked, height_mm: field('height_mm').valueAsNumber,
      tolerance_mm: field('tolerance_mm').valueAsNumber,
      length_mm: optionalNumber(kind === 'dimension' ? 'length_mm' : 'figurine_length'),
      width_mm: optionalNumber(kind === 'dimension' ? 'width_mm' : 'figurine_width'),
      ...(kind === 'dimension' ? {hole_mm: field('hole_mm').valueAsNumber} : {}),
    };
    if (request.mode === 'local' && kind === 'figurine') request.local_model = field('local_model').value;
    if (!field('quality_preset').disabled) request.quality_preset = field('quality_preset').value;
    if (!field('delivery').disabled) request.delivery = field('delivery').value;
    if (request.mode === 'cloud_api' && kind === 'figurine' && field('cloud_model').value) {
      request.cloud_model = field('cloud_model').value;
      if (request.cloud_model === nativeCloudModel) {
        request.cloud_views = Object.fromEntries(sideViews.map((view) => [view, field(view + '_url').value.trim()])
          .filter(([, url]) => url));
        if (!Object.keys(request.cloud_views).length) throw new Error('请至少填写一个侧面或背面图片地址。');
      }
    }
    if (request.mode === 'cloud_api' && kind === 'figurine') {
      request.confirmed_provider = geometryProvider(request.mode, kind, request.cloud_model);
    }
    request.images = Object.fromEntries(await Promise.all(files.map(async ([view, file]) => [view, await encodeFile(file)])));
    if (revision !== caseRevision) return;
    if (draft !== draftRevision) throw new Error('任务内容已修改，请核对后重新提交。');
    const job = await mutateTask('/api/jobs', request);
    if (revision === caseRevision) {
      field('cloud_confirmed').checked = false;
      desktopLayout?.submitted();
      if (!desktopLayout || selectedRun() === startedFrom) {
        location.hash = job.id;
        queuePage = 0;
      }
    }
    const refreshed = await refresh(true);
    if (revision === caseRevision) {
      if (!refreshed) {
        const notice = desktopLayout?.notice || $('create-message');
        notice.textContent = '任务已保存。列表暂未更新，请刷新工作台。';
      }
      $('preview-heading').focus();
    }
  } catch (error) {
    if (revision === caseRevision) {
      $('create-message').textContent = error.message;
      if (settingsMismatch(error)) {
        field('cloud_confirmed').checked = false;
        invalidateConfig();
        refresh(true);
      }
    }
  } finally {
    if (revision === caseRevision) {
      submitting = false;
      submit.textContent = '开始任务';
      updateForm();
    }
  }
});

function clearCase() {
  caseRevision += 1;
  submitting = false;
  submit.textContent = '开始任务';
  form.reset();
  applyDraftDefaults();
  for (const details of form.querySelectorAll('details[open]')) details.open = false;
  if (location.hash) {
    try {
      history.replaceState(history.state, '', location.pathname + location.search);
    } catch {
      location.hash = '';
    }
  }
  resetLive('');
  setTelemetryVisible(false);
  viewerSignature = undefined;
  detailSignature = undefined;
  $('create-message').dataset.state = 'success';
  $('create-message').textContent = '案例已清空。';
  showQueue();
  showDetails();
  updateForm();
  field('title').focus();
}

function showQueue() {
  const selected = selectedRun();
  const signature = JSON.stringify([selected, jobs.map((job) => [job.id, job.request.title, job.request.mode, job.status, job.stage, job.migration?.held])]);
  if (signature === queueSignature) return;
  queueSignature = signature;
  if (desktopLayout) {
    desktopLayout.renderQueue(jobs, selected);
    return;
  }
  const root = $('queue-body');
  root.setAttribute('aria-busy', 'false');
  if (!jobs.length) {
    root.replaceChildren(element('p', '还没有运行记录。开始一个任务后，这里会显示它的进度。', 'empty'));
    return;
  }
  const list = element('ul', '', 'run-list');
  for (const job of jobs) {
    const row = element('li');
    const link = element('a', '', 'run-link');
    link.href = '#' + job.id;
    link.addEventListener('click', (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      runsDialog.close();
      requestAnimationFrame(() => $('preview-heading').focus());
    });
    if (selected === job.id) link.setAttribute('aria-current', 'true');
    const info = element('span', '', 'run-meta');
    const state = displayStatus(job);
    const status = element('span', statusNames[state], 'run-status');
    if (['failed', 'blocked', 'import_held'].includes(state)) status.dataset.tone = 'alert';
    if (['running', 'completed', 'awaiting_slice', 'sliced', 'printed'].includes(state)) status.dataset.tone = 'active';
    info.append(element('span', modeNames[job.request.mode]), status);
    link.append(element('strong', job.request.title), info);
    row.append(link);
    list.append(row);
  }
  root.replaceChildren(list);
}

function artifact(job, name) { return `/api/jobs/${job.id}/artifacts/${name}`; }

function previewImageUrl(job, view, stagePreview) {
  if (stagePreview) return stagePreview.revision
    ? `/api/jobs/${job.id}/preview/${stagePreview.stage}?v=${stagePreview.revision}` : '';
  return artifact(job, view + '.png');
}

function modelImage(job, view, stagePreview) {
  const path = previewImageUrl(job, view, stagePreview);
  const src = path && (window.fableDesktop ? window.fableDesktop.mediaUrl(path) : path);
  if (!src) return element('p', '模型预览暂不可读。', 'preview-empty');
  const image = element('img', '', 'real-preview');
  image.src = src;
  image.alt = `${job.request.title} ${stagePreview ? stageName(job, stagePreview.stage) : viewNames[view]}预览`;
  image.addEventListener('error', () => image.replaceWith(element('p', '模型预览暂不可读。', 'preview-empty')));
  return image;
}

function materialSnapshot(model) {
  return model.model.materials.filter(material => material.isActive).map(material => {
    const surface = material.pbrMetallicRoughness;
    const slots = [surface.baseColorTexture, surface.metallicRoughnessTexture, material.normalTexture,
      material.occlusionTexture, material.emissiveTexture].filter(Boolean);
    return {
      material, surface, textures: slots.map(slot => [slot, slot.texture || null]),
      color: [...surface.baseColorFactor], metallic: surface.metallicFactor, roughness: surface.roughnessFactor,
      emissive: [...material.emissiveFactor], alpha: material.getAlphaMode(),
    };
  });
}

function applyPreviewMaterial(model, original) {
  for (const snapshot of originalMaterials.get(model) || []) {
    const {material, surface, textures, color, metallic, roughness, emissive, alpha} = snapshot;
    for (const [slot, texture] of textures) slot.setTexture(original ? texture : null);
    surface.setBaseColorFactor(original ? color : [0.56, 0.56, 0.56, 1]);
    surface.setMetallicFactor(original ? metallic : 0);
    surface.setRoughnessFactor(original ? roughness : 0.85);
    material.setEmissiveFactor(original ? emissive : [0, 0, 0]);
    material.setAlphaMode(original ? alpha : 'OPAQUE');
  }
}

function updateMaterialToggle() {
  const button = $('material-toggle');
  const models = [...$('model-media').querySelectorAll('model-viewer[data-material-toggle]')];
  button.hidden = !models.length;
  button.disabled = !models.some(model => originalMaterials.has(model));
  button.setAttribute('aria-pressed', String(originalMaterial));
  button.textContent = originalMaterial ? '切换到灰模' : '查看原材质';
}

function showOrbit(media, job, view, frame, source, orbitPreset) {
  const deliverable = source.endsWith('/asset.glb');
  if (window.fableDesktop) {
    source = window.fableDesktop.mediaUrl(source);
    if (!source) {
      media.replaceChildren(modelImage(job, view, frame));
      return;
    }
  }
  const previous = media.querySelector(':scope > model-viewer');
  if (previous?.getAttribute('src') === source) {
    if (orbitPreset) previous.setAttribute('camera-orbit', orbitPreset);
    return;
  }
  const orbit = previous?.dataset.job === job.id && previous.loaded ? previous.getCameraOrbit() :
    desktopLayout ? desktopCameras.get(job.id)?.orbit : undefined;
  const radius = desktopLayout && orbit ? `${orbit.radius}m` : 'auto';
  const model = element('model-viewer');
  model.dataset.job = job.id;
  model.toggleAttribute('data-material-toggle', deliverable);
  model.setAttribute('camera-controls', '');
  model.setAttribute('touch-action', 'pan-y');
  model.setAttribute('interaction-prompt', 'none');
  model.setAttribute('loading', 'eager');
  model.setAttribute('reveal', 'manual');
  model.setAttribute('alt', `${job.request.title} ${frame ? stageName(job, frame.stage) : '资产'} 3D 模型`);
  model.setAttribute('camera-orbit', orbitPreset || (orbit ? `${orbit.theta}rad ${orbit.phi}rad ${radius}` : viewAngles.front));
  model.setAttribute('src', source);
  const progress = element('p', '正在准备 3D 查看器…', 'model-load-status');
  progress.setAttribute('aria-label', '模型加载状态');
  const fallback = () => {
    if (model.parentElement !== media) return;
    const message = element('p', '3D 模型暂不可用，已切换预览。', 'model-load-status');
    message.setAttribute('role', 'status');
    media.replaceChildren(modelImage(job, view, frame), message);
    updateMaterialToggle();
  };
  model.addEventListener('progress', ({detail}) => {
    const value = detail?.totalProgress;
    if (Number.isFinite(value)) progress.textContent = '正在载入 3D 模型 · ' + Math.round(value * 100) + '%';
  });
  model.addEventListener('load', () => {
    if (!model.isConnected) return;
    try {
      originalMaterials.set(model, materialSnapshot(model));
      applyPreviewMaterial(model, deliverable && originalMaterial);
      model.dismissPoster();
      progress.remove();
      updateMaterialToggle();
    } catch {
      fallback();
    }
  }, {once: true});
  model.addEventListener('error', fallback, {once: true});
  media.replaceChildren(model, progress);
  viewerModule ||= import('/vendor/model-viewer.min.js').catch(error => {
    viewerModule = undefined;
    throw error;
  });
  viewerModule.then(() => {
    if (progress.isConnected && progress.textContent.includes('准备')) progress.textContent = '正在载入 3D 模型…';
  }, fallback);
}

function showViewer(job, paired) {
  const live = liveJobId === job?.id ? activeLive : undefined;
  const frames = [...(live?.previews || [])];
  const rawAvailable = job?.artifacts.includes('raw.glb');
  if (rawAvailable && !frames.some((frame) => frame.stage === 'geometry')) frames.unshift({stage: 'geometry'});
  const signature = JSON.stringify([job?.id, live?.status || job?.status, live?.stage || job?.stage,
    job?.artifacts, paired?.id, paired?.artifacts, frames]);
  if (signature === viewerSignature) return;
  viewerSignature = signature;
  const media = $('model-media');
  const toolbar = $('view-select');
  const context = $('view-context');
  const label = $('view-label');
  const switched = shownJobId !== job?.id;
  if (switched) originalMaterial = false;
  if (desktopLayout && switched && shownJobId) {
    const current = media.querySelector(':scope > model-viewer');
    desktopCameras.set(shownJobId, {view: pendingDesktopView || viewChoice, orbit: current?.loaded ? current.getCameraOrbit() : undefined});
  }
  if (desktopLayout && switched) pendingDesktopView = desktopCameras.get(job?.id)?.view;
  const options = ['front', 'back'].filter((view) => job?.artifacts.includes(view + '.png'));
  const hasOutput = options.includes('front');
  if (options.includes('front') && paired?.artifacts.includes('front.png')) options.push('compare');
  if (frames.length) options.unshift('follow', ...frames.map((frame) => frame.stage));
  if (pendingDesktopView && options.includes(pendingDesktopView)) {
    viewChoice = pendingDesktopView;
    pendingDesktopView = undefined;
    shownJobId = job?.id;
  } else if (switched || !options.includes(viewChoice)) {
    viewChoice = frames.length ? 'follow' : options.includes('compare') ? 'compare' : options[0];
    shownJobId = job?.id;
  }
  toolbar.replaceChildren();
  toolbar.hidden = !options.length;
  if (!options.length) {
    media.dataset.view = '';
    label.textContent = job ? statusNames[displayStatus(job)] : '等待资产';
    context.textContent = job ? job.request.title : '选择任务查看模型预览。';
    const message = job?.compatibility_error || (job?.request.kind === 'dimension' && job.artifacts.includes('part.stl')
      ? '下载下方模型文件查看尺寸件。' : job?.status === 'running' ? '等待首个网格生成。' : '当前任务还没有模型预览。');
    media.replaceChildren(job ? element('p', message, 'preview-empty') : $('sample-view').content.cloneNode(true));
    updateMaterialToggle();
    return;
  }
  context.textContent = job.request.title;

  function draw(view, usePreset = false) {
    if (usePreset) pendingDesktopView = undefined;
    viewChoice = view;
    const selectedView = view === 'follow' ? (hasOutput ? 'front' : frames[frames.length - 1].stage) : view;
    const frame = frames.find((item) => item.stage === selectedView);
    media.dataset.view = selectedView;
    label.textContent = frame ? stageName(job, frame.stage) : selectedView === 'compare' ? '模型对比' : '资产预览';
    for (const button of toolbar.children) button.setAttribute('aria-pressed', String(button.dataset.view === view));
    if (selectedView === 'compare') {
      context.textContent = job.request.title;
      const sides = [job, paired].map((run) => {
        const node = element('div', '', 'compare-model');
        const pane = element('div', '', 'compare-model-media');
        node.append(element('span', run.models.geometry || modeNames[run.request.mode]), pane);
        const model = ['asset.glb', 'preview.glb'].find((name) => run.artifacts.includes(name));
        if (model) showOrbit(pane, run, 'front', undefined, artifact(run, model), viewAngles.front);
        else pane.append(modelImage(run, 'front'));
        return node;
      });
      media.replaceChildren(...sides);
      synchronizeOrbits([...media.querySelectorAll('model-viewer')]);
    } else {
      let source;
      if (frame?.model_revision) source = `/api/jobs/${job.id}/preview-model/${frame.stage}?v=${frame.model_revision}`;
      else if (frame?.stage === 'geometry' && rawAvailable) source = artifact(job, 'raw.glb');
      else if (!frame) {
        const model = ['asset.glb', 'preview.glb'].find((name) => job.artifacts.includes(name));
        if (model) source = artifact(job, model);
      }
      context.textContent = source ? '拖动旋转 · 滚轮缩放' : job.request.title;
      if (source) showOrbit(media, job, selectedView, frame, source, usePreset ? viewAngles[selectedView] : undefined);
      else media.replaceChildren(modelImage(job, selectedView, frame));
    }
    updateMaterialToggle();
  }

  for (const view of options) {
    const button = element('button', {follow: '跟随进度', compare: '对比模式'}[view] || viewNames[view] ||
      stageName(job, view), 'btn btn--secondary');
    button.type = 'button';
    button.dataset.view = view;
    button.addEventListener('click', () => draw(view, true));
    toolbar.append(button);
  }
  draw(viewChoice);
}

function synchronizeOrbits(models) {
  if (models.length !== 2) return;
  for (const [current, other] of [models, [...models].reverse()]) {
    current.addEventListener('camera-change', ({detail}) => {
      if (detail?.source !== 'user-interaction' || !other.loaded) return;
      const orbit = current.getCameraOrbit();
      const radius = other.getCameraOrbit().radius;
      other.cameraOrbit = orbit.theta + 'rad ' + orbit.phi + 'rad ' + radius + 'm';
      other.jumpCameraToGoal();
    });
  }
}

$('material-toggle').addEventListener('click', () => {
  originalMaterial = !originalMaterial;
  for (const model of $('model-media').querySelectorAll('model-viewer[data-material-toggle]')) {
    applyPreviewMaterial(model, originalMaterial);
  }
  updateMaterialToggle();
});

function showStages(job, live) {
  const draftPreset = field('quality_preset').disabled ? 'standard' : field('quality_preset').value;
  const spec = job ? (live?.workflow || job.workflow || []) : config?.workflows?.[draftPreset] || [];
  const status = job ? displayStatus(live ? { ...job, status: live.status } : job) : null;
  $('workflow-state').textContent = job ? statusNames[status] : '未选择任务';
  const diagram = $('workflow-steps');
  const signature = JSON.stringify([spec, status, live?.stage || job?.stage,
    live?.completed || Object.keys(job?.details.stage_results || {})]);
  if (diagram.dataset.rendered === signature) return;
  diagram.dataset.rendered = signature;
  diagram.hidden = spec.length === 0;
  diagram.style.setProperty('--stage-count', spec.length);
  const nodes = spec.map(({id, label}) => {
    const step = element('li');
    const number = element('span', '', 'step-index');
    number.setAttribute('aria-hidden', 'true');
    step.append(number, element('span', label));
    const current = id === (live?.stage || job?.stage);
    const finished = status === 'completed' || (live ? live.completed.includes(id) : Boolean(job?.details.stage_results?.[id]));
    if (current && !finished) step.setAttribute('aria-current', 'step');
    step.toggleAttribute('data-completed', finished);
    step.toggleAttribute('data-blocked', current && ['blocked', 'failed'].includes(status));
    return step;
  });
  diagram.replaceChildren(...nodes);
}

function updateElapsed() {
  const timer = $('run-elapsed');
  if (!activeLive) {
    timer.textContent = '00:00';
    timer.dateTime = 'PT0S';
    return;
  }
  const since = activeLive.status === 'running' ? Math.floor((Date.now() - liveReceivedAt) / 1000) : 0;
  const seconds = activeLive.elapsed_seconds + since;
  const minutes = Math.floor(seconds / 60);
  timer.textContent = [minutes, seconds % 60].map((part) => String(part).padStart(2, '0')).join(':');
  timer.dateTime = `PT${seconds}S`;
}

function scheduleElapsed() {
  clearTimeout(elapsedTimer);
  const selected = selectedDetails();
  if (!document.hidden && activeLive?.status === 'running' && selected && activeStates.has(displayStatus(selected))) {
    elapsedTimer = setTimeout(() => { updateElapsed(); scheduleElapsed(); }, 1000);
  }
}

function setTelemetryVisible(visible) {
  $('run-telemetry').hidden = !visible;
  $('run-progress').hidden = !visible;
}

function updateLive(job, live) {
  activeLive = live;
  liveReceivedAt = Date.now();
  scheduleElapsed();
  $('run-progress').value = live.percentage;
  $('run-percent').textContent = live.percentage + '%';
  $('run-recovery').hidden = live.recovery_count === 0;
  $('run-attempts').textContent = `${live.recovery_count} / 3`;
  updateElapsed();
  const log = $('run-log');
  const following = desktopLayout?.followLog.checked ?? (log.scrollHeight - log.scrollTop - log.clientHeight < 24);
  for (const record of live.events) {
    if (record.id <= lastEventId) continue;
    const row = element('li');
    row.dataset.level = record.level;
    const time = element('time', new Date(record.at).toLocaleTimeString('zh-CN', {hour12: false}));
    time.dateTime = record.at;
    row.append(time, element('strong', stageName(job, record.stage)), element('p', record.message));
    log.append(row);
    lastEventId = record.id;
  }
  while (log.childElementCount > 100) log.firstElementChild.remove();
  const empty = $('run-log-empty');
  empty.hidden = log.childElementCount > 0;
  if (!empty.hidden) empty.textContent = '等待流程记录。';
  if (following) log.scrollTop = log.scrollHeight;
  showStages(job, live);
  showViewer(job, job.paired);
}

function resetLive(id) {
  clearTimeout(liveTimer);
  clearTimeout(elapsedTimer);
  liveRequest?.abort();
  liveRequest = undefined;
  liveJobId = id;
  activeLive = undefined;
  lastEventId = -1;
  $('run-log').replaceChildren();
  if (desktopLayout) desktopLayout.followLog.checked = window.fablePreferences?.get('followLog') ?? true;
  $('run-progress').value = 0;
  $('run-percent').textContent = '0%';
  $('run-recovery').hidden = true;
  $('run-attempts').textContent = '0 / 3';
  $('run-log-empty').hidden = false;
  $('run-log-empty').textContent = id ? '等待流程记录。' : '选择任务查看实时日志。';
  updateElapsed();
}

async function refreshLive() {
  const id = selectedRun();
  clearTimeout(liveTimer);
  if (document.hidden) return;
  const selected = selectedDetails();
  const job = selected?.request.pipeline === 'asset' && !selected.compatibility_error ? selected : undefined;
  if (liveJobId !== id) resetLive(id);
  setTelemetryVisible(Boolean(job));
  if (!job) {
    if (id) $('run-log-empty').textContent = selected?.compatibility_error || '该任务暂无实时日志。';
    return;
  }
  const state = displayStatus(job);
  if (liveRequest || (activeLive?.status === state && !activeStates.has(state))) return;
  const request = new AbortController();
  liveRequest = request;
  try {
    const live = await api(`/api/jobs/${id}/live`, undefined, request.signal);
    if (liveRequest === request && id === selectedRun()) updateLive(job, live);
  } catch {
    if (liveRequest === request && id === selectedRun() && !activeLive) $('run-log-empty').textContent = '暂时无法读取运行日志。';
  } finally {
    if (liveRequest === request) {
      liveRequest = undefined;
      const current = selectedDetails();
      if (!document.hidden && current?.id === id) {
        const currentState = displayStatus(current);
        if (currentState !== state) liveTimer = setTimeout(refreshLive, 0);
        else if (activeStates.has(currentState) && (!activeLive || activeStates.has(activeLive.status))) {
          liveTimer = setTimeout(refreshLive, 1500);
        }
      }
    }
  }
}

function settingsMismatch(error) {
  return error.code === 'settings_mismatch' || error.message.startsWith('云端模型设置已更新');
}

function action(label, run, errorLine) {
  const button = element('button', label, 'btn btn--secondary');
  button.type = 'button';
  const selected = selectedRun();
  const key = selected + ':' + label;
  button.dataset.jobAction = key;
  button.disabled = pendingActions.has(key);
  button.addEventListener('click', async () => {
    if (pendingActions.has(key) || selected !== selectedRun()) return;
    pendingActions.add(key);
    button.disabled = true;
    errorLine.textContent = '';
    try {
      await run();
    } catch (error) {
      if (settingsMismatch(error)) {
        invalidateConfig();
        field('cloud_confirmed').checked = false;
        await refresh(true);
      }
      if (selected === selectedRun()) {
        const replacement = [...document.querySelectorAll('[data-job-action]')]
          .find(candidate => candidate.dataset.jobAction === key);
        const status = replacement?.parentElement.nextElementSibling || errorLine;
        status.textContent = error.message;
      }
    } finally {
      pendingActions.delete(key);
      for (const candidate of document.querySelectorAll('[data-job-action]')) {
        if (candidate.dataset.jobAction === key) candidate.disabled = false;
      }
    }
  });
  return button;
}

function showQuality(report, job) {
  if (!report) return;
  const panel = element('details', '', 'quality-report');
  panel.append(element('summary', '质量与精度详情'));
  const text = (label, value) => panel.append(element('p', label + ' · ' + value, 'stage-text'));
  const format = value => Number.isFinite(value) ? value.toFixed(3) + ' mm' : '未记录';
  const percentage = value => Number.isFinite(value) ? (value * 100).toFixed(1) + '%' : '未记录';
  const {candidates, selected, border_views: border, refinement, repair, readback} = report;
  if (job.request.quality_preset === 'precision') {
    const rows = Object.entries(candidates);
    if (!rows.length) text('候选轮廓', '尚无记录');
    for (const [name, result] of rows) {
      const views = Object.entries(result.silhouette_iou || {})
        .map(([view, score]) => (viewNames[view] || view) + ' ' + percentage(score));
      text(name + (name === selected ? '（已选）' : ''), result.error ||
        ['平均 IoU ' + percentage(result.mean_iou), ...views].join(' · '));
    }
    if (border.length) text('可能裁切', border.map(view => viewNames[view] || view).join('、'));
    if (refinement) text(refinement.applied ? '已采用 384 格细化' : '保留原候选', refinement.reason || '原因未记录');
  }
  if (repair?.dimensions_mm) {
    for (const [index, axis] of ['长', '宽', '高'].entries()) {
      text(axis, '实测 ' + format(repair.dimensions_mm[index]) + ' · 目标 ' + format(repair.target_mm?.[index]) +
        ' · 偏差 ' + format(repair.deviation_mm?.[index]));
    }
    if (Number.isFinite(repair.tolerance_mm)) text('尺寸公差', '±' + format(repair.tolerance_mm));
  }
  if (repair?.bore) {
    const samples = repair.bore.sampled_diameters_mm || [];
    const measured = samples.length ? format(Math.min(...samples)) + ' 至 ' + format(Math.max(...samples)) : '未记录';
    text('通孔', '目标 ' + format(repair.bore.target_mm) + ' · ' + samples.length + ' 点实测 ' + measured +
      ' · ' + (repair.bore.passed ? '通过' : '未通过'));
  }
  for (const [name, result] of Object.entries(readback)) {
    const measurements = result.dimensions_mm?.map(format).join(' × ');
    text(name + ' 回读', (result.passed === true ? '通过' : result.passed === false ? '未通过' : '未记录') +
      (measurements ? ' · ' + measurements : ''));
  }
  if (panel.childElementCount === 1) text('质量数据', '尚无记录');
  return panel;
}

function showDetails() {
  const host = $('details');
  const selected = selectedRun();
  const extensionPage = window.fableDesktop ? '/extensions.html' : '/extensions';
  if (!desktopLayout) $('extensions-link').href = selected ? `${extensionPage}?asset=${selected}` : extensionPage;
  const job = selectedDetails();
  const paired = job?.paired;
  const tokenhubConfigured = Boolean(config?.cloud_api.tokenhub_configured);
  const availableProviders = Object.values(fileCloudModels).filter(({ id }) => config?.cloud_api[id + '_configured']);
  const signature = JSON.stringify([selected, job, detailNotice, tokenhubConfigured, availableProviders]);
  if (signature === detailSignature) return;
  detailSignature = signature;
  desktopLayout?.renderTask(job);
  showViewer(job, paired);
  showStages(job, liveJobId === job?.id ? activeLive : undefined);
  host.hidden = !selected;
  const feedback = $('task-feedback');
  feedback.replaceChildren();
  feedback.hidden = true;
  if (!job) {
    if (selected) {
      feedback.hidden = false;
      feedback.append(element('p', detailNotice || '正在读取任务详情…', 'stage-text'));
    }
    host.replaceChildren();
    return;
  }
  const root = element('section', '', 'panel detail');
  if (!desktopLayout) root.append(element('h3', job.request.title));
  const state = displayStatus(job);
  if (job.compatibility_error) {
    feedback.hidden = false;
    feedback.append(element('p', job.compatibility_error, 'detail-error'));
    host.replaceChildren(root);
    return;
  }
  root.append(element('p', [modeNames[job.request.mode], statusNames[state], stageName(job, job.stage)].filter(Boolean).join(' / '), 'detail-meta'));
  if (job.request.mode === 'cloud_api' && job.models.geometry) {
    const provider = Object.values(fileCloudModels).find(({ id }) => job.models[id + '_model']);
    const credits = provider && job.details[provider.id + '_attempt']?.credits;
    root.append(element('p', job.models.geometry + (credits == null ? '' : ` · ${provider.label} 消耗 ${credits} 积分`), 'stage-text'));
  }
  const height = job.request.height_mm_including_base ?? job.request.height_mm;
  const dimensions = [job.request.length_mm && `长 ${job.request.length_mm}`, job.request.width_mm && `宽 ${job.request.width_mm}`, `高 ${height}`].filter(Boolean).join(' / ') + ' mm';
  const tolerance = job.request.tolerance_mm ? `，公差 ±${job.request.tolerance_mm} mm` : '';
  root.append(element('p', dimensions + tolerance, 'stage-text'));
  const quality = job.details.stage_results?.repair;
  if (quality) {
    if (quality.dimensions_mm && Number.isFinite(quality.nonmanifold_edges)) {
      const dimensions = quality.dimensions_mm.map((value) => value.toFixed(2)).join(' × ');
      root.append(element('p', `实测 ${dimensions} mm，非流形边 ${quality.nonmanifold_edges.toLocaleString()}`, 'stage-text'));
    }
    if (quality.passed && quality.fidelity?.components) {
      const parts = Object.values(quality.fidelity.components);
      const p95 = Math.max(...parts.map(part => Math.max(part.source_to_candidate.p95_mm,
        part.candidate_to_source.conserved_p95_mm ?? part.candidate_to_source.p95_mm)));
      const closed = quality.closed_required ? '闭合检查通过' : '未要求闭合';
      root.append(element('p', `曲面核验通过 · P95 偏差 ${p95.toFixed(3)} mm · ${closed}`, 'stage-text'));
    }
  }
  const report = showQuality(job.precision_report, job);
  if (report) {
    report.open = host.querySelector('.quality-report')?.open === true && host.dataset.job === job.id;
    root.append(report);
  }
  host.dataset.job = job.id;
  if (job.details.stage_results?.output?.quality_passed) {
    root.append(element('p', job.request.delivery === 'print' ? '打印 STL 与灰模回读通过' : 'GLB 与 STL 回读通过', 'stage-text'));
  }
  const needsAttention = ['blocked', 'failed', 'import_held'].includes(state);
  const actionHost = needsAttention ? feedback : root;
  if (needsAttention || job.error) {
    feedback.hidden = false;
    const summary = element('p', '', 'task-feedback-summary');
    summary.setAttribute('role', 'status');
    summary.append(element('strong', statusNames[state]));
    if (job.error) summary.append(document.createTextNode(' · ' + job.error));
    feedback.append(summary);
  }
  if (job.details.auto_recovery_exhausted && ['blocked', 'failed'].includes(job.status)) {
    actionHost.append(element('p', '已停止自动修复 · 3 次尝试已用完', 'stage-text'));
  }
  const errorLine = element('p', '', 'detail-error');
  errorLine.setAttribute('role', 'status');
  const files = job.artifacts.filter((name) => name === 'texture.png' || !name.endsWith('.png'));
  if (job.bundle_available) {
    const bundle = element('a', '保存模型（ZIP）', 'btn btn--primary bundle-download');
    bundle.href = `/api/jobs/${job.id}/bundle`;
    bundle.download = '';
    window.fableDesktop?.saveLink(bundle, job.request.title, desktopLayout?.notice || errorLine);
    if (desktopLayout) desktopLayout.bundle(bundle);
    else root.append(bundle);
  }
  if (files.length) {
    const links = element('div', '', 'downloads');
    for (const file of files) {
      const link = element('a', file);
      link.href = artifact(job, file);
      window.fableDesktop?.saveLink(link, file, errorLine);
      links.append(link);
    }
    root.append(links);
  }
  const actions = element('div', '', 'detail-actions');
  const imported = job.migration;
  if (imported) {
    if (imported.held) actionHost.append(element('p', '此任务尚未进入生产队列。', 'stage-text'));
    for (const warning of imported.warnings) actionHost.append(element('p', warning, 'detail-error'));
  }
  const actionMessage = element('p', '', 'detail-error');
  actionMessage.setAttribute('role', 'status');
  const held = Boolean(imported?.held);
  const supports = (id, model) => job.actions?.some(action => action.id === id && (!model || action.model === model));
  const retryable = job.actions ? supports('retry') : held ? !imported.warnings.length : ['blocked', 'failed'].includes(job.status);
  if (retryable) {
    const paid = Boolean(job.details.paid_confirmation_required);
    const notice = retryNotice(job);
    if (notice.message) actionHost.append(element('p', notice.message, 'stage-text'));
    actions.append(action(paid ? '确认付费并重新生成' : held ? '恢复导入任务' : '恢复任务', async () => {
      if (notice.prompt && !await confirmAction(notice.prompt, paid ? '确认可能再次付费' : '恢复任务')) return;
      await mutateTask(`/api/jobs/${job.id}/retry`, {
        activate_import: held, cloud_confirmed: held && job.request.mode !== 'local', confirm_paid: paid,
      });
      if (!await refresh(true)) actionMessage.textContent = '已请求恢复。列表暂未更新，请刷新工作台。';
    }, actionMessage));
  }
  const clone = async ({ useTokenhub = false, cloudModel, sameLocal = false } = {}) => {
    const revision = caseRevision;
    const cloud = Boolean(cloudModel) || useTokenhub || (job.request.mode === 'local' && !sameLocal);
    const { kind, source_views: views } = job.request;
    const provider = geometryProvider(cloud ? 'cloud_api' : 'local', kind, cloudModel);
    if (cloud) {
      const images = (provider === 'tokenhub' ? ['front'] : Object.keys(views)).map((view) => [view]);
      const scope = cloudDisclosure({ kind, provider, images });
      const singleView = provider === 'tokenhub' && Object.keys(views).length > 1 ? '本次新任务仅使用原案例的正面图。' : '';
      if (!await confirmAction(`${scope}${singleView}`, '使用原资料发起新任务')) return;
    }
    const created = await mutateTask(`/api/jobs/${job.id}/clone`, {
      cloud_confirmed: cloud, use_tokenhub: useTokenhub, cloud_model: cloudModel, confirmed_provider: provider ?? undefined,
      same_local: sameLocal,
    });
    if (revision === caseRevision && selectedRun() === job.id) location.hash = created.id;
    if (!await refresh(true)) {
      (desktopLayout?.notice || $('create-message')).textContent = '新任务已保存。列表暂未更新，请刷新工作台。';
    }
    if (revision === caseRevision) $('preview-heading').focus();
  };
  if (job.actions ? supports('clone_local') : retryable && !held && job.request.pipeline === 'asset' && job.request.mode === 'local'
      && ['hunyuan-2mv-standard', 'hunyuan-2mv-turbo'].includes(job.models.local_model)) {
    actions.append(action('用本地模型重新生成', () => clone({ sameLocal: true }), actionMessage));
  }
  if (job.actions ? supports('clone_tokenhub') : !imported?.warnings.length && tokenhubConfigured && ['blocked', 'failed'].includes(job.status) && job.stage === 'geometry'
      && job.request.mode === 'cloud_api' && job.request.kind === 'figurine' && !job.models.tokenhub_model
      && !Object.values(fileCloudModels).some(({ id }) => job.models[id + '_model'])
      && Object.keys(job.request.source_views).length === 1) {
    actions.append(action('用 TokenHub 重新生成', () => clone({ useTokenhub: true }), actionMessage));
  }
  if (!imported?.warnings.length && job.request.pipeline === 'asset' && job.request.kind === 'figurine' && job.request.source_views.front
      && (job.request.cloud_views || []).every((view) => job.request.source_views[view])) {
    for (const [cloudModel, provider] of Object.entries(fileCloudModels)) {
      if (job.actions ? supports('clone_compare', cloudModel) : availableProviders.includes(provider) && !job.models[provider.id + '_model']) {
        actions.append(action(`用 ${provider.label} 生成对照`, () => clone({ cloudModel }), actionMessage));
      }
    }
  }
  if (job.actions ? supports('clone_other') : !imported?.warnings.length) actions.append(action('用另一模式重新生成', () => clone(), actionMessage));
  if (actions.childElementCount) actionHost.append(actions, actionMessage);
  root.append(errorLine);
  host.replaceChildren(root);
}

function queueArgs(limit = 50) {
  const query = new URLSearchParams({view: 'summary', limit, filter: $('queue-filter').value});
  const search = ($('desktop-search') || $('queue-search')).value.trim().slice(0, 120);
  if (search) query.set('q', search);
  if (limit !== 1 && queueCursors[queuePage]) query.set('cursor', queueCursors[queuePage]);
  return query;
}

async function refreshSelection(force = false) {
  const id = selectedRun();
  if (detailRead && detailRead.id !== id) {
    detailRead.controller.abort();
    detailRead = undefined;
  }
  if (!id) {
    jobDetail = undefined;
    detailNotice = '';
    showDetails();
    refreshLive();
    return;
  }
  if (detailRead?.id === id) {
    await detailRead.result;
    if (!force || id !== selectedRun()) return;
    if (detailRead?.id === id) return detailRead.result;
  }
  const summary = jobs.find(entry => entry.id === id);
  const current = selectedDetails();
  if (!force && current && (!summary || summary.updated_at === current.updated_at &&
      displayStatus(summary) === displayStatus(current) && summary.stage === current.stage) &&
      !activeStates.has(displayStatus(current))) {
    refreshLive();
    return;
  }
  const request = {id, controller: new AbortController()};
  detailRead = request;
  request.result = (async () => {
    if (!current) {
      detailNotice = '';
      showDetails();
      if (liveJobId !== id) resetLive(id);
    }
    try {
      const next = await api('/api/jobs/' + id, undefined, request.controller.signal);
      if (detailRead !== request || selectedRun() !== id) return;
      jobDetail = next;
      detailNotice = '';
      scheduleElapsed();
    } catch (error) {
      if (detailRead !== request || selectedRun() !== id) return;
      if (!current || error.code === 'not_found') {
        if (error.code === 'not_found') desktopLayout?.forgetTask(id);
        jobDetail = undefined;
        detailNotice = error.code === 'not_found' ? '找不到此任务。' : error.message;
      }
    } finally {
      if (detailRead === request) {
        detailRead = undefined;
        if (selectedRun() === id) {
          showDetails();
          refreshLive();
        }
      }
    }
  })();
  return request.result;
}

function scheduleQueue(healthy) {
  clearTimeout(queueTimer);
  if (document.hidden) return;
  if (!healthy || activeCount && workerOnline) {
    queueTimer = setTimeout(() => refresh(), healthy ? 3000 : 8000);
  } else if (!desktopLayout) {
    queueTimer = setTimeout(async () => {
      try {
        const activity = await api('/api/jobs?view=summary&limit=1');
        const newest = activity.items[0];
        const marker = newest && newest.id + newest.updated_at;
        if (activity.active_count || marker !== queueMarker) await refresh();
        else scheduleQueue(true);
      } catch {
        scheduleQueue(false);
      }
    }, 45000);
  }
}

async function refreshOnce(force) {
  try {
    if (!config) {
      const revision = configRevision;
      const next = await api('/api/config');
      if (revision === configRevision) config = next;
    }
    const requestedRevision = queueRequestRevision;
    const requestedPage = queuePage;
    const query = queueArgs();
    const result = await api('/api/jobs?' + query);
    if (requestedRevision !== queueRequestRevision || requestedPage !== queuePage) return true;
    jobs = result.items;
    activeCount = result.active_count;
    workerOnline = result.worker_online !== false;
    const restart = $('restart-queue');
    if (restart) restart.hidden = workerOnline;
    nextCursor = result.next_cursor;
    if (queuePage === 0 && !query.has('q') && query.get('filter') === 'all') {
      queueMarker = jobs[0] && jobs[0].id + jobs[0].updated_at;
    }
    $('queue-prev').disabled = queuePage === 0;
    $('queue-next').disabled = !nextCursor;
    $('connection').textContent = !workerOnline ? '生产队列已停止' : desktopLayout ? '本机引擎已连接' : '本机已连接';
    $('connection').title = $('connection').textContent;
    $('connection').dataset.state = workerOnline ? 'online' : 'error';
    updateForm();
    showQueue();
    await refreshSelection(force);
    return true;
  } catch (error) {
    $('connection').textContent = '本机服务连接失败';
    $('connection').title = error.message || $('connection').textContent;
    $('connection').dataset.state = 'error';
    if (!jobs.length) {
      const message = window.fableDesktop ? error.message : '无法读取任务，请确认本机服务已启动并刷新。';
      $('queue-body').replaceChildren(element('p', message, 'empty'));
      $('queue-body').setAttribute('aria-busy', 'false');
      queueSignature = undefined;
    }
    updateForm();
    return false;
  }
}

function refresh(afterWrite = false) {
  clearTimeout(queueTimer);
  if (refreshRun) {
    if (afterWrite) refreshAgain = true;
    return refreshRun;
  }
  refreshRun = (async () => {
    let success;
    let force = afterWrite;
    do {
      refreshAgain = false;
      success = await refreshOnce(force);
      force = refreshAgain;
    } while (refreshAgain);
    return success;
  })().then(success => {
    scheduleQueue(success);
    return success;
  }).finally(() => { refreshRun = undefined; });
  return refreshRun;
}

function resetQueuePage() {
  queueRequestRevision += 1;
  queuePage = 0;
  queueCursors = [''];
  refresh(true);
}

$('queue-filter').addEventListener('change', resetQueuePage);
($('desktop-search') || $('queue-search')).addEventListener('input', () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(resetQueuePage, 220);
});
$('queue-prev').addEventListener('click', () => {
  if (queuePage > 0) {
    queuePage -= 1;
    refresh(true);
  }
});
$('queue-next').addEventListener('click', () => {
  if (nextCursor) {
    queueCursors[++queuePage] = nextCursor;
    refresh(true);
  }
});

window.addEventListener('hashchange', () => { showQueue(); refreshSelection(); });
$('refresh').addEventListener('click', async ({currentTarget: button}) => {
  button.disabled = true;
  try { await refresh(true); }
  finally { button.disabled = false; }
});
$('restart-queue')?.addEventListener('click', async ({currentTarget: button}) => {
  button.disabled = true;
  try { await api('/api/queue/restart', {}); await refresh(true); }
  catch (error) { desktopLayout.notice.textContent = error.message; }
  finally { button.disabled = false; }
});
$('clear-case').addEventListener('click', clearCase);
$('check-environment').addEventListener('click', checkEnvironment);
$('draft-environment').addEventListener('click', () => {
  if (desktopLayout) {
    $('open-settings').click();
    $('settings-environment-tab').click();
  } else $('check-environment').scrollIntoView({block: 'nearest'});
  $('check-environment').focus();
});
$('jump-to-runs')?.addEventListener('click', () => {
  runsDialog.showModal();
  refresh(true);
});
$('close-runs')?.addEventListener('click', () => runsDialog.close());
window.addEventListener('local-models-changed', () => {
  invalidateConfig();
  refresh(true);
});
window.addEventListener('cloud-settings-saved', () => {
  draftRevision += 1;
  invalidateConfig();
  field('cloud_confirmed').checked = false;
  diagnosticsSelection = undefined;
  $('environment-message').textContent = '';
  $('environment-results').hidden = true;
  refresh(true);
});
window.addEventListener('desktop-preference-changed', ({detail}) => {
  if (!['mode', 'kind', 'localModel', 'cloudModel'].includes(detail.name) || desktopLayout?.draftEdited()) return;
  applyDraftDefaults();
  updateForm();
});
document.addEventListener('visibilitychange', () => {
  clearTimeout(queueTimer);
  clearTimeout(liveTimer);
  clearTimeout(elapsedTimer);
  if (!document.hidden) refresh(true);
});
applyDraftDefaults();
refresh(true);
