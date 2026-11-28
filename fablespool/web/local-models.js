(() => {
  const dialog = $('cloud-settings');
  const modelTabs = $('model-tabs');
  const tabs = modelTabs ? [...modelTabs.querySelectorAll('[role="tab"]')] : [];
  const list = $('local-models-list');
  const notice = $('model-download-message');
  const source = $('model-source');
  const endpoint = '/api/local-models';
  const statusLabels = {
    ready: '已下载', missing: '待下载', paused: '已暂停', downloading: '下载中',
    pausing: '正在暂停', verifying: '正在校验', failed: '下载中断', conflict: '同名文件待处理',
    unavailable: '目录不可用',
  };
  const activeStates = ['downloading', 'pausing', 'verifying'];
  const entries = new Map();
  let loading = false;
  let pollingTimer;
  const panel = $('model-local-panel');
  const {confirmAction} = window.fableClient;
  let installSignature;
  let sources = {};

  function visible() {
    return !document.hidden && dialog.open && !panel.closest('[hidden]');
  }

  function selectTab(tab) {
    for (const candidate of tabs) {
      const selected = candidate === tab;
      candidate.tabIndex = selected ? 0 : -1;
      candidate.setAttribute('aria-selected', String(selected));
      $(candidate.getAttribute('aria-controls')).hidden = !selected;
    }
    refresh();
  }

  for (const tab of tabs) tab.addEventListener('click', () => selectTab(tab));
  modelTabs?.addEventListener('keydown', (event) => {
    const index = tabs.indexOf(event.target);
    if (index === -1) return;
    const target = {
      ArrowLeft: (index - 1 + tabs.length) % tabs.length, ArrowRight: (index + 1) % tabs.length,
      Home: 0, End: tabs.length - 1,
    }[event.key];
    if (target === undefined) return;
    event.preventDefault();
    selectTab(tabs[target]);
    tabs[target].focus();
  });

  function size(bytes) {
    return bytes >= 1e9 ? String((bytes / 1e9).toFixed(2)) + ' GB' :
      bytes >= 1e6 ? String((bytes / 1e6).toFixed(1)) + ' MB' : String(Math.round(bytes / 1000)) + ' KB';
  }

  function rowFor(model) {
    const row = element('li', '', 'settings-provider model-entry');
    const caption = element('div');
    const title = element('h4');
    const spec = element('p', '', 'help');
    const state = element('span', '', 'model-state');
    const progress = element('progress', '', 'model-progress');
    const detail = element('p', '', 'help');
    const checks = element('p', '', 'help model-readiness');
    const buttons = element('div', '', 'model-actions');
    const manage = element('button', '下载', 'btn btn--secondary');
    const remove = element('button', '删除', 'btn btn--secondary');
    const probe = element('button', '检查环境', 'btn btn--secondary');
    const smoke = element('button', '试跑', 'btn btn--secondary');
    manage.type = remove.type = probe.type = smoke.type = 'button';
    caption.append(title, spec);
    const header = element('div', '', 'model-entry-head');
    if (modelTabs) {
      buttons.append(state, manage, remove, probe, smoke);
      header.append(caption, buttons);
      row.append(header, checks, progress, detail);
    } else {
      header.append(caption, state);
      buttons.append(manage, remove, probe, smoke);
      row.append(header, checks, progress, detail, buttons);
    }
    const entry = { row, title, spec, state, progress, detail, checks, manage, remove, probe, smoke, model, pending: false };
    manage.addEventListener('click', () => {
      if (entry.model.state === 'downloading') execute(entry, 'pause');
      else execute(entry, 'download', {source: source.value || 'auto'});
    });
    remove.addEventListener('click', async () => {
      const target = entry.model;
      if (target.used || !target.remove_token) return;
      const names = target.remove_files.map((name) => name.endsWith('.part') ? '未完成文件 ' + name : name).join('\n');
      if (!await confirmAction(target.label + '\n\n' + names + '\n\n预计释放 ' + size(target.release_bytes) + '。', '删除模型文件', '删除')) return;
      execute(entry, 'delete', {confirmation: target.remove_token});
    });
    probe.addEventListener('click', () => execute(entry, 'probe'));
    smoke.addEventListener('click', async () => {
      if (await confirmAction('使用内置参考图在本机生成测试网格。此操作会暂时占用 GPU。', '试跑本地模型', '试跑')) {
        execute(entry, 'smoke');
      }
    });
    return entry;
  }

  function update(entry, model) {
    entry.model = model;
    const {title, spec, state, progress, detail, checks, manage, remove, probe, smoke} = entry;
    title.textContent = model.label;
    spec.textContent = (model.max_views === 1 ? '单张正面图' : '最多四张参考图') + ' · ' + model.engine +
      (model.managed ? ' · ' + size(model.total_bytes) : '') + (model.experimental ? ' · 实验候选' : '');
    const active = activeStates.includes(model.state);
    const readiness = model.readiness || {};
    state.textContent = model.state === 'ready' && readiness.weights !== 'passed' ? '文件齐全' :
      statusLabels[model.state] || model.installation;
    state.dataset.status = model.state || '';
    const validation = [
      ({passed: '权重已校验', failed: '权重检查失败', external: '外部权重'})[readiness.weights] || '权重待检查',
      ({passed: '环境就绪', failed: '环境检查失败'})[readiness.environment] || '环境待检查',
      ({passed: '试跑通过', failed: '试跑失败'})[readiness.smoke] || '未试跑',
    ];
    if (readiness.phase) validation.push(readiness.phase === 'smoke' ? '正在试跑' : '正在检查');
    if (readiness.seconds != null && readiness.smoke === 'passed') validation.push(readiness.seconds + ' 秒');
    checks.textContent = validation.join(' · ');
    progress.hidden = !active && model.state !== 'paused' && model.state !== 'failed';
    progress.setAttribute('aria-label', model.label + ' 下载进度');
    progress.max = model.total_bytes || 1;
    progress.value = model.current_bytes || 0;
    const transfer = progress.hidden ? '' : size(model.current_bytes) + ' / ' + size(model.total_bytes)
      + (model.download_source ? ' · ' + (sources[model.download_source] || 'GitHub') : '')
      + (model.speed_bytes ? ' · ' + size(model.speed_bytes) + '/s' : '');
    detail.textContent = model.error || readiness.message || (model.used ? '正在被任务使用' : transfer) ||
      (model.id === 'triposr' && model.state === 'ready' && !model.installed ? '请配置 TripoSR 的独立 Python / PyTorch 环境。' :
        model.state === 'conflict' ? '同名文件与当前版本的长度不同，可确认删除后再下载。' :
          model.experimental ? model.requirements : '');
    detail.hidden = !detail.textContent;
    manage.hidden = !model.managed || model.state === 'ready' || model.state === 'conflict' || model.state === 'unavailable';
    manage.textContent = {paused: '继续', downloading: '暂停', pausing: '正在暂停', verifying: '校验中', failed: '重试'}[model.state] || '下载';
    manage.disabled = entry.pending || Boolean(readiness.phase) || model.state === 'verifying' || model.state === 'pausing';
    remove.hidden = !model.remove_files?.length || active;
    remove.disabled = entry.pending || Boolean(readiness.phase) || model.used;
    remove.title = model.used ? '等使用此模型的任务结束后删除' : '';
    probe.disabled = entry.pending || active || Boolean(readiness.phase);
    smoke.disabled = probe.disabled || !model.installed || Boolean(model.used);
    smoke.title = model.installed ? '用内置样本验证 GPU 推理及 GLB 输出' : '请先准备权重与独立运行环境';
  }

  function render(data) {
    if (!source.options.length) {
      for (const [id, label] of Object.entries(data.sources)) {
        const option = element('option', label);
        option.value = id;
        source.append(option);
      }
      const preference = window.fablePreferences?.get('downloadSource');
      if (data.sources[preference]) source.value = preference;
    }
    sources = data.sources;
    const present = new Set(data.models.map((model) => model.id));
    for (const [id, entry] of entries) {
      if (!present.has(id)) {
        entry.row.remove();
        entries.delete(id);
      }
    }
    for (const model of data.models) {
      if (!entries.has(model.id)) {
        const entry = rowFor(model);
        entries.set(model.id, entry);
        list.append(entry.row);
      }
      update(entries.get(model.id), model);
    }
    const signature = JSON.stringify(data.models.map((model) => [model.id, model.installed, model.state === 'ready']));
    if (installSignature !== undefined && signature !== installSignature) {
      window.dispatchEvent(new Event('local-models-changed'));
    }
    installSignature = signature;
  }

  async function execute(entry, action, body = {}) {
    if (entry.pending) return;
    entry.pending = true;
    update(entry, entry.model);
    notice.textContent = '';
    try {
      render(await api(endpoint + '/' + entry.model.id + '/' + action, body));
    } catch (error) {
      notice.textContent = error.message;
    } finally {
      entry.pending = false;
      update(entry, entry.model);
      scheduleRefresh();
    }
  }

  function scheduleRefresh() {
    clearTimeout(pollingTimer);
    if (visible() && [...entries.values()].some(entry => activeStates.includes(entry.model.state))) {
      pollingTimer = setTimeout(refresh, 1000);
    }
  }

  async function refresh() {
    clearTimeout(pollingTimer);
    if (!visible() || loading) return;
    loading = true;
    try {
      const data = await api(endpoint);
      if (visible()) render(data);
    } catch (error) {
      if (visible() && !entries.size) notice.textContent = error.message;
    } finally {
      loading = false;
      scheduleRefresh();
    }
  }

  $('settings-models-tab')?.addEventListener('click', refresh);
  $('settings-local-tab')?.addEventListener('click', refresh);
  source.addEventListener('change', async () => {
    const preferences = window.fablePreferences;
    if (!preferences) return;
    try {
      await preferences.set('downloadSource', source.value);
    } catch (error) {
      source.value = preferences.get('downloadSource');
      notice.textContent = error.message;
    }
  });
  function visibilityChanged() {
    if (visible()) refresh(); else clearTimeout(pollingTimer);
  }
  const visibility = new MutationObserver(visibilityChanged);
  for (let host = panel; host; host = host.parentElement) {
    visibility.observe(host, {attributes: true, attributeFilter: ['hidden', 'open']});
  }
  document.addEventListener('visibilitychange', visibilityChanged);
})();
