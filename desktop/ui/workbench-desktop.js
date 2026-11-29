(() => {
  const byId = (id) => document.getElementById(id);
  const shell = document.body;
  const workspace = byId('desktop-workspace');
  const settings = byId('cloud-settings');
  const preferences = window.fablePreferences;
  const repair = byId('desktop-repair');
  const workbenchMenu = byId('desktop-mode-menu');
  const workbenchChoices = [...workbenchMenu.querySelectorAll('[data-select-workbench]')];
  const form = byId('create');
  const formActions = form.querySelector('.form-actions');
  const dockContext = byId('desktop-dock-context');
  const save = byId('desktop-save');
  const sendRepair = byId('desktop-send-repair');
  const assetSendRepair = byId('desktop-asset-send-repair');
  const menus = [...document.querySelectorAll('.desktop-menu')];
  const commands = new Map([...document.querySelectorAll('[data-command]')].map(button => [button.dataset.command, button]));
  const tabs = [...byId('desktop-inspector').querySelectorAll('[role="tab"]')];
  const compact = matchMedia('(max-width: 1060px)');
  const narrow = matchMedia('(max-width: 750px)');
  let sidebarOpen = readPreference('left-open') !== 'false';
  let inspectorOpen = readPreference('right-open') !== 'false';
  let compactInspector = !narrow.matches && !location.hash;
  let currentJob;
  let workbenchArea = readPreference('workbench') === 'repair' ? 'repair' : 'workspace';
  let sendingRepair = false;
  let submittedDraft = false;
  let dirtyDraft = false;
  let followJobTab = true;
  let firstQueue = true;
  let lastSelection;
  let repairTitle = '';
  const inspectorTabs = new Map();

  byId('start-task').setAttribute('form', form.id);
  byId('desktop-draft-action').append(formActions);
  byId('desktop-notice').before(byId('create-message'));

  function readPreference(name) {
    try { return localStorage.getItem(`fablespool.layout.${name}`); } catch { return null; }
  }

  function savePreference(name, value) {
    try { localStorage.setItem(`fablespool.layout.${name}`, String(value)); } catch { /* storage can be disabled */ }
  }

  function updatePanels() {
    shell.dataset.left = sidebarOpen ? 'open' : 'closed';
    shell.dataset.right = (compact.matches ? compactInspector : inspectorOpen) ? 'open' : 'closed';
    for (const [side, name] of [['left', '任务栏'], ['right', '详情栏']]) {
      const button = byId(`desktop-toggle-${side}`);
      const open = shell.dataset[side] === 'open';
      const label = `${open ? '折叠' : '展开'}${name}`;
      button.setAttribute('aria-expanded', String(open));
      button.setAttribute('aria-label', label);
      if (side === 'right') {
        const inspector = shell.dataset.area === 'repair' ? 'repair-inspector' : 'desktop-inspector';
        button.setAttribute('aria-controls', inspector);
        commands.get(side).setAttribute('aria-controls', inspector);
      }
      commands.get(side).textContent = label;
    }
  }

  function openSidebar() {
    sidebarOpen = true;
    updatePanels();
  }

  function openInspector(tab = 'params') {
    if (compact.matches) compactInspector = true;
    else inspectorOpen = true;
    updatePanels();
    if (shell.dataset.area === 'repair') window.fableRepair?.showTab(tab);
    else selectTab(tab);
  }

  byId('desktop-toggle-left').addEventListener('click', () => {
    sidebarOpen = !sidebarOpen;
    if (!narrow.matches) savePreference('left-open', sidebarOpen);
    updatePanels();
  });
  byId('desktop-toggle-right').addEventListener('click', () => {
    if (compact.matches) compactInspector = !compactInspector;
    else {
      inspectorOpen = !inspectorOpen;
      savePreference('right-open', inspectorOpen);
    }
    updatePanels();
  });
  byId('desktop-draft-options').addEventListener('click', () => {
    openInspector();
    form.elements.namedItem('title').focus();
  });
  form.addEventListener('invalid', () => {
    if (shell.dataset.right === 'closed') openInspector();
  }, true);
  narrow.addEventListener('change', () => {
    sidebarOpen = !narrow.matches && readPreference('left-open') !== 'false';
    if (narrow.matches) compactInspector = false;
    updatePanels();
  });
  compact.addEventListener('change', () => {
    compactInspector = !narrow.matches && !currentJob;
    updatePanels();
  });
  if (narrow.matches) sidebarOpen = false;
  updatePanels();

  function resizePanel(side, initial, minimum, maximum) {
    const dividers = [byId(`desktop-${side}-split`)];
    if (side === 'right') dividers.push(byId('repair-right-split'));
    const variable = side === 'left' ? '--sidebar-width' : '--inspector-width';
    const stored = Number(readPreference(`${side}-width`));
    let width = Number.isFinite(stored) && stored > 0 ? stored : initial;
    function adjust(value) {
      const max = Math.max(minimum, Math.min(maximum, window.innerWidth * (side === 'left' ? .27 : .34)));
      width = Math.round(Math.min(max, Math.max(minimum, value)));
      shell.style.setProperty(variable, `${width}px`);
      for (const divider of dividers) {
        divider.setAttribute('aria-valuemin', minimum);
        divider.setAttribute('aria-valuemax', Math.floor(max));
        divider.setAttribute('aria-valuenow', width);
      }
    }
    adjust(width);
    window.addEventListener('resize', () => {
      const value = Number(readPreference(`${side}-width`)) || initial;
      adjust(value);
    });
    for (const divider of dividers) {
      let pointer;
      divider.addEventListener('pointerdown', (event) => {
        if (event.button !== 0) return;
        pointer = {x: event.clientX, id: event.pointerId, width};
        divider.setPointerCapture(event.pointerId);
        event.preventDefault();
      });
      divider.addEventListener('pointermove', (event) => {
        if (event.pointerId !== pointer?.id) return;
        const growsToRight = side === 'left' && preferences.get('taskSide') === 'left';
        adjust(pointer.width + (event.clientX - pointer.x) * (growsToRight ? 1 : -1));
      });
      divider.addEventListener('lostpointercapture', () => {
        if (!pointer) return;
        pointer = null;
        savePreference(`${side}-width`, width);
      });
      divider.addEventListener('keydown', (event) => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
        event.preventDefault();
        const growsToRight = side === 'left' && preferences.get('taskSide') === 'left';
        const direction = (event.key === 'ArrowRight' ? 1 : -1) * (growsToRight ? 1 : -1);
        adjust(event.key === 'Home' ? minimum : event.key === 'End' ? maximum : width + 12 * direction);
        savePreference(`${side}-width`, width);
      });
    }
  }

  resizePanel('left', 218, 180, 352);
  resizePanel('right', 300, 252, 430);

  function selectTab(name, remember = false) {
    const target = byId(`desktop-tab-${name}`);
    if (!target || target.disabled) return;
    for (const tab of tabs) {
      const selected = tab === target;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      byId(tab.getAttribute('aria-controls')).hidden = !selected;
    }
    if (remember && currentJob) {
      inspectorTabs.set(currentJob.id, name);
      followJobTab = false;
    }
    if (name === 'log' && byId('desktop-follow-log').checked) {
      const log = byId('run-log');
      log.scrollTop = log.scrollHeight;
    }
  }

  for (const tab of tabs) {
    tab.addEventListener('click', () => selectTab(tab.id.replace('desktop-tab-', ''), true));
    tab.addEventListener('keydown', (event) => {
      const choices = tabs.filter((item) => !item.disabled);
      const index = choices.indexOf(tab);
      const nextIndex = {ArrowLeft: (index - 1 + choices.length) % choices.length,
        ArrowRight: (index + 1) % choices.length, Home: 0, End: choices.length - 1}[event.key];
      if (nextIndex === undefined) return;
      event.preventDefault();
      choices[nextIndex].click();
      choices[nextIndex].focus();
    });
  }

  function setArea(area) {
    const previous = shell.dataset.area;
    if (area !== 'settings' && area !== workbenchArea) {
      workbenchArea = area;
      savePreference('workbench', area);
    }
    shell.dataset.area = area;
    workspace.hidden = area !== 'workspace';
    byId('desktop-settings').hidden = area !== 'settings';
    repair.hidden = area !== 'repair';
    byId('repair-sidebar').hidden = area !== 'repair';
    byId('generation-sidebar').hidden = area === 'repair';
    byId('desktop-sidebar').setAttribute('aria-label', area === 'repair' ? '修复项目导航' : '任务导航');
    byId('repair-printer').hidden = area !== 'repair';
    if (area !== 'settings' && settings.open) settings.close();
    for (const [id, selected] of [['desktop-home', area !== 'settings'], ['open-settings', area === 'settings']]) {
      if (selected) byId(id).setAttribute('aria-current', 'page');
      else byId(id).removeAttribute('aria-current');
    }
    byId('desktop-workbench-name').textContent = workbenchArea === 'repair' ? '修复' : '生成';
    for (const button of workbenchChoices) {
      if (button.dataset.selectWorkbench === workbenchArea) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    }
    byId('desktop-generation-commands').hidden = workbenchArea === 'repair';
    commands.get('left').disabled = area === 'settings';
    commands.get('right').disabled = area === 'settings';
    commands.get('save').disabled = area !== 'workspace' || save.hidden;
    updateCaption();
    updatePanels();
    if (area === 'repair' && previous !== area) window.dispatchEvent(new Event('fablespool-repair-open'));
  }

  function updateCaption() {
    const areaName = {settings: '设置', repair: repairTitle || '打印修复'}[shell.dataset.area];
    const title = areaName || currentJob?.request.title || '新建任务';
    byId('desktop-title').textContent = title;
    byId('desktop-title').title = title;
    const mode = currentJob?.request.mode || form.elements.namedItem('mode').value;
    byId('desktop-mode').textContent = modeNames[mode] || '';
    if (currentJob) {
      dockContext.textContent = [statusNames[displayStatus(currentJob)], currentJob.models.geometry].filter(Boolean).join(' · ');
    } else {
      const count = selectedFiles().length;
      const hasFront = form.elements.namedItem('front').files.length > 0;
      const dimensions = form.elements.namedItem('kind').value === 'dimension';
      dockContext.textContent = !hasFront && !dimensions ? '请添加正面参考图'
        : count ? `已添加 ${count} 张参考图` : '尺寸件可直接按参数生成';
    }
  }

  window.addEventListener('fablespool-repair-caption', ({detail}) => {
    if (repairTitle === detail) return;
    repairTitle = detail;
    if (shell.dataset.area === 'repair') updateCaption();
  });
  window.addEventListener('fablespool-repair-inspector', ({detail}) => {
    if (shell.dataset.area === 'repair') openInspector(detail);
  });

  settings.dataset.docked = 'true';
  const envTab = document.createElement('button');
  envTab.type = 'button';
  envTab.setAttribute('role', 'tab');
  envTab.setAttribute('aria-controls', 'settings-environment');
  envTab.setAttribute('aria-selected', 'false');
  envTab.tabIndex = -1;
  envTab.id = 'settings-environment-tab';
  envTab.innerHTML = '<span aria-hidden="true">⌁</span>运行环境';
  byId('settings-nav').append(envTab);
  const environment = document.createElement('section');
  environment.id = 'settings-environment';
  environment.className = 'settings-section';
  environment.setAttribute('role', 'tabpanel');
  environment.setAttribute('aria-labelledby', envTab.id);
  environment.tabIndex = 0;
  environment.hidden = true;
  environment.append(byId('desktop-environment').content.cloneNode(true));
  byId('settings-body').append(environment);

  byId('open-settings').addEventListener('click', () => setArea('settings'));
  settings.addEventListener('close', () => { if (!settings.open && shell.dataset.area === 'settings') setArea(workbenchArea); });
  for (const button of workbenchChoices) {
    button.addEventListener('click', () => {
      setArea(button.dataset.selectWorkbench);
      workbenchMenu.open = false;
      workbenchMenu.querySelector('summary').focus();
    });
  }
  byId('repair-print-history').addEventListener('toggle', (event) => {
    if (event.currentTarget.open) {
      window.dispatchEvent(new CustomEvent('fablespool-printing-open', {detail: {asset: selectedRun()}}));
    }
  });
  function goToWorkbench() {
    setArea(workbenchArea);
    byId(workbenchArea === 'repair' ? 'repair-heading' : currentJob ? 'preview-heading' : 'main').focus();
  }
  byId('desktop-home').addEventListener('click', goToWorkbench);
  byId('desktop-settings-back').addEventListener('click', goToWorkbench);
  document.querySelector('.skip-link').addEventListener('click', (event) => {
    event.preventDefault();
    byId('main').focus();
  });

  function newTask() {
    setArea('workspace');
    if (narrow.matches) sidebarOpen = false;
    if (submittedDraft) {
      openInspector();
      clearCase();
      return;
    }
    if (location.hash) {
      history.replaceState(history.state, '', location.pathname + location.search);
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    }
    openInspector();
    form.elements.namedItem('title').focus();
  }

  byId('desktop-new').addEventListener('click', newTask);
  function searchTasks() {
    openSidebar();
    byId('desktop-search').focus();
  }
  function closeMenus(except) {
    for (const menu of menus) {
      if (menu !== except) menu.open = false;
    }
  }
  for (const menu of menus) {
    menu.addEventListener('toggle', () => { if (menu.open) closeMenus(menu); });
  }
  for (const [name, action] of [
    ['new', newTask],
    ['search', searchTasks],
    ['save', () => save.querySelector('a')?.click()],
    ['left', () => byId('desktop-toggle-left').click()],
    ['right', () => byId('desktop-toggle-right').click()],
  ]) {
    const button = commands.get(name);
    button.addEventListener('click', () => {
      const menu = button.closest('details');
      menu.open = false;
      menu.querySelector('summary').focus();
      action();
    });
  }
  const openExport = byId('desktop-open-export');
  openExport.addEventListener('click', async () => {
    if (openExport.hasAttribute('aria-busy')) return;
    closeMenus();
    const status = document.querySelector('.desktop-titlebar .window-error');
    status.hidden = true;
    openExport.setAttribute('aria-busy', 'true');
    try {
      await window.__TAURI__.core.invoke('open_export_location');
    } catch (error) {
      status.textContent = typeof error === 'string' ? error : '无法打开模型保存位置，请重试。';
      status.hidden = false;
    } finally {
      openExport.removeAttribute('aria-busy');
    }
  });
  for (const eventName of ['pointerdown', 'focusin']) {
    document.addEventListener(eventName, (event) => {
      closeMenus(event.target.closest('.desktop-menu'));
    });
  }
  for (const stage of document.querySelectorAll('.desktop-stage')) stage.addEventListener('click', () => {
    if (!compact.matches || !compactInspector) return;
    const hadFocus = stage.parentElement.querySelector('.desktop-inspector').contains(document.activeElement);
    compactInspector = false;
    updatePanels();
    if (hadFocus) byId('desktop-toggle-right').focus();
  });
  byId('desktop-show-log').addEventListener('click', () => {
    openInspector('log');
    selectTab('log', true);
    byId('desktop-tab-log').focus();
  });
  sendRepair.addEventListener('click', async () => {
    const job = currentJob;
    if (!job || sendingRepair) return;
    const notice = byId('desktop-notice');
    sendingRepair = true;
    sendRepair.disabled = assetSendRepair.disabled = true;
    notice.textContent = '正在复制模型到修复项目…';
    try {
      const project = await window.fableDesktop.request('/api/repair/from-job', {id: job.id});
      if (currentJob?.id === job.id) notice.textContent = '已送去修复。';
      if (currentJob?.id === job.id && shell.dataset.area === 'workspace') {
        setArea('repair');
        byId('repair-heading').focus();
        await window.fableRepair.select(project.id);
      }
    } catch (error) {
      if (currentJob?.id === job.id) notice.textContent = error.message;
    } finally {
      sendingRepair = false;
      sendRepair.disabled = assetSendRepair.disabled = false;
    }
  });
  assetSendRepair.addEventListener('click', () => sendRepair.click());
  window.addEventListener('fablespool-repair-source', ({detail}) => {
    setArea('workspace');
    location.hash = detail;
  });
  form.addEventListener('input', () => { submittedDraft = false; dirtyDraft = true; });
  form.addEventListener('reset', () => { submittedDraft = false; dirtyDraft = false; });
  window.addEventListener('desktop-preference-changed', ({detail}) => {
    if (detail.name === 'followLog') {
      const follow = byId('desktop-follow-log');
      follow.checked = detail.value;
      follow.dispatchEvent(new Event('change'));
    }
  });
  byId('desktop-follow-log').addEventListener('change', (event) => {
    const log = byId('run-log');
    if (event.target.checked) log.scrollTop = log.scrollHeight;
  });
  byId('run-log').addEventListener('scroll', (event) => {
    const log = event.currentTarget;
    if (log.clientHeight && log.scrollHeight - log.scrollTop - log.clientHeight > 25) byId('desktop-follow-log').checked = false;
  }, {passive: true});

  document.addEventListener('keydown', (event) => {
    if (event.isComposing || event.keyCode === 229 || event.defaultPrevented) return;
    const key = event.key.toLowerCase();
    if (document.querySelector('dialog:modal')) return;
    if (event.ctrlKey && !event.altKey && !event.shiftKey && key === ',') {
      if (!byId('open-settings').disabled) {
        event.preventDefault();
        byId('open-settings').click();
      }
    } else if (event.ctrlKey && !event.altKey && !event.shiftKey && ['n', 'f'].includes(key)) {
      event.preventDefault();
      if (shell.dataset.area === 'repair') {
        if (key === 'n') byId('repair-import').click();
        else byId('repair-search').focus();
      } else if (key === 'n') newTask();
      else searchTasks();
    } else if (event.ctrlKey && event.shiftKey && key === 's' && shell.dataset.area === 'workspace') {
      const save = byId('desktop-save').querySelector('a');
      if (save) { event.preventDefault(); save.click(); }
    } else if (key === 'escape') {
      if (byId('provider-credentials').open || byId('service-model-picker')?.open) return;
      const menu = menus.find(item => item.open);
      if (menu) {
        event.preventDefault();
        menu.open = false;
        menu.querySelector('summary').focus();
      } else if (shell.dataset.area === 'workspace' && narrow.matches && sidebarOpen) {
        sidebarOpen = false;
        updatePanels();
        byId('desktop-toggle-left').focus();
      } else if (shell.dataset.area === 'settings') settings.close();
      else if (shell.dataset.area === 'workspace' && compact.matches && compactInspector) {
        compactInspector = false;
        updatePanels();
        byId('desktop-toggle-right').focus();
      }
    }
  });

  function renderQueue(jobs, selected) {
    if (firstQueue && !selected && preferences.get('restoreTask')) {
      const previous = readPreference('last-task');
      if (/^[a-f0-9]{32}$/.test(previous || '')) location.hash = selected = previous;
    }
    firstQueue = false;
    if (selected !== lastSelection) {
      lastSelection = selected;
      savePreference('last-task', selected);
    }
    const root = byId('queue-body');
    const query = byId('desktop-search').value.trim().toLocaleLowerCase('zh-CN');
    const matches = jobs;
    root.setAttribute('aria-busy', 'false');
    if (!matches.length) {
      root.replaceChildren(element('p', query ? '没有匹配的任务。' : '暂无任务。', 'empty'));
      return;
    }
    const fragments = document.createDocumentFragment();
    const active = (job) => ['running', 'queued'].includes(displayStatus(job));
    for (const [label, group] of [['运行中', matches.filter(active)], ['最近任务', matches.filter((job) => !active(job))]]) {
      if (!group.length) continue;
      const heading = element('h2', label);
      const list = element('ul', '', 'run-list');
      for (const job of group) {
        const state = displayStatus(job);
        const row = element('li');
        const link = element('a', '', 'run-link');
        const title = element('strong', job.request.title);
        const icon = element('span', '◇', 'run-symbol');
        icon.setAttribute('aria-hidden', 'true');
        const status = element('span', statusNames[state] || '', 'run-status');
        if (['failed', 'blocked', 'import_held'].includes(state)) status.dataset.tone = 'alert';
        else if (active(job)) status.dataset.tone = 'active';
        link.href = `#${job.id}`;
        link.title = `${job.request.title} · ${modeNames[job.request.mode]} · ${status.textContent}`;
        if (job.id === selected) link.setAttribute('aria-current', 'true');
        link.append(icon, title, status);
        link.addEventListener('click', (event) => {
          if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
          event.preventDefault();
          setArea('workspace');
          if (narrow.matches) {
            sidebarOpen = false;
            updatePanels();
            byId('main').focus();
          }
          if (selectedRun() !== job.id) location.hash = job.id;
        });
        row.append(link);
        list.append(row);
      }
      fragments.append(heading, list);
    }
    const focused = document.activeElement?.closest('.run-link')?.getAttribute('href');
    root.replaceChildren(fragments);
    if (focused) [...root.querySelectorAll('.run-link')].find((link) => link.getAttribute('href') === focused)?.focus({preventScroll: true});
  }

  function renderTask(job) {
    const switched = currentJob?.id !== job?.id;
    currentJob = job;
    const active = job && ['running', 'queued'].includes(displayStatus(job));
    const draft = !job;
    shell.dataset.draft = String(draft);
    byId('desktop-references').hidden = !draft;
    byId('desktop-production').hidden = draft;
    byId('desktop-draft-form').hidden = !draft;
    byId('desktop-task-params').hidden = draft;
    byId('desktop-tab-log').disabled = draft;
    byId('desktop-tab-assets').disabled = draft;
    byId('desktop-draft-action').hidden = !draft;
    byId('create-message').hidden = !draft;
    byId('desktop-run-actions').hidden = draft;
    sendRepair.hidden = !(['completed', 'awaiting_slice', 'sliced', 'printed'].includes(job?.status) &&
      job.artifacts?.some(name => /^(?:model|part|bust)\.stl$|^(?:asset|preview|raw)\.glb$/.test(name)));
    assetSendRepair.hidden = sendRepair.hidden;
    save.hidden = true;
    save.replaceChildren();
    commands.get('save').disabled = true;
    commands.get('save').title = '资产完整输出后可另存 ZIP。';
    updateCaption();
    if (switched) {
      followJobTab = !job || !inspectorTabs.has(job.id);
      if (compact.matches) compactInspector = draft && !narrow.matches;
      byId('desktop-notice').textContent = '';
      updatePanels();
    }
    if (followJobTab || switched) {
      const suggested = active ? 'log' : (job?.status !== 'completed' || preferences.get('showAssets') ? 'assets' : 'log');
      selectTab(draft ? 'params' : inspectorTabs.get(job.id) || suggested);
    }
    if (job) {
      const pairs = [
        ['执行模式', modeNames[job.request.mode]], ['规划模型', job.models.planning], ['几何模型', job.models.geometry],
        ['生成精度', job.request.quality_preset === 'precision' ? '高精度' : null],
        ['交付用途', {print: '3D 打印', digital: '完整数字资产'}[job.request.delivery]],
        ['高度', `${job.request.height_mm_including_base ?? job.request.height_mm} mm`],
        ['尺寸公差', job.request.tolerance_mm && `±${job.request.tolerance_mm} mm`], ['质量要求', job.request.description],
        ['状态', job.compatibility_error || statusNames[displayStatus(job)]],
      ];
      const length = job.request.length_mm;
      const width = job.request.width_mm;
      if (length || width) pairs.splice(4, 0, ['长宽', [length && `长 ${length} mm`, width && `宽 ${width} mm`].filter(Boolean).join(' · ')]);
      const rows = pairs.filter(([, value]) => value).map(([label, value]) => {
        const row = element('div');
        row.append(element('dt', label), element('dd', value));
        return row;
      });
      byId('desktop-task-params').replaceChildren(...rows);
    }
  }

  window.fableWorkbenchLayout = {
    renderQueue, renderTask, updateCaption,
    forgetTask(id) {
      if (readPreference('last-task') === id) savePreference('last-task', '');
    },
    bundle(link) {
      link.title = '另存 ZIP (Ctrl+Shift+S)';
      save.replaceChildren(link);
      save.hidden = false;
      commands.get('save').disabled = shell.dataset.area !== 'workspace';
      commands.get('save').removeAttribute('title');
    },
    notice: byId('desktop-notice'),
    submitted() { submittedDraft = true; },
    draftEdited: () => dirtyDraft,
    followLog: byId('desktop-follow-log'),
  };
  document.addEventListener('DOMContentLoaded', () => setArea(workbenchArea), {once: true});
})();
