(() => {
  const byId = id => document.getElementById(id);
  const desktop = window.fableDesktop;
  const list = byId('repair-projects');
  const viewport = byId('repair-media');
  const search = byId('repair-search');
  const filter = byId('repair-filter');
  const unit = byId('repair-unit');
  const importButton = byId('repair-import');
  const detectButton = byId('repair-detect');
  const applyButton = byId('repair-apply');
  const form = byId('repair-controls');
  const fields = form.elements;
  const message = byId('repair-message');
  const tabs = [...byId('repair-inspector').querySelectorAll('[role="tab"]')];
  const log = byId('repair-log');
  const followLog = byId('repair-follow-log');
  const actions = new Map();
  const feedback = new Map();
  const exports = new Map();
  const cameras = new Map();
  const activeVersions = new Map();
  const markerState = new WeakMap();
  const roles = {original: '原件', candidate: '候选版', adopted: '已采用版'};
  const stageLabels = {prepare: '载入原件', inspect: '原件检测', repair: '网格修复', verify: '质量复测', output: '资产校验'};
  const stageActivities = {prepare: '正在载入原件', inspect: '正在检测原件', repair: '正在修复网格',
    verify: '正在复测结果', output: '正在校验资产'};
  const clock = new Intl.DateTimeFormat('zh-CN', {hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false});
  const markerNames = {boundary: '开口', wall: '薄壁', overhang: '悬垂'};
  const numeric = ['nozzle_mm', 'layer_mm', 'wall_mm', 'overhang_deg', 'hole_mm', 'fragment_mm',
    'voxel_mm', 'height_mm', 'p95_mm', 'max_drift_mm', 'tolerance_mm', 'bore_mm'];
  const targets = ['target_x', 'target_y', 'target_z'];
  let projects = [];
  let selectedId = '';
  let project;
  let selection = 0;
  let listing = 0;
  let loadingList = false;
  let listError = '';
  let importing = false;
  let opening = false;
  let selectedRole = 'original';
  let confirmedVersion = '';
  let viewerModule;
  let activeTab = 'params';
  let telemetry;
  let logKey = '';
  let progressTimer;
  let progressTicket = 0;
  const preference = 'fablespool.repair.';

  function store(key, value) {
    try { localStorage.setItem(preference + key, JSON.stringify(value)); } catch { /* Storage can be disabled. */ }
  }

  function read(key) {
    try { return JSON.parse(localStorage.getItem(preference + key)); } catch { return null; }
  }

  function element(tag, text, className) {
    const value = document.createElement(tag);
    value.textContent = text;
    if (className) value.className = className;
    return value;
  }

  function renderList() {
    const focused = document.activeElement?.dataset.repairId;
    const query = search.value.trim().toLocaleLowerCase('zh-CN');
    const matches = projects.filter(item => item.name.toLocaleLowerCase('zh-CN').includes(query) &&
      (filter.value === 'all' || filter.value === projectStatus(item).filter));
    list.replaceChildren(...matches.map(item => {
      const row = document.createElement('li');
      const button = element('button', '', 'run-link');
      button.type = 'button';
      button.dataset.repairId = item.id;
      if (item.id === selectedId) button.setAttribute('aria-current', 'true');
      const state = projectStatus(item.id === project?.id ? project : item);
      const glyph = element('span', state.filter === 'active' ? '◌' : '◇', 'run-symbol');
      glyph.setAttribute('aria-hidden', 'true');
      button.title = item.name + ' · ' + state.text;
      const status = element('span', state.list || state.text, 'run-status');
      status.dataset.tone = state.tone === 'error' ? 'alert' : state.tone || '';
      button.append(glyph, element('strong', item.name), status);
      row.append(button);
      return row;
    }));
    if (focused) [...list.querySelectorAll('button')].find(button => button.dataset.repairId === focused)
      ?.focus({preventScroll: true});
    list.setAttribute('aria-busy', String(loadingList));
    const empty = byId('repair-list-empty');
    empty.dataset.tone = listError ? 'error' : '';
    empty.textContent = listError || (matches.length ? '' : loadingList ? '正在读取项目…'
      : query || filter.value !== 'all' ? '没有匹配的修复项目。' : '暂无修复项目。');
  }

  function projectStatus(item) {
    if (!item) return {text: opening ? '正在读取项目' : importing ? '正在导入模型' : '等待导入'};
    const action = actions.get(item.id);
    if (action || item.operation?.state === 'running') {
      const stage = item.id === selectedId ? telemetry?.events?.at(-1)?.stage : '';
      return {text: (action === 'adopt' && '正在采用候选') || (action === 'rollback' && '正在恢复版本') ||
        (action === 'trial' && '正在保存记录') || stageActivities[stage] || '正在准备处理', filter: 'active', tone: 'active'};
    }
    if (item.operation?.state === 'failed' || feedback.get(item.id)?.processingFailed) {
      return {text: '处理失败 · 可重试', filter: 'attention', tone: 'error'};
    }
    if (item.candidate) {
      if (item.versions?.candidate?.report.adoption?.blocking?.length) {
        return {text: '复测未通过 · 待调整', list: '待调整', filter: 'attention', tone: 'error'};
      }
      return {text: '修复完成 · 候选待复核', list: '待复核', filter: 'attention'};
    }
    if (item.result) return {text: '修复完成 · 已采用', list: '已采用', filter: 'done', tone: 'active'};
    if (item.latest) return {text: '检测完成 · 待修复', list: '待修复', filter: 'attention'};
    return {text: '等待检测或修复', filter: 'attention'};
  }

  function showTab(name) {
    const target = byId('repair-tab-' + name);
    if (!target || target.disabled) return;
    const changed = activeTab !== name;
    activeTab = name;
    for (const tab of tabs) {
      const selected = tab === target;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      byId(tab.getAttribute('aria-controls')).hidden = !selected;
    }
    if (name === 'log' && followLog.checked) log.scrollTop = log.scrollHeight;
    if (changed) render();
  }

  function openTab(name) {
    showTab(name);
    window.dispatchEvent(new CustomEvent('fablespool-repair-inspector', {detail: name}));
  }

  function renderTelemetry() {
    const action = actions.get(selectedId);
    const processing = action === 'apply' || action === 'analyze';
    const pending = processing && !telemetry;
    const operation = telemetry || (!pending && project?.operation);
    const state = pending ? 'running' : operation?.state;
    const steps = (operation?.action || action) === 'analyze' ? ['prepare', 'inspect', 'output'] : Object.keys(stageLabels);
    const current = operation?.events?.at(-1)?.stage;
    const currentIndex = steps.indexOf(current);
    const done = Number(state === 'completed' ? steps.length : Math.max(0, currentIndex));
    const percent = Math.round(done * 100 / steps.length);
    const status = projectStatus(project);
    const label = byId('repair-workflow-state');
    if (label.textContent !== status.text) label.textContent = status.text;
    const dock = byId('repair-dock-state');
    if (dock.textContent !== status.text) dock.textContent = status.text;
    label.dataset.tone = status.tone || '';
    byId('repair-flow-heading').textContent = steps.length === 3 ? '原件检测流程' : '模型修复流程';
    byId('repair-progress').value = percent;
    byId('repair-percent').textContent = percent + '%';
    const end = operation?.finished ? Date.parse(operation.finished) : state === 'running' ? Date.now() : NaN;
    const seconds = Math.max(0, Math.floor((end - Date.parse(operation?.started)) / 1000));
    byId('repair-elapsed').textContent = Number.isFinite(seconds)
      ? [Math.floor(seconds / 60), seconds % 60].map(value => String(value).padStart(2, '0')).join(':')
      : operation ? '—' : '00:00';
    const timeline = byId('repair-steps');
    const stepKey = [steps.length, current, state].join(':');
    if (timeline.dataset.key !== stepKey) {
      timeline.dataset.key = stepKey;
      timeline.style.setProperty('--repair-step-count', steps.length);
      timeline.replaceChildren(...steps.map((key, index) => {
        const row = document.createElement('li');
        if (index < done) row.dataset.completed = '';
        if (index === currentIndex && state === 'running') row.setAttribute('aria-current', 'step');
        if (index === currentIndex && state === 'failed') row.dataset.blocked = '';
        const marker = element('span', '', 'step-index');
        marker.setAttribute('aria-hidden', 'true');
        row.append(marker, element('span', stageLabels[key]));
        return row;
      }));
    }
    const entries = operation?.events || [];
    const nextKey = [operation?.id, entries.at(-1)?.id, entries.length, state].join(':');
    if (nextKey !== logKey) {
      logKey = nextKey;
      const previousTop = log.scrollTop;
      log.replaceChildren(...entries.map(item => {
        const row = document.createElement('li');
        row.dataset.level = item.level;
        const time = element('time', clock.format(new Date(item.at)));
        time.dateTime = item.at;
        row.append(time, element('strong', stageLabels[item.stage] || '修复'), element('p', item.message));
        return row;
      }));
      if (state === 'failed' && operation?.message && entries.at(-1)?.level !== 'error') {
        const row = document.createElement('li');
        row.dataset.level = 'error';
        row.append(element('strong', '处理失败'), element('p', operation.message));
        log.append(row);
      }
      byId('repair-log-empty').hidden = log.childElementCount > 0;
      byId('repair-log-empty').textContent = state === 'running' ? '正在等待引擎记录…'
        : operation ? '这次运行没有阶段日志。' : '开始处理后显示各阶段日志。';
      log.scrollTop = activeTab === 'log' && followLog.checked ? log.scrollHeight : previousTop;
    }
  }

  async function readProgress(id) {
    try { return await desktop.request('/api/repair/' + id + '/progress'); } catch { return null; }
  }

  function stopProgress() {
    clearTimeout(progressTimer);
    ++progressTicket;
  }

  function watchProgress(id, previous = '') {
    stopProgress();
    const ticket = progressTicket;
    async function poll() {
      const operation = await readProgress(id);
      if (ticket !== progressTicket || selectedId !== id) return;
      if (operation && operation.id !== previous) telemetry = operation;
      renderTelemetry();
      if (project && !actions.has(id) && operation && operation.state !== 'running') {
        await select(id);
      } else {
        progressTimer = setTimeout(poll, 300);
      }
    }
    void poll();
  }

  async function refreshList() {
    const ticket = ++listing;
    loadingList = true;
    listError = '';
    renderList();
    try {
      const items = await desktop.request('/api/repair');
      if (ticket === listing) projects = items;
    } catch (error) {
      if (ticket === listing) listError = error.message;
    } finally {
      if (ticket === listing) {
        loadingList = false;
        renderList();
      }
    }
  }

  function renderPreview(url, hint, inspection) {
    if (!url) {
      const previous = viewport.firstElementChild;
      if (previous?.tagName === 'P') previous.textContent = hint;
      else viewport.replaceChildren(element('p', hint));
      return;
    }
    let viewer = viewport.firstElementChild;
    if (viewer?.getAttribute('src') === url) {
      renderMarkers(viewer, inspection);
      return;
    }
    viewer = document.createElement('model-viewer');
    viewer.setAttribute('src', url);
    viewer.setAttribute('alt', project.name + '的' + roles[selectedRole] + '三维预览');
    viewer.setAttribute('camera-controls', '');
    viewer.setAttribute('touch-action', 'pan-y');
    viewer.setAttribute('interaction-prompt', 'none');
    viewer.setAttribute('loading', 'eager');
    const id = selectedId;
    const camera = cameras.get(id) || read('camera.' + id);
    if (camera) {
      viewer.setAttribute('camera-orbit', camera.orbit);
      viewer.setAttribute('field-of-view', camera.fov);
    }
    viewer.addEventListener('camera-change', ({detail}) => {
      if (detail?.source !== 'user-interaction') return;
      const orbit = viewer.getCameraOrbit();
      cameras.set(id, {orbit: orbit.theta + 'rad ' + orbit.phi + 'rad auto', fov: viewer.getFieldOfView() + 'deg'});
    });
    renderMarkers(viewer, inspection);
    const previewError = () => {
      if (viewer.isConnected) viewport.replaceChildren(element('p', '无法加载预览，请重新检测模型。'));
    };
    viewer.addEventListener('error', previewError, {once: true});
    viewport.replaceChildren(viewer);
    viewerModule ||= import('/vendor/model-viewer.min.js').catch(error => {
      viewerModule = null;
      throw error;
    });
    viewerModule.catch(previewError);
  }

  function renderMarkers(viewer, inspection) {
    const markers = byId('repair-markers').checked ? inspection?.markers : null;
    if (markerState.get(viewer) === markers) return;
    markerState.set(viewer, markers);
    viewer.replaceChildren();
    for (const [index, marker] of (markers || []).entries()) {
      const [x, y, z] = marker.position_m;
      const button = element('button', '•', 'repair-marker');
      button.type = 'button';
      button.slot = 'hotspot-' + index;
      button.dataset.position = x + 'm ' + z + 'm ' + -y + 'm';
      button.dataset.kind = marker.kind;
      button.title = [markerNames[marker.kind], marker.part, marker.value_mm == null ? null : marker.value_mm + ' mm']
        .filter(Boolean).join(' · ');
      button.setAttribute('aria-label', button.title);
      viewer.append(button);
    }
  }

  function options() {
    const value = Object.fromEntries(['mode', 'unit', 'material', 'orientation', 'priority'].map(name => [name, fields[name].value]));
    for (const name of numeric) if (fields[name].value !== '') value[name] = fields[name].valueAsNumber ?? Number(fields[name].value);
    value.steps = [...fields.steps].filter(input => input.checked).map(input => input.value);
    value.target_mm = targets.map(name => fields[name].value === '' ? null : fields[name].valueAsNumber);
    return value;
  }

  function loadOptions() {
    form.reset();
    const data = {...read('defaults'), ...project.report?.options, ...read('draft.' + selectedId)};
    for (const name of [...numeric, 'mode', 'unit', 'material', 'orientation', 'priority']) {
      if (data[name] == null) continue;
      fields[name].value = name === 'nozzle_mm' ? Number(data[name]).toFixed(1) : data[name];
    }
    const design = project.design?.parameters;
    const locked = [design?.length_mm, design?.width_mm,
      design?.height_mm ?? (project.sources?.length === 1 ? design?.height_mm_including_base : undefined)];
    targets.forEach((name, index) => {
      fields[name].value = locked[index] ?? data.target_mm?.[index] ?? '';
      fields[name].readOnly = locked[index] != null;
    });
    fields.tolerance_mm.readOnly = design?.tolerance_mm != null;
    if (fields.tolerance_mm.readOnly) fields.tolerance_mm.value = design.tolerance_mm;
    fields.bore_mm.readOnly = Boolean(design?.hole_mm);
    if (fields.bore_mm.readOnly) fields.bore_mm.value = design.hole_mm;
    if (project.source_job || !['stl', 'obj'].includes(project.format)) unit.value = 'mm';
    if (data.steps) [...fields.steps].forEach(input => { input.checked = data.steps.includes(input.value); });
  }

  function reportSection(title) {
    const section = document.createElement('section');
    section.append(element('h3', title));
    byId('repair-findings').append(section);
    return section;
  }

  const dimensions = values => values.map(value => Number(value).toFixed(3).replace(/\.?0+$/, '')).join(' × ') + ' mm';
  const direction = item => item.axis + (item.sign === 1 ? '+' : '-');

  function renderReport(report, current) {
    const findings = byId('repair-findings');
    findings.hidden = !current;
    findings.replaceChildren();
    if (!current) return;
    const before = report.before;
    const topology = reportSection('网格与尺寸');
    const rows = [
      ['尺寸 X × Y × Z', dimensions(current.dimensions_mm)],
      ['三角面', current.triangles, before.triangles],
      ['连通部件', current.components, before.components],
      ['边界边', current.boundary_edges, before.boundary_edges, '必要'],
      ['非流形边', current.nonmanifold_edges, before.nonmanifold_edges, '必要'],
      ['非流形顶点', current.nonmanifold_vertices, before.nonmanifold_vertices, '必要'],
      ['重复 / 退化面', current.duplicates + current.degenerate_faces, before.duplicates + before.degenerate_faces, '必要'],
      ['法线不一致 / 反向壳体', current.inconsistent_normals + Number(current.flipped_shell),
        before.inconsistent_normals + Number(before.flipped_shell), '必要'],
      ['自相交或壳体重叠', current.self_intersections, before.self_intersections, '必要'],
      ['孤立顶点', current.loose_vertices, before.loose_vertices],
    ];
    const measurements = report.after && selectedRole !== 'original' ? report.after.measurements : before.measurements;
    const bore = report.after && selectedRole !== 'original' ? report.after.bore : before.bore;
    if (measurements?.target_mm.some(value => value != null)) {
      const deviations = measurements.deviation_mm.map((value, axis) => value == null ? ''
        : 'XYZ'[axis] + ' ' + value.toFixed(3) + ' mm').filter(Boolean);
      rows.push(['尺寸公差', (measurements.dimensions_passed ? '通过' : '失败') + ' · ' + deviations.join(' / ') +
        ' · ±' + measurements.tolerance_mm + ' mm']);
    }
    if (bore) rows.push(['功能通孔', (bore.passed ? '通过' : '失败') + ' · ' + (bore.open ? '贯通' : '轴向受阻') +
      ' · 目标 ' + bore.target_mm + ' mm' + (bore.sampled_diameters_mm.length ? ' · 实测 ' +
      Math.min(...bore.sampled_diameters_mm).toFixed(3) + '–' + Math.max(...bore.sampled_diameters_mm).toFixed(3) + ' mm' : '')]);
    const dl = document.createElement('dl');
    dl.className = 'repair-findings';
    dl.append(...rows.map(([label, value, was, critical]) => {
      const row = document.createElement('div');
      const display = value == null ? '未测' : critical ? (value ? '失败 · ' : '通过 · ') + value : String(value);
      const delta = selectedRole !== 'original' && was != null && value !== was ? '（原件 ' + was + '）' : '';
      const dd = element('dd', display + delta);
      if (critical && value) dd.dataset.tone = 'error';
      row.append(element('dt', label), dd);
      return row;
    }));
    topology.append(dl);
    if (current.parts?.length) {
      const parts = document.createElement('details');
      parts.append(element('summary', '部件检查 · ' + current.parts.length));
      const list = element('ul', '', 'repair-notes');
      for (const part of current.parts) list.append(element('li', part.name + ' · ' + dimensions(part.dimensions_mm) +
        ' · 开口 ' + part.openings + ' · 非流形边 ' + part.nonmanifold_edges));
      parts.append(list);
      topology.append(parts);
    }
    if (selectedRole !== 'original' && report.surface) {
      const comparison = reportSection('修复前后');
      comparison.append(element('p', '设计坐标尺寸差 ' + dimensions(report.dimension_change_mm)));
      const parts = Object.values(report.surface.components);
      const p95 = Math.max(...parts.flatMap(row => [row.source_to_candidate.p95_mm,
        row.candidate_to_source.conserved_p95_mm ?? row.candidate_to_source.p95_mm]));
      const max = Math.max(...parts.flatMap(row => [row.source_to_candidate.max_sample_mm,
        row.candidate_to_source.conserved_max_mm ?? row.candidate_to_source.max_sample_mm]));
      comparison.append(element('p', '保形采样 ' + (report.surface.passed ? '通过' : '需复核') + ' · P95 ' +
        p95.toFixed(3) + ' / ' + report.surface.p95_limit_mm + ' mm · 最大 ' + max.toFixed(3) +
        ' / ' + report.surface.max_sample_limit_mm + ' mm'));
      const list = element('ul', '', 'repair-notes');
      for (const part of report.operations) {
        list.append(element('li', part.part + ' · 合并顶点 ' + part.merged_vertices + ' · 清理面 ' + part.removed_faces +
          ' · 封洞 ' + part.filled_holes + ' · 移除碎片 ' + part.removed_fragments + (part.remeshed ? ' · 已重建' : '')));
      }
      comparison.append(list);
      if (report.placement) comparison.append(element('p', '已应用 ' + report.placement.direction + ' 朝上'));
    }
    const printer = reportSection('A1 打印建议');
    printer.append(element('p', (current.fits_a1 ? '成型空间通过' : '超出 256 mm · ' +
      current.dimensions_mm.flatMap((value, index) => value > 256 ? ['XYZ'[index]] : []).join(' / ')) +
      ' · ' + (report.options.material || 'PLA') + ' · ' + report.options.nozzle_mm + ' mm 喷嘴'));
    const wall = current.wall;
    const thin = wall?.thin_samples || 0;
    printer.append(element('p', wall?.samples ? (thin ? '需注意 · ' + thin + ' 处薄壁采样，最薄 ' + wall.min_mm + ' mm'
      : '通过 · 采样未发现低于 ' + report.options.wall_mm + ' mm 的壁厚') +
      '（' + wall.samples + ' 点）' : '薄壁未测 · ' + (wall?.reason || '需要可测量的闭合网格。')));
    const orientation = current.orientation;
    const suggested = orientation.suggested;
    const line = option => direction(option) + ' · 悬垂 ' + option.overhang_pct + '% · 接触 ' + option.contact_mm2 + ' mm²';
    printer.append(element('p', '当前 ' + line(orientation.current)), element('p', '建议 ' + line(suggested)));
    if (orientation.choices) {
      const choices = document.createElement('details');
      choices.append(element('summary', '比较摆放方向'));
      const list = element('ul', '', 'repair-notes');
      for (const choice of orientation.choices) list.append(element('li', line(choice) + ' · ' + dimensions(choice.dimensions_mm)));
      choices.append(list);
      printer.append(choices);
    }
    if (selectedRole === 'original' && direction(suggested) !== 'Z+') {
      const pick = element('button', '在下次修复应用建议方向', 'btn btn--secondary');
      pick.type = 'button';
      pick.disabled = actions.has(selectedId);
      pick.addEventListener('click', () => {
        fields.orientation.value = direction(suggested);
        store('draft.' + selectedId, options());
        fields.orientation.focus();
      });
      printer.append(pick);
    }
    const advice = [thin ? '核对薄壁能否生成连续路径。' : '', orientation.current.overhang_pct ?
      '检查悬垂、桥接与支撑接触。' : '', orientation.current.contact_mm2 < 5 ?
      '首层接触较少，试用其他放置方向或在切片时考虑裙边。' : ''];
    printer.append(element('p', '切片复核时检查打印板边界、模型摆放和层预览。' + advice.join('') +
      ' 尺寸、孔径与象脚补偿以同配置校准件为准。'));
  }

  function render() {
    const active = actions.get(selectedId);
    const busy = Boolean(active || project?.operation?.state === 'running');
    const before = project?.report?.before;
    const needsUnits = !project?.source_job && ['stl', 'obj'].includes(project?.format);
    const stale = Boolean(before && needsUnits && unit.value !== project.report.options?.unit);
    const source = byId('repair-source');
    window.dispatchEvent(new CustomEvent('fablespool-repair-caption', {detail: project?.name || ''}));
    source.hidden = !project;
    if (project) {
      byId('repair-source-label').textContent = (project.source_job ? '来自生成任务' : '本机导入') +
        ' · ' + (project.source_name || 'original.' + project.format) +
        (project.design && !project.design.finished_mesh ? ' · 源几何 · ' + project.design.status : '');
      const bytes = project.source_bytes;
      byId('repair-source-size').textContent = bytes < 1024 ? bytes + ' B' : bytes < 1024 * 1024
        ? (bytes / 1024).toFixed(1) + ' KiB' : (bytes / (1024 * 1024)).toFixed(2) + ' MiB';
    }
    byId('repair-source-job').hidden = !project?.source_job;
    byId('repair-controls').hidden = !project;
    byId('repair-params-empty').hidden = Boolean(project);
    byId('repair-unit-setting').hidden = !needsUnits;
    byId('repair-config').disabled = busy;
    detectButton.disabled = applyButton.disabled = busy;
    detectButton.hidden = !project || (activeTab !== 'params' && Boolean(project.result || project.candidate));
    applyButton.hidden = !project || (activeTab !== 'params' && Boolean(project.result || project.candidate) && !busy);
    detectButton.textContent = active === 'analyze' ? '正在检测…' : before ? '重新检测' : '检测模型';
    applyButton.textContent = active === 'apply' ? '正在修复…' : fields.mode.value === 'auto' ? '自动修复' : '开始修复';
    viewport.setAttribute('aria-busy', String(opening || busy));
    importButton.disabled = importing;
    byId('repair-import-label').textContent = importing ? '正在导入…' : '导入模型';
    byId('repair-dock-import').hidden = Boolean(project);
    byId('repair-dock-import').disabled = importing;
    byId('repair-tab-log').disabled = !project || !(project.operation || telemetry || active);
    byId('repair-show-log').hidden = byId('repair-tab-log').disabled;
    byId('repair-edit-params').hidden = !project || busy || activeTab === 'params';
    byId('repair-dock-export').hidden = !project?.result || busy || Boolean(project.candidate) || activeTab === 'params';
    byId('repair-dock-export').disabled = exports.has(selectedId);
    const status = projectStatus(project);
    byId('repair-dock-state').textContent = status.text;
    byId('repair-assets-state').textContent = project ? status.text : '模型检查和导出结果将在这里显示。';
    const note = feedback.get(selectedId);
    const failed = project?.operation?.state === 'failed';
    message.dataset.tone = note?.error || (!note && failed) ? 'error' : '';
    message.textContent = note?.text || (busy ? '' : failed ? project.operation.message
      : stale ? '输入单位已调整，请重新检测或修复。'
      : opening ? '正在读取修复项目…' : before ? '' : project ? '开始检测后可查看原件预览。' : '');

    if (!project?.preview?.[selectedRole]) selectedRole = 'original';
    const versions = byId('repair-versions');
    versions.hidden = !project?.preview?.original;
    for (const button of versions.querySelectorAll('[data-version]')) {
      button.disabled = !project?.preview?.[button.dataset.version];
      button.setAttribute('aria-pressed', String(button.dataset.version === selectedRole));
    }
    const report = project?.versions?.[selectedRole]?.report;
    const current = selectedRole === 'original' ? report?.before : report?.placement?.metrics || report?.after;
    const url = project?.preview?.[selectedRole] && desktop.mediaUrl(project.preview[selectedRole]);
    const hint = opening ? '正在读取模型…' : busy ? '正在准备模型预览…'
      : project ? '检测完成后显示原件。' : '导入 STL、OBJ、GLB 或 3MF 模型后预览。';
    renderPreview(url, hint, current);
    byId('repair-view-label').textContent = url ? roles[selectedRole] + '预览' : project ? '等待预览' : '等待导入';
    renderReport(report, current);

    const gate = project?.versions?.candidate?.report.adoption;
    const checklist = byId('repair-gate');
    byId('repair-adoption').hidden = !gate;
    checklist.replaceChildren(...(gate ? [...gate.blocking.map(text => element('li', '失败 · ' + text)),
      ...gate.review.map(text => element('li', '需复核 · ' + text)),
      ...(gate.automatic ? [element('li', '复测通过，可以采用。')] : [])] : []));
    const needsReview = !gate?.blocking.length && gate?.review.length > 0;
    byId('repair-confirm-row').hidden = !needsReview;
    byId('repair-confirm').checked = Boolean(project?.candidate && confirmedVersion === project.candidate);
    byId('repair-adopt').hidden = !gate || busy || activeTab === 'params';
    byId('repair-adopt').disabled = busy || !gate || gate.blocking.length > 0 || (needsReview && !byId('repair-confirm').checked);
    byId('repair-rollback').hidden = !project?.previous?.length;
    byId('repair-rollback').disabled = busy;

    byId('repair-delivery').hidden = !project;
    byId('repair-export-stl').disabled = !project?.result || exports.has(selectedId);
    const delivered = project?.versions?.adopted?.report;
    byId('repair-export-3mf').hidden = !delivered?.['3mf'];
    byId('repair-export-3mf').disabled = exports.has(selectedId);
    byId('repair-export-parts').hidden = !(delivered?.print_parts > 1);
    byId('repair-export-parts').disabled = exports.has(selectedId);
    byId('repair-export-backup').disabled = exports.has(selectedId);
    byId('repair-export-note').textContent = project?.result
      ? '导出采用版。保留独立 ZIP，便于日后复核原件和处理参数。' : '采用候选后可导出 STL。可随时备份原件和已有报告。';
    const saved = exports.get(selectedId) || read('export.' + selectedId);
    byId('repair-export-message').textContent = saved?.text || '';
    byId('repair-export-message').dataset.tone = saved?.error ? 'error' : '';
    byId('repair-trial').hidden = !project?.result;
    byId('repair-trial-list').replaceChildren(...(project?.trials || []).filter(trial => trial.version === project.result)
      .slice().reverse().map(trial => element('li', (trial.stage === 'a1' ? 'A1 实机' : '切片复核') +
        ' · ' + (trial.result === 'pass' ? '通过' : '待调整') + (trial.note ? ' · ' + trial.note : ''))));
    renderTelemetry();
  }

  async function process(action, body, silent = false) {
    const id = selectedId;
    if (!project || actions.has(id)) return false;
    const processing = action === 'apply' || action === 'analyze';
    const previous = project.operation?.id;
    actions.set(id, action);
    feedback.delete(id);
    if (processing) telemetry = null;
    render();
    renderList();
    if (processing) {
      if (!silent) openTab('log');
      watchProgress(id, previous);
    }
    try {
      await desktop.request('/api/repair/' + id + '/' + action, body);
      const role = action === 'apply' ? 'candidate' : action === 'adopt' || action === 'rollback' ? 'adopted' : null;
      if (role) activeVersions.set(id, role);
      if (selectedId === id) {
        const ticket = selection;
        const [updated, operation] = await Promise.all([desktop.request('/api/repair/' + id), readProgress(id)]);
        if (ticket === selection) {
          project = updated;
          telemetry = operation;
          if (role) selectedRole = updated.preview[role] ? role : 'adopted';
          if (processing) {
            if (silent) showTab('params');
            else openTab('assets');
          }
        }
      }
      feedback.set(id, {text: {analyze: '', apply: '',
        adopt: '已采用候选。', rollback: '已恢复上一采用版。', trial: '已保存验收记录。'}[action]});
      return true;
    } catch (error) {
      feedback.set(id, {error: true, text: error.message, processingFailed: processing});
      if (processing && selectedId === id) {
        const ticket = selection;
        const operation = await readProgress(id);
        if (ticket === selection) {
          telemetry = operation && operation.id !== previous ? operation : {state: 'failed', action, message: error.message};
          if (operation && operation.id !== previous) project.operation = operation;
          openTab('log');
        }
      }
      return false;
    } finally {
      actions.delete(id);
      if (processing && selectedId === id) stopProgress();
      render();
      void refreshList();
    }
  }

  function start(action) {
    if (!form.checkValidity()) openTab('params');
    if (form.reportValidity()) void process(action, options());
  }

  async function select(id) {
    const ticket = ++selection;
    stopProgress();
    selectedId = id;
    project = null;
    telemetry = null;
    opening = true;
    store('last', id);
    renderList();
    render();
    try {
      const [selected, operation] = await Promise.all([desktop.request('/api/repair/' + id), readProgress(id)]);
      if (ticket !== selection) return;
      project = selected;
      telemetry = operation;
      selectedRole = activeVersions.get(id) || (selected.candidate ? 'candidate' : selected.result ? 'adopted' : 'original');
      if (!selected.preview[selectedRole]) selectedRole = selected.result ? 'adopted' : 'original';
      loadOptions();
      byId('repair-tab-log').disabled = !(selected.operation || telemetry || actions.has(id));
      showTab(selected.operation?.state === 'running' || selected.operation?.state === 'failed' || actions.has(id)
        ? 'log' : selected.candidate || selected.result ? 'assets' : 'params');
    } catch (error) {
      if (ticket === selection) feedback.set(id, {error: true, text: error.message});
    } finally {
      if (ticket === selection) {
        opening = false;
        render();
      }
    }
    if (ticket === selection && project && !project.preview?.original && !project.operation) {
      await process('analyze', options(), true);
    }
    if (ticket === selection && project?.operation?.state === 'running' && !actions.has(id)) {
      watchProgress(id);
    }
  }

  async function open() {
    const ticket = selection;
    await refreshList();
    if (ticket !== selection || selectedId || !projects.length) return;
    let previous = read('last');
    try { previous ||= localStorage.getItem('fablespool.layout.last-repair'); } catch { /* Optional legacy preference. */ }
    const item = projects.find(row => row.id === previous) || projects[0];
    await select(item.id);
  }

  async function receive(id) {
    void refreshList();
    await select(id);
  }

  async function save(kind, suffix) {
    const id = selectedId;
    if (!project || exports.has(id)) return;
    const version = project.result ? '/' + project.result : '';
    const route = '/api/repair/' + id + version + '/' + kind;
    const filename = project.name.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').replace(/[ .]+$/, '') || '模型';
    const show = (text, error = false) => {
      exports.set(id, {text, error});
      if (selectedId === id) render();
    };
    show('正在选择保存位置…');
    try {
      const result = await desktop.saveAsset(route, filename + suffix, () => show('正在校验并保存…'));
      store('export.' + id, result ? {text: '已保存至 ' + result.path} : null);
    } catch (error) {
      store('export.' + id, {text: error.message, error: true});
    } finally {
      exports.delete(id);
      render();
    }
  }

  importButton.addEventListener('click', async () => {
    if (importing) return;
    importing = true;
    const id = selectedId;
    feedback.delete(id);
    render();
    try {
      const imported = await desktop.importRepair();
      if (imported && document.body.dataset.area === 'repair') await receive(imported.id);
      else if (imported) void refreshList();
    } catch (error) {
      feedback.set(id, {error: true, text: error.message});
    } finally {
      importing = false;
      render();
    }
  });
  list.addEventListener('click', event => {
    const id = event.target.closest('[data-repair-id]')?.dataset.repairId;
    if (id) void select(id);
  });
  search.addEventListener('input', renderList);
  filter.addEventListener('change', renderList);
  byId('repair-refresh').addEventListener('click', refreshList);
  byId('repair-dock-import').addEventListener('click', () => importButton.click());
  byId('repair-show-log').addEventListener('click', () => openTab('log'));
  byId('repair-edit-params').addEventListener('click', () => openTab('params'));
  byId('repair-dock-export').addEventListener('click', () => void save('model.stl', '.stl'));
  followLog.addEventListener('change', () => { if (followLog.checked) log.scrollTop = log.scrollHeight; });
  for (const tab of tabs) {
    tab.addEventListener('click', () => showTab(tab.id.replace('repair-tab-', '')));
    tab.addEventListener('keydown', event => {
      const choices = tabs.filter(choice => !choice.disabled);
      const index = choices.indexOf(tab);
      const next = {ArrowLeft: (index - 1 + choices.length) % choices.length,
        ArrowRight: (index + 1) % choices.length, Home: 0, End: choices.length - 1}[event.key];
      if (next === undefined) return;
      event.preventDefault();
      choices[next].click();
      choices[next].focus();
    });
  }
  form.addEventListener('change', () => {
    store('draft.' + selectedId, options());
    feedback.delete(selectedId);
    render();
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    start('apply');
  });
  form.addEventListener('invalid', () => openTab('params'), true);
  byId('repair-defaults').addEventListener('click', () => {
    if (!form.reportValidity()) return;
    const { target_mm, height_mm, bore_mm, orientation, ...defaults } = options();
    store('defaults', defaults);
    feedback.set(selectedId, {text: '已保存新项目的默认设置。'});
    render();
  });
  detectButton.addEventListener('click', () => start('analyze'));
  byId('repair-versions').addEventListener('click', event => {
    const role = event.target.closest('[data-version]')?.dataset.version;
    if (!role) return;
    selectedRole = role;
    activeVersions.set(selectedId, role);
    render();
  });
  byId('repair-markers').addEventListener('change', render);
  byId('repair-confirm').addEventListener('change', event => {
    confirmedVersion = event.target.checked ? project?.candidate : '';
    render();
  });
  byId('repair-adopt').addEventListener('click', () => void process('adopt',
    {version: project.candidate, confirmed: confirmedVersion === project.candidate}));
  byId('repair-rollback').addEventListener('click', () => void process('rollback', {version: project.result}));
  byId('repair-export-stl').addEventListener('click', () => void save('model.stl', '.stl'));
  byId('repair-export-3mf').addEventListener('click', () => void save('model.3mf', '.3mf'));
  byId('repair-export-parts').addEventListener('click', () => void save('parts.zip', ' 分件.zip'));
  byId('repair-export-backup').addEventListener('click', () => void save('backup', ' 修复备份.zip'));
  byId('repair-source-job').addEventListener('click', event => {
    event.preventDefault();
    if (project?.source_job) window.dispatchEvent(new CustomEvent('fablespool-repair-source', {detail: project.source_job}));
  });
  byId('repair-trial-form').addEventListener('submit', async event => {
    event.preventDefault();
    const id = selectedId;
    const values = Object.fromEntries(new FormData(event.target));
    if (await process('trial', {...values, version: project.result}) && selectedId === id) event.target.reset();
  });
  window.addEventListener('pagehide', () => {
    for (const [id, camera] of cameras) store('camera.' + id, camera);
  });
  window.addEventListener('fablespool-repair-open', open);
  window.fableRepair = {select: receive, showTab};
  render();
})();
