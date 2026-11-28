(() => {
  const byId = id => document.getElementById(id);
  const {request, confirmAction} = window.fableClient;
  const chooser = byId('select-asset');
  const form = byId('print-form');
  const message = byId('print-message');
  const more = byId('more-print-assets');
  const reload = byId('refresh-assets');
  const downloads = byId('asset-downloads');
  const recordsHost = byId('print-records');
  const states = {awaiting_slice: '待切片检查', sliced: '切片通过', printed: '试装通过'};
  const allowedStates = new Set(['completed', ...Object.keys(states)]);
  const settingsFields = ['material', 'nozzle_mm', 'layer_height_mm'];
  const drafts = new Map();
  const notices = new Map();
  const pending = new Set();
  const idPattern = /^[a-f0-9]{32}$/;
  const linkedAsset = new URLSearchParams(location.search).get('asset') || '';
  let assets = [];
  let cursor;
  let listing = 0;
  let selection = 0;
  let requestedId = linkedAsset;
  let job;

  if (idPattern.test(linkedAsset) && byId('back-to-workbench') instanceof HTMLAnchorElement) {
    byId('back-to-workbench').href = '/#' + linkedAsset;
  }

  function make(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  function jobUrl(id) { return '/api/jobs/' + id; }

  function draft(id) {
    if (!drafts.has(id)) drafts.set(id, {notes: {}});
    return drafts.get(id);
  }

  function printableFiles(entry) {
    return entry.artifacts.filter(name => name.endsWith('.stl') || ['asset.glb', 'preview.glb'].includes(name));
  }

  function optionsFor(entry) {
    return entry.details.printing?.settings || entry.request.print || {material: 'PLA', nozzle_mm: 0.4, layer_height_mm: 0.16};
  }

  function populateChooser() {
    const options = assets.map(entry => {
      const option = make('option', entry.request.title);
      option.value = entry.id;
      return option;
    });
    const placeholder = make('option', assets.length ? '请选择资产' : '暂无已导出资产');
    placeholder.value = '';
    chooser.replaceChildren(placeholder, ...options);
    chooser.value = assets.some(entry => entry.id === requestedId) ? requestedId : '';
    chooser.disabled = !assets.length;
    more.hidden = !cursor;
  }

  function showAsset(entry, text) {
    form.hidden = true;
    downloads.hidden = true;
    downloads.replaceChildren();
    recordsHost.replaceChildren();
    message.textContent = text ?? (entry && notices.get(entry.id)) ?? '';
    if (!entry) return;
    if (entry.compatibility_error) {
      message.textContent = entry.compatibility_error;
      return;
    }
    if (!allowedStates.has(entry.status)) {
      message.textContent = '所选任务尚未完成资产导出。请选择已导出的资产。';
      return;
    }
    const files = printableFiles(entry);
    if (!files.length) {
      message.textContent = '所选任务没有可用的打印或预览文件。';
      return;
    }
    const currentDraft = draft(entry.id);
    for (const name of files) {
      const link = make('a', '下载 ' + name);
      link.href = jobUrl(entry.id) + '/artifacts/' + name;
      window.fableDesktop?.saveLink(link, name, message);
      downloads.append(link);
    }
    downloads.hidden = false;
    form.hidden = false;
    const options = currentDraft.settings || optionsFor(entry);
    for (const field of settingsFields) {
      const input = form.elements.namedItem(field);
      input.value = options[field];
      input.disabled = pending.has(entry.id);
    }
    form.querySelector('button[type="submit"]').disabled = pending.has(entry.id);
    const printing = entry.details.printing;
    const status = printing?.status || (states[entry.status] ? entry.status : '');
    const checks = printing?.checks || entry.details.checks || {};
    if (states[status]) recordsHost.append(make('h3', states[status]));
    for (const [kind, check] of Object.entries(checks)) {
      const line = make('p', (states[kind] || kind) + '  ' + check.note);
      line.className = 'task-note';
      recordsHost.append(line);
    }
    const next = {awaiting_slice: 'sliced', sliced: 'printed'}[status];
    if (!next) return;
    const mark = make('form', '');
    mark.className = 'mark-form';
    const label = make('label', next === 'sliced' ? '切片检查记录' : '实物试装记录');
    const note = make('textarea', '');
    note.required = true;
    note.maxLength = 1000;
    note.rows = 2;
    note.value = currentDraft.notes[next] || '';
    note.disabled = pending.has(entry.id);
    note.addEventListener('input', () => { currentDraft.notes[next] = note.value; });
    label.append(note);
    const submit = make('button', next === 'sliced' ? '记录切片通过' : '记录试装通过');
    submit.className = 'btn btn--secondary';
    submit.disabled = pending.has(entry.id);
    mark.append(label, submit);
    mark.addEventListener('submit', event => {
      event.preventDefault();
      save(entry.id, 'mark', {status: next, note: note.value}, () => { delete currentDraft.notes[next]; }, '已保存结果。');
    });
    recordsHost.append(mark);
  }

  async function save(id, action, body, clearDraft, success) {
    if (pending.has(id) || requestedId !== id) return;
    pending.add(id);
    selection++;
    notices.delete(id);
    showAsset(job, '正在保存…');
    try {
      const changed = await request(jobUrl(id) + '/' + action, body);
      clearDraft();
      notices.set(id, success);
      if (requestedId === id) job = changed;
    } catch (error) {
      notices.set(id, error.message);
    } finally {
      pending.delete(id);
      if (requestedId === id) showAsset(job);
    }
  }

  async function loadSelected() {
    const id = requestedId;
    const reading = ++selection;
    if (!id) {
      job = undefined;
      showAsset(null, assets.length ? '请选择要编辑的资产。' : '');
      return;
    }
    if (!idPattern.test(id)) {
      job = undefined;
      showAsset(null, '无法识别所选任务。');
      return;
    }
    if (job?.id !== id) {
      job = undefined;
      showAsset(null, '正在读取所选任务…');
    }
    try {
      const next = await request(jobUrl(id));
      if (reading !== selection || id !== requestedId) return;
      job = next;
      if (allowedStates.has(job.status) && !job.compatibility_error && !assets.some(entry => entry.id === id)) {
        assets.unshift(job);
        populateChooser();
      }
      showAsset(job);
    } catch (error) {
      if (reading !== selection || id !== requestedId) return;
      showAsset(job, error.code === 'not_found' ? '找不到所选任务，请手动选择资产。' : error.message);
    }
  }

  async function refreshAssets(preferred, append = false) {
    if (preferred !== undefined && preferred !== requestedId) {
      requestedId = preferred;
      job = undefined;
      showAsset(null, '正在读取资产…');
      selection++;
    }
    const revision = ++listing;
    reload.disabled = true;
    more.disabled = true;
    const query = new URLSearchParams({view: 'summary', filter: 'printable', limit: 50});
    if (append && cursor) query.set('cursor', cursor);
    try {
      const data = await request('/api/jobs?' + query);
      if (revision !== listing) return;
      const existing = append ? assets : [];
      assets = [...new Map([...existing, ...data.items].map(entry => [entry.id, entry])).values()];
      cursor = data.next_cursor;
      populateChooser();
      if (!pending.has(requestedId)) await loadSelected();
    } catch (error) {
      if (revision === listing) message.textContent = error.message;
    } finally {
      if (revision === listing) more.disabled = reload.disabled = false;
    }
  }

  form.addEventListener('input', () => {
    if (!job || job.id !== requestedId) return;
    draft(job.id).settings = Object.fromEntries(settingsFields.map(name => [name, form.elements.namedItem(name).value]));
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const entry = job;
    if (!entry || entry.id !== requestedId || pending.has(entry.id)) return;
    const fields = new FormData(form);
    const parameters = {material: fields.get('material'), nozzle_mm: Number(fields.get('nozzle_mm')),
      layer_height_mm: Number(fields.get('layer_height_mm'))};
    const previous = optionsFor(entry);
    const printing = entry.details.printing;
    if (Object.keys(printing?.checks || entry.details.checks || {}).length
        && settingsFields.some(key => parameters[key] !== previous[key])) {
      if (!await confirmAction('更新打印参数会重新开始切片和试装记录。', '更新打印配置', '更新')) return;
    }
    save(entry.id, 'print', parameters, () => {
      const editing = draft(entry.id);
      delete editing.settings;
      if (settingsFields.some(key => parameters[key] !== previous[key])) editing.notes = {};
    }, '已保存打印配置。');
  });
  chooser.addEventListener('change', () => { requestedId = chooser.value; loadSelected(); });
  reload.addEventListener('click', () => refreshAssets());
  more.addEventListener('click', () => refreshAssets(undefined, true));
  if (byId('desktop-printing')) {
    window.addEventListener('fablespool-printing-open', event => refreshAssets(event.detail.asset || ''));
  } else {
    refreshAssets();
  }
})();
