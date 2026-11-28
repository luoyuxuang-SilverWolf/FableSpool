(() => {
  const byId = id => document.getElementById(id);
  const workspace = byId('cloud-settings');
  const preferences = window.fablePreferences;
  const notice = byId('preferences-notice');
  const preferenceFields = [...workspace.querySelectorAll('[data-preference]')];
  const themeChoices = [...workspace.querySelectorAll('[data-theme-choice]')];
  const accentChoices = [...workspace.querySelectorAll('[data-accent-choice]')];
  const accentCode = byId('theme-accent-code');
  const cloud = byId('preferred-cloud');
  const local = byId('preferred-local');
  const search = byId('settings-search');
  const searchToggle = byId('toggle-settings-search');
  const navigation = byId('settings-nav');
  const sectionTerms = {
    'settings-services': 'api 密钥 key 服务商 连接测试',
    'settings-defaults': '几何 模型 生成 api',
    'model-local-panel': '下载 删除 权重 镜像',
    'settings-general': '启动 模式 类型 日志 资产 任务',
    'settings-appearance': '主题 强调色 缩放 位置 显示',
    'settings-history': '历史 凭据 快照',
    'settings-environment': 'blender comfyui ollama 工具 检查',
    'settings-migration': '工作区 工具 迁移 导入 导出 保存 文件夹 路径',
  };

  function filterSettings() {
    const query = search.value.trim().toLowerCase();
    const tabs = [...navigation.querySelectorAll('[role="tab"]')];
    const visible = tabs.filter(tab => (tab.textContent + ' ' + sectionTerms[tab.getAttribute('aria-controls')]).toLowerCase().includes(query));
    for (const tab of tabs) {
      tab.hidden = !visible.includes(tab);
      tab.tabIndex = -1;
    }
    const focusable = visible.find(tab => tab.getAttribute('aria-selected') === 'true') || visible[0];
    if (focusable) focusable.tabIndex = 0;
    for (const group of navigation.querySelectorAll('.preferences-group')) group.hidden = Boolean(query);
    byId('settings-search-empty').hidden = visible.length > 0;
    return visible;
  }
  function closeSearch() {
    search.hidden = true;
    search.value = '';
    searchToggle.setAttribute('aria-expanded', 'false');
    filterSettings();
  }
  searchToggle.addEventListener('click', () => {
    if (!search.hidden) return closeSearch();
    search.hidden = false;
    searchToggle.setAttribute('aria-expanded', 'true');
    search.focus();
  });
  search.addEventListener('input', filterSettings);
  search.addEventListener('keydown', event => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === 'Enter') {
      const [first] = filterSettings();
      first?.click();
      first?.focus();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      closeSearch();
      searchToggle.focus();
    }
  });

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
  }
  cloud.replaceChildren(new Option('使用引擎默认模型', ''));

  function renderPreferences() {
    for (const field of preferenceFields) {
      const value = preferences.get(field.dataset.preference);
      if (field.type === 'checkbox') field.checked = value;
      else if (field.tagName === 'SELECT' && ![...field.options].some(option => option.value === value)) field.value = '';
      else field.value = value;
    }
    for (const button of themeChoices) button.setAttribute('aria-pressed', String(preferences.get('theme') === button.dataset.themeChoice));
    for (const button of accentChoices) button.setAttribute('aria-pressed', String(preferences.get('accent') === button.dataset.accentChoice));
    accentCode.textContent = preferences.get('accent').toUpperCase();
  }

  async function updatePreference(name, value, showError = true) {
    if (showError) notice.hidden = true;
    try {
      await preferences.set(name, value);
    } catch (error) {
      if (showError) {
        notice.textContent = typeof error === 'string' ? error : error.message || '无法应用设置。';
        notice.hidden = false;
      }
      throw error;
    } finally {
      renderPreferences();
    }
  }

  for (const field of preferenceFields) {
    field.addEventListener('change', async () => {
      field.disabled = true;
      try {
        await updatePreference(field.dataset.preference, field.type === 'checkbox' ? field.checked : field.value);
      } catch { /* error displayed in settings */ }
      finally { field.disabled = false; }
    });
  }
  for (const button of themeChoices) button.addEventListener('click', () => updatePreference('theme', button.dataset.themeChoice).catch(() => {}));
  for (const button of accentChoices) button.addEventListener('click', () => updatePreference('accent', button.dataset.accentChoice).catch(() => {}));
  window.addEventListener('desktop-preference-changed', renderPreferences);
  workspace.addEventListener('close', () => {
    notice.hidden = true;
    closeSearch();
  });
  renderPreferences();
  window.fableDesktopSettings = {
    cloudChoices(data) {
      cloud.replaceChildren(new Option('使用引擎默认模型', ''), ...data.models.map(model => new Option(model.label, model.id)));
      for (const entry of entries) {
        entry.models = data.models.filter(model => model.provider === entry.id);
        entry.modelSection.hidden = !entry.models.length;
        entry.modelList.replaceChildren(...entry.models.map(model => node('li', model.label)));
        const endpoint = data.providers[entry.id]?.endpoint;
        entry.address.hidden = !endpoint;
        entry.addressField.value = endpoint || '';
      }
      renderPreferences();
    },
    localChoices(models) {
      local.replaceChildren(new Option('使用引擎默认模型', ''),
        ...models.map(model => new Option(model.label, model.id)));
      renderPreferences();
    },
  };

  const serviceList = byId('service-list');
  const serviceSearch = byId('service-search');
  const entries = [];
  let selected;
  const shortNames = {dashscope: '百炼', tokenhub: 'TH', tripo: 'TR', meshy: 'M', tencent: '混元'};
  const credentials = byId('provider-credentials');
  const fields = byId('credentials-fields');
  const credentialsSave = byId('credentials-save');
  const credentialsMessage = byId('credentials-message');
  const cancelCredentials = [byId('credentials-close'), byId('credentials-cancel')];
  let credentialEditor;
  let savingCredential = false;

  function openCredentials(entry) {
    if (!entry.form.reportValidity()) return;
    byId('credentials-title').textContent = entry.name + ' · API 凭据';
    credentialsMessage.textContent = '';
    credentialEditor = entry;
    fields.replaceChildren(...entry.secrets.map(original => {
      const wrapper = node('div');
      const fieldId = 'credential-' + original.name;
      const label = node('label', original.closest('label').textContent.trim());
      label.htmlFor = fieldId;
      const line = node('div', '', 'credentials-input-row');
      const input = node('input');
      input.id = fieldId;
      input.type = 'password';
      input.placeholder = original.placeholder;
      input.maxLength = original.maxLength;
      input.autocomplete = 'new-password';
      input.spellcheck = false;
      const reveal = node('button', '显示', 'btn btn--secondary');
      reveal.type = 'button';
      reveal.setAttribute('aria-controls', fieldId);
      reveal.addEventListener('click', () => {
        const revealed = input.type === 'password';
        input.type = revealed ? 'text' : 'password';
        reveal.textContent = revealed ? '隐藏' : '显示';
      });
      line.append(input, reveal);
      wrapper.append(label, line);
      return wrapper;
    }));
    credentialsSave.disabled = true;
    credentials.showModal();
    fields.querySelector('input').focus();
  }

  function reconcileCredentialButtons() {
    for (const field of fields.querySelectorAll('input, button')) field.disabled = savingCredential;
    for (const button of cancelCredentials) button.disabled = savingCredential;
    credentialsSave.disabled = savingCredential || ![...fields.querySelectorAll('input')].some(input => input.value.trim());
  }
  fields.addEventListener('input', () => {
    credentialsMessage.textContent = '';
    reconcileCredentialButtons();
  });
  byId('credentials-form').addEventListener('submit', event => {
    event.preventDefault();
    if (credentialsSave.disabled || !credentialEditor) return;
    const {form, secrets} = credentialEditor;
    if (!form.checkValidity()) {
      credentialsMessage.textContent = '请先填写服务地址和模型参数。';
      return;
    }
    for (const secret of secrets) secret.value = byId('credential-' + secret.name).value;
    savingCredential = true;
    reconcileCredentialButtons();
    credentialsMessage.textContent = '正在保存…';
    try {
      form.requestSubmit(form.querySelector('[value="save"]'));
    } finally {
      for (const secret of secrets) secret.value = '';
    }
  });
  for (const button of cancelCredentials) button.addEventListener('click', () => credentials.close());
  credentials.addEventListener('cancel', event => { if (savingCredential) event.preventDefault(); });
  credentials.addEventListener('close', () => {
    const trigger = credentialEditor?.keyButton;
    credentialEditor = undefined;
    fields.replaceChildren();
    credentialsMessage.textContent = '';
    trigger?.focus();
  });
  workspace.addEventListener('provider-settings-finished', ({target, detail}) => {
    if (detail.test || credentialEditor?.form !== target || !savingCredential) return;
    savingCredential = false;
    reconcileCredentialButtons();
    if (detail.success) credentials.close();
    else credentialsMessage.textContent = target.querySelector('.settings-status').textContent || '无法保存凭据。';
  });

  const picker = byId('service-model-picker');
  const pickerChoices = byId('service-model-choices');
  const pickerSearch = byId('service-model-search');
  const pickerSave = byId('service-model-save');
  const pickerMessage = byId('service-model-message');
  let pickerButton;
  function filterPicker() {
    const query = pickerSearch.value.trim().toLowerCase();
    for (const label of pickerChoices.children) label.hidden = !label.textContent.toLowerCase().includes(query) && !label.firstChild.value.includes(query);
    pickerMessage.textContent = [...pickerChoices.children].every(label => label.hidden) ? '没有匹配的模型。' : '';
  }
  function openPicker(entry) {
    pickerButton = entry.pickerButton;
    byId('service-model-title').textContent = entry.name + ' · 选择模型';
    pickerSearch.value = '';
    pickerSave.disabled = true;
    pickerChoices.replaceChildren(...entry.models.map(option => {
      const label = node('label', '', 'check');
      const input = node('input');
      input.name = 'geometry-model';
      input.type = 'radio';
      input.value = option.id;
      input.checked = preferences.get('cloudModel') === option.id;
      label.append(input, node('span', option.label));
      return label;
    }));
    pickerSave.disabled = !pickerChoices.querySelector('input:checked');
    filterPicker();
    picker.showModal();
    pickerSearch.focus();
  }
  pickerSearch.addEventListener('input', filterPicker);
  pickerChoices.addEventListener('change', () => { pickerSave.disabled = !pickerChoices.querySelector('input:checked'); });
  byId('service-model-form').addEventListener('submit', async event => {
    event.preventDefault();
    const model = pickerChoices.querySelector('input:checked');
    if (pickerSave.disabled || !model) return;
    pickerSave.disabled = true;
    try {
      await updatePreference('cloudModel', model.value, false);
      picker.close();
    } catch (error) {
      pickerMessage.textContent = window.fableClient.requestError(error, '无法应用设置。').message;
      pickerSave.disabled = false;
    }
  });
  byId('service-model-close').addEventListener('click', () => picker.close());
  byId('service-model-cancel').addEventListener('click', () => picker.close());
  picker.addEventListener('close', () => pickerButton?.focus());

  function selectProvider(entry) {
    selected = entry;
    for (const other of entries) {
      other.article.hidden = entry !== other;
      if (entry === other) other.button.setAttribute('aria-current', 'true');
      else other.button.removeAttribute('aria-current');
    }
  }

  for (const article of byId('settings-services').querySelectorAll('.settings-provider')) {
    const form = article.querySelector('form');
    const id = form.dataset.provider;
    const name = article.querySelector('h4').textContent;
    const secrets = [...form.querySelectorAll('input[type="password"]')];
    for (const secret of secrets) secret.closest('label').hidden = true;
    article.querySelector('.provider-edit').hidden = true;
    form.hidden = false;
    form.inert = true;

    const label = node('p', 'API 凭据');
    const keyButton = node('button', '配置密钥', 'btn btn--secondary');
    keyButton.type = 'button';
    keyButton.setAttribute('aria-haspopup', 'dialog');
    const credentialRow = node('div', '', 'service-credentials');
    credentialRow.append(label, keyButton);
    form.prepend(credentialRow);
    form.querySelector('.provider-console-link').textContent = '获取密钥 ↗';

    const address = node('label', 'API 地址');
    address.hidden = true;
    const addressField = node('input', '', 'service-endpoint');
    addressField.readOnly = true;
    address.append(addressField);
    form.querySelector('fieldset').prepend(address);

    const button = node('button', '', 'service-item');
    button.type = 'button';
    const logo = node('span', shortNames[id], 'service-symbol');
    const dot = node('span', '', 'service-state-dot');
    logo.setAttribute('aria-hidden', 'true');
    dot.setAttribute('aria-hidden', 'true');
    button.append(logo, node('span', name), dot);
    serviceList.append(button);
    const entry = {article, form, id, name, secrets, keyButton, button, address, addressField, models: []};
    entries.push(entry);
    button.addEventListener('click', () => selectProvider(entry));
    keyButton.addEventListener('click', () => openCredentials(entry));
    form.addEventListener('provider-settings-loaded', ({detail}) => {
      keyButton.textContent = detail.configured ? '更新密钥' : '添加密钥';
      button.toggleAttribute('data-configured', detail.configured);
    });

    const models = node('section', '', 'service-models');
    models.hidden = true;
    const list = node('ul');
    const choose = node('button', '选择默认模型', 'btn btn--secondary');
    choose.type = 'button';
    choose.setAttribute('aria-haspopup', 'dialog');
    entry.pickerButton = choose;
    entry.modelSection = models;
    entry.modelList = list;
    choose.addEventListener('click', () => openPicker(entry));
    models.append(node('h5', '兼容的几何模型'), list, choose);
    article.append(models);
  }
  selectProvider(entries[0]);
  serviceSearch.addEventListener('input', () => {
    const query = serviceSearch.value.trim().toLowerCase();
    const matches = entries.filter(entry => (entry.name + ' ' + entry.id).toLowerCase().includes(query));
    for (const entry of entries) entry.button.hidden = !matches.includes(entry);
    byId('service-empty').hidden = matches.length > 0;
    if (matches.length && !matches.includes(selected)) selectProvider(matches[0]);
  });
})();
