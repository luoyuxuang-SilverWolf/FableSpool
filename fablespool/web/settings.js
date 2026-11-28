(() => {
  const dialog = $('cloud-settings');
  const launcher = $('open-settings');
  const storage = $('settings-storage');
  const body = $('settings-body');
  const nav = $('settings-nav');
  const tabs = [...nav.querySelectorAll('[role="tab"]')];
  const editors = [...dialog.querySelectorAll('.provider-edit')];
  const providerWorkspace = dialog.hasAttribute('data-provider-workspace');
  const forms = [...body.querySelectorAll('form')];
  const endpoint = '/api/cloud-settings';
  const history = $('settings-history');
  const historyList = $('settings-history-list');
  const historyMessage = $('settings-history-message');
  const providers = { dashscope: '阿里云百炼', tokenhub: '腾讯 TokenHub', tripo: 'Tripo 中国站', meshy: 'Meshy',
    tencent: '腾讯混元原接口' };
  const labels = {
    ali_key: 'API Key', ali_url: 'Base URL', ali_model: '规划模型',
    tokenhub_key: 'TokenHub API Key', tokenhub_model: '模型', tokenhub_face_count: '目标面数',
    meshy_key: 'Meshy API Key',
    tripo_key: 'Tripo API Key',
    tencent_id: 'SecretId', tencent_key: 'SecretKey', tencent_region: '地域',
    tencent_model: '模型版本', face_count: '目标面数',
  };
  const dateFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'medium' });
  let revision = 0;
  let historyRevision = 0;
  const retry = element('button', '重试读取', 'btn btn--secondary');
  retry.type = 'button';
  retry.hidden = true;
  storage.after(retry);
  retry.addEventListener('click', loadCloudSettings);

  function showStorage(data) {
    storage.dataset.state = data.load_error ? 'error' : '';
    storage.textContent = data.load_error
      ? '无法读取此前保存的配置，请用当前 Windows 账户重新填写。'
      : data.storage === 'windows' ? '凭据加密保存到本机，留空保留已配置的值。'
        : '设置保留到工作台服务退出，留空保留已配置的值。';
  }

  function fill(form, data) {
    const values = data.providers[form.dataset.provider];
    for (const [name, value] of Object.entries(values)) {
      const input = form.elements.namedItem(name);
      if (!input) continue;
      if (input.type === 'password') {
        input.value = '';
        input.placeholder = value ? '已配置，留空保留' : '尚未配置';
      } else {
        input.value = value ?? '';
      }
    }
    const provider = form.closest('.settings-provider');
    if (provider) {
      const configured = [...form.querySelectorAll('input[type="password"]')].every(input => values[input.name]);
      const state = provider.querySelector('.provider-state');
      state.dataset.state = configured ? 'configured' : '';
      state.textContent = configured ? '已配置' : '未配置';
      form.dispatchEvent(new CustomEvent('provider-settings-loaded', {detail: {configured}, bubbles: true}));
    }
  }

  function showStatus(form, state, message) {
    const status = form.querySelector('.settings-status');
    status.dataset.state = state;
    status.textContent = message;
  }

  function recordRow(record) {
    const row = element('li');
    const details = element('details', '', 'settings-record');
    details.setAttribute('name', 'cloud-settings-records');
    const summary = element('summary');
    const caption = element('span', '', 'settings-record-caption');
    caption.append(element('strong', providers[record.provider]));
    const date = record.saved_at
      ? element('time', dateFormat.format(new Date(record.saved_at)), 'muted')
      : element('span', '已有配置', 'muted');
    if (record.saved_at) date.dateTime = record.saved_at;
    caption.append(date);
    const action = element('span', '', 'settings-record-action');
    action.append(element('span', '查看详情', 'settings-record-expand'),
                  element('span', '收起详情', 'settings-record-collapse'));
    summary.append(caption, action);
    const body = element('div', '', 'settings-record-body');
    details.append(summary, body);
    row.append(details);

    let request = 0;
    details.addEventListener('toggle', async () => {
      const opened = ++request;
      body.replaceChildren();
      if (!details.open || !details.isConnected || !dialog.open) return;
      const isCurrent = () => opened === request && details.open && details.isConnected && dialog.open;
      body.append(element('p', '正在读取详情。', 'help'));
      try {
        const data = await api(endpoint + '/history/detail', { id: record.id });
        if (!isCurrent()) return;
        const values = element('dl', '', 'settings-record-values');
        for (const [name, value] of Object.entries(data.values)) {
          const field = element('div');
          field.append(element('dt', labels[name]), element('dd', value == null || value === '' ? '未配置' : String(value)));
          values.append(field);
        }
        body.replaceChildren(values);
      } catch (error) {
        if (isCurrent()) body.replaceChildren(element('p', `无法读取详情。${error.message}`, 'help'));
      }
    });
    return row;
  }

  async function refreshHistory() {
    const opened = ++historyRevision;
    historyList.replaceChildren();
    historyMessage.textContent = '正在读取保存记录。';
    try {
      const records = await api(endpoint + '/history');
      if (opened !== historyRevision || history.hidden || !dialog.open) return;
      historyList.replaceChildren(...records.map(recordRow));
      historyMessage.textContent = records.length ? '' : '暂无保存记录。';
    } catch (error) {
      if (opened === historyRevision && !history.hidden && dialog.open) {
        historyMessage.textContent = `无法读取保存记录。${error.message}`;
      }
    }
  }

  function selectTab(selected) {
    const historyWasVisible = !history.hidden;
    for (const tab of tabs) {
      const active = tab === selected;
      tab.setAttribute('aria-selected', active);
      tab.tabIndex = active ? 0 : -1;
      $(tab.getAttribute('aria-controls')).hidden = !active;
    }
    body.scrollTop = 0;
    if (!history.hidden && !historyWasVisible) refreshHistory();
    if (history.hidden && historyWasVisible) {
      historyRevision++;
      historyList.replaceChildren();
    }
  }

  for (const tab of tabs) tab.addEventListener('click', () => selectTab(tab));
  const narrow = matchMedia(providerWorkspace ? 'not all' : '(max-width: 620px)');
  function updateOrientation() {
    nav.setAttribute('aria-orientation', narrow.matches ? 'horizontal' : 'vertical');
  }
  narrow.addEventListener('change', updateOrientation);
  updateOrientation();
  nav.addEventListener('keydown', event => {
    const visibleTabs = tabs.filter(tab => !tab.hidden);
    const index = visibleTabs.indexOf(event.target);
    if (index === -1) return;
    let next;
    if (event.key === 'Home') next = visibleTabs[0];
    if (event.key === 'End') next = visibleTabs.at(-1);
    if (event.key === (narrow.matches ? 'ArrowRight' : 'ArrowDown')) next = visibleTabs[(index + 1) % visibleTabs.length];
    if (event.key === (narrow.matches ? 'ArrowLeft' : 'ArrowUp')) next = visibleTabs[(index - 1 + visibleTabs.length) % visibleTabs.length];
    if (!next) return;
    event.preventDefault();
    selectTab(next);
    next.focus();
  });

  function setEditor(selected) {
    for (const editor of editors) {
      const expanded = editor === selected;
      const form = $(editor.getAttribute('aria-controls'));
      editor.setAttribute('aria-expanded', expanded);
      editor.textContent = expanded ? '收起' : '编辑';
      editor.setAttribute('aria-label', `${editor.textContent} ${providers[form.dataset.provider]}`);
      form.hidden = !expanded;
    }
  }

  for (const editor of editors) {
    editor.addEventListener('click', () => setEditor(editor.getAttribute('aria-expanded') === 'true' ? null : editor));
  }

  async function loadCloudSettings() {
    const opened = ++revision;
    retry.hidden = true;
    if (providerWorkspace) for (const form of forms) form.inert = true;
    for (const editor of editors) {
      editor.disabled = true;
      const state = editor.parentElement.querySelector('.provider-state');
      state.dataset.state = '';
      state.textContent = '读取中';
    }
    storage.dataset.state = '';
    storage.textContent = '正在读取设置。';
    try {
      const data = await api(endpoint);
      if (opened !== revision || !dialog.open) return;
      showStorage(data);
      for (const form of forms) {
        if (data.providers[form.dataset.provider]) {
          fill(form, data);
          if (providerWorkspace) form.inert = false;
        }
        showStatus(form, '', '');
      }
      for (const editor of editors) {
        const form = $(editor.getAttribute('aria-controls'));
        editor.disabled = !data.providers[form.dataset.provider];
        if (editor.disabled) editor.parentElement.querySelector('.provider-state').textContent = '待更新服务';
      }
    } catch (error) {
      if (opened !== revision || !dialog.open) return;
      storage.dataset.state = 'error';
      storage.textContent = `无法读取设置。${error.message}`;
      for (const state of dialog.querySelectorAll('.provider-state')) state.textContent = '读取失败';
      retry.hidden = false;
    }
  }

  launcher.addEventListener('click', () => {
    selectTab(tabs[0]);
    if (!providerWorkspace) setEditor(null);
    if (dialog.dataset.docked === 'true') {
      if (!dialog.open) dialog.show();
      tabs[0].focus();
    } else if (!dialog.open) dialog.showModal();
    loadCloudSettings();
  });

  $('close-settings')?.addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    revision++;
    historyRevision++;
    historyList.replaceChildren();
    for (const secret of dialog.querySelectorAll('input[type="password"]')) secret.value = '';
    if (dialog.dataset.docked !== 'true' || document.body.dataset.area === 'workspace') launcher.focus({ preventScroll: true });
  });

  for (const form of forms) {
    form.addEventListener('input', () => showStatus(form, '', ''));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const opened = revision;
      const test = event.submitter?.value === 'test';
      const values = Object.fromEntries(new FormData(form));
      for (const name of ['face_count', 'tokenhub_face_count']) {
        if (name in values) values[name] = form.elements[name].valueAsNumber;
      }
      const controls = form.querySelectorAll('fieldset, button');
      for (const control of controls) control.disabled = true;
      showStatus(form, '', test ? '正在测试连接…' : '正在保存…');
      let success = false;
      try {
        const data = await api(test ? endpoint + '/test' : endpoint, { provider: form.dataset.provider, values });
        if (!test) window.dispatchEvent(new Event('cloud-settings-saved'));
        if (opened !== revision || !dialog.open) return;
        if (test) {
          showStatus(form, data.status, data.message);
        } else {
          fill(form, data);
          showStorage(data);
          showStatus(form, 'connected', '已保存并生成一条记录。');
          success = true;
          if (!history.hidden) refreshHistory();
        }
      } catch (error) {
        if (opened === revision && dialog.open) showStatus(form, 'error', error.message);
      } finally {
        for (const control of controls) control.disabled = false;
        form.dispatchEvent(new CustomEvent('provider-settings-finished', {detail: {success, test}, bubbles: true}));
      }
    });
  }

  launcher.disabled = false;
})();
