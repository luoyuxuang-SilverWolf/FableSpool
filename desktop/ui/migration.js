(() => {
  const { invoke } = window.__TAURI__.core;
  const nav = document.getElementById('settings-nav');
  const body = document.getElementById('settings-body');
  const dialog = document.getElementById('cloud-settings');
  if (!nav || !body || !dialog) return;

  const tab = document.createElement('button');
  tab.type = 'button';
  tab.id = 'settings-migration-tab';
  tab.setAttribute('role', 'tab');
  tab.setAttribute('aria-controls', 'settings-migration');
  tab.setAttribute('aria-selected', 'false');
  tab.tabIndex = -1;
  tab.innerHTML = '<span aria-hidden="true">↔</span>存储与迁移';
  nav.append(tab);

  const panel = document.createElement('section');
  panel.id = 'settings-migration';
  panel.className = 'settings-section';
  panel.setAttribute('role', 'tabpanel');
  panel.setAttribute('aria-labelledby', tab.id);
  panel.tabIndex = 0;
  panel.hidden = true;
  panel.innerHTML = `
    <h3 class="preferences-page-title">存储与迁移</h3>
    <section class="preferences-card">
      <h4>模型导出</h4>
      <dl class="settings-record-values">
        <div><dt>默认保存位置</dt><dd id="migration-export-path">读取中</dd></div>
      </dl>
      <p class="help">另存模型时，可以为这一次导出更改位置和文件名。</p>
      <div class="dialog-actions">
        <button type="button" class="btn btn--secondary" id="migration-export-choose">选择文件夹</button>
        <button type="button" class="btn btn--secondary" id="migration-export-reset" hidden>恢复默认</button>
      </div>
      <p role="status" class="settings-status" id="migration-export-status"></p>
    </section>
    <section class="preferences-card">
      <h4>工作区</h4>
      <dl class="settings-record-values">
        <div><dt>工作区</dt><dd id="migration-workspace">读取中</dd></div>
        <div><dt>本地工具</dt><dd id="migration-tools">读取中</dd></div>
        <div><dt>可用空间</dt><dd id="migration-space">读取中</dd></div>
      </dl>
      <button type="button" class="btn btn--secondary" id="migration-choose-tools">重新定位工具</button>
    </section>
    <section class="preferences-card">
      <h4>迁移旧工作台</h4>
      <p class="help">选择旧 data 目录并核对内容。开始复制前请退出旧工作台的后台服务。</p>
    <div class="dialog-actions">
      <button type="button" class="btn btn--secondary" id="migration-source">扫描旧数据</button>
      <button type="button" class="btn btn--primary" id="migration-start" hidden>开始迁移</button>
      <button type="button" class="btn btn--secondary" id="migration-resume" hidden>继续迁移</button>
      <button type="button" class="btn btn--secondary" id="migration-discard" hidden>放弃未完成迁移</button>
      <button type="button" class="btn btn--secondary" id="migration-rollback" hidden>撤销本次迁移</button>
    </div>
    <p class="help" id="migration-preview" hidden></p>
    <div id="migration-options" hidden>
      <label class="check" id="migration-settings-option"><input type="checkbox" id="migration-settings"> 恢复可读的 API 配置与保存记录</label>
      <label class="check" id="migration-conflicts-option" hidden><input type="checkbox" id="migration-skip"> 保留当前记录，跳过编号冲突的旧任务</label>
    </div>
    <p role="status" class="settings-status" id="migration-message"></p>
    <progress id="migration-progress" class="workflow-progress" hidden aria-label="迁移文件校验进度"></progress>
    <div class="settings-record-body" id="migration-report" hidden></div>
    </section>`;
  body.append(panel);

  const lookup = (name) => document.getElementById('migration-' + name);
  const message = lookup('message');
  const progress = lookup('progress');
  const settingText = {skipped: '未选择导入配置', restored: '已恢复可读的配置记录', unreadable: '旧配置无法解密，请重新填写凭据',
    target_unreadable: '当前配置无法读取，请重新填写凭据', unchanged: '已有相同配置', changed: '保留后来保存的桌面配置'};
  let selected;
  let pending = false;
  let polling = false;
  let lastReport = '';
  let exportPending = false;
  const amount = (bytes) => bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(2)} GiB` : `${(bytes / 1024 ** 2).toFixed(1)} MiB`;
  const operate = (action, args) => invoke('migration_action', {action, args});

  function showReport(batch) {
    const host = lookup('report');
    host.hidden = !batch?.report;
    if (!batch?.report) return;
    const report = batch.report;
    const heading = document.createElement('h4');
    heading.textContent = batch.phase === 'rolled_back' ? '本批次已撤销' : '迁移报告';
    const summary = document.createElement('p');
    summary.textContent = `源库 ${report.source_count} 条，导入 ${report.imported.length} 条，待确认恢复 ${report.held} 条，重复 ${report.duplicates} 条，冲突跳过 ${report.skipped_conflicts.length} 条。`;
    const config = document.createElement('p');
    config.className = 'help';
    config.textContent = settingText[batch.phase === 'rolled_back' ? report.settings_rollback : report.settings] || '';
    const warnings = document.createElement('ul');
    for (const [id, issues] of Object.entries(report.warnings)) {
      const row = document.createElement('li');
      row.textContent = `${id.slice(0, 8)} · ${issues.join(' ')}`;
      warnings.append(row);
    }
    for (const id of report.skipped_conflicts) {
      const row = document.createElement('li');
      row.textContent = `${id.slice(0, 8)} · 编号冲突，保留已有任务。`;
      warnings.append(row);
    }
    host.replaceChildren(heading, summary, config, warnings);
  }

  function render({workspace, tools, free_bytes: space, busy, batch}) {
    lookup('workspace').textContent = workspace;
    lookup('tools').textContent = tools;
    lookup('space').textContent = amount(space);
    const paused = batch && !['complete', 'rolled_back', 'abandoned'].includes(batch.phase);
    const preview = Boolean(selected && !paused);
    lookup('source').disabled = pending || busy || !!paused;
    lookup('choose-tools').disabled = pending || busy;
    lookup('start').hidden = !preview;
    lookup('start').disabled = pending || !selected || (selected.conflicts.length > 0 && !lookup('skip').checked);
    lookup('options').hidden = !preview;
    lookup('preview').hidden = !preview;
    lookup('resume').hidden = !paused || busy;
    lookup('discard').hidden = !paused || busy || batch.phase !== 'copy';
    lookup('rollback').hidden = busy || batch?.phase !== 'complete';
    for (const name of ['resume', 'discard', 'rollback']) lookup(name).disabled = pending;
    progress.hidden = !paused;
    progress.max = batch?.total || 1;
    progress.value = batch?.verified || 0;
    if (paused) {
      message.dataset.state = batch.error ? 'error' : '';
      message.textContent = busy ? (batch.phase === 'copy' ? `已校验 ${batch.verified} / ${batch.total} 条任务。` : '正在更新工作区。') :
        (batch.error || '迁移已暂停，可继续上一次操作。');
    } else if (!pending) {
      message.dataset.state = operationError ? 'error' : '';
      message.textContent = operationError || (batch?.phase === 'complete' ? '迁移完成。待恢复任务可从运行记录打开。' : '');
    }
    if (batch && ['complete', 'rolled_back'].includes(batch.phase) && lastReport !== `${batch.id}:${batch.phase}`) {
      lastReport = `${batch.id}:${batch.phase}`;
      showReport(batch);
      window.dispatchEvent(new Event('cloud-settings-saved'));
    } else if (!batch?.report) {
      lastReport = '';
      showReport(null);
    }
  }

  let operationError = '';
  let pollingTimer;
  function visible() { return !document.hidden && dialog.open && !panel.closest('[hidden]'); }

  async function refresh() {
    clearTimeout(pollingTimer);
    if (polling || pending || !visible()) return;
    polling = true;
    let repeat = false;
    try {
      const status = await operate('status');
      if (visible()) render(status);
      repeat = status.busy;
    } catch (error) {
      message.dataset.state = 'error';
      message.textContent = window.fableClient.requestError(error).message;
      repeat = true;
    } finally {
      polling = false;
      if (repeat && visible()) pollingTimer = setTimeout(refresh, 1500);
    }
  }

  async function act(callback) {
    if (pending) return;
    pending = true;
    clearTimeout(pollingTimer);
    operationError = '';
    message.dataset.state = '';
    message.textContent = '正在处理…';
    for (const button of panel.querySelectorAll('button:not([id^="migration-export-"])')) button.disabled = true;
    try { await callback(); }
    catch (error) {
      operationError = window.fableClient.requestError(error).message;
      message.dataset.state = 'error';
      message.textContent = operationError;
    }
    finally { pending = false; await refresh(); }
  }

  async function updateExport(action, reset) {
    if (exportPending) return;
    exportPending = true;
    const status = lookup('export-status');
    const choose = lookup('export-choose');
    const resetButton = lookup('export-reset');
    choose.disabled = resetButton.disabled = true;
    try {
      const location = await invoke(action, reset === undefined ? {} : {reset});
      if (location) {
        lookup('export-path').textContent = location.path;
        resetButton.hidden = !location.custom;
        status.dataset.state = location.fallback ? 'error' : '';
        status.textContent = location.fallback ? '原保存文件夹不可写，已使用工作区内的 exports 文件夹。' : '';
      }
    } catch (error) {
      status.dataset.state = 'error';
      status.textContent = String(error);
      if (action === 'export_location') lookup('export-path').textContent = '暂不可用';
    } finally {
      exportPending = false;
      choose.disabled = resetButton.disabled = false;
    }
  }

  tab.addEventListener('click', () => {
    queueMicrotask(refresh);
    updateExport('export_location');
  });
  lookup('export-choose').addEventListener('click', () => updateExport('configure_export_location', false));
  lookup('export-reset').addEventListener('click', () => updateExport('configure_export_location', true));
  lookup('skip').addEventListener('change', refresh);
  lookup('choose-tools').addEventListener('click', () => act(async () => {
    if (await invoke('choose_tools')) window.dispatchEvent(new Event('cloud-settings-saved'));
  }));
  lookup('source').addEventListener('click', () => act(async () => {
    const result = await invoke('migration_source');
    if (!result) return;
    selected = result;
    lookup('preview').textContent = `${result.source} · ${result.total} 条任务，预计导入 ${result.new} 条，${result.held} 条待确认恢复。缺少文件 ${result.missing} 条，已有 ${result.duplicates} 条，冲突 ${result.conflicts.length} 条，预计复制 ${amount(result.bytes)}。`;
    lookup('settings-option').hidden = !result.settings;
    lookup('settings').checked = false;
    lookup('conflicts-option').hidden = !result.conflicts.length;
    lookup('skip').checked = false;
  }));
  lookup('start').addEventListener('click', () => act(async () => {
    await operate('start', {token: selected.token, import_settings: lookup('settings').checked, skip_conflicts: lookup('skip').checked});
    selected = null;
  }));
  lookup('resume').addEventListener('click', () => act(() => operate('resume')));
  lookup('discard').addEventListener('click', async () => {
    if (await window.fableClient.confirmAction('将清理本次暂存的文件。', '放弃迁移', '放弃')) act(() => operate('discard'));
  });
  lookup('rollback').addEventListener('click', async () => {
    if (await window.fableClient.confirmAction('将撤销本批次的导入记录，并归档已复制的文件。', '撤销导入', '撤销')) act(() => operate('rollback'));
  });
  function visibilityChanged() { if (visible()) refresh(); else clearTimeout(pollingTimer); }
  new MutationObserver(visibilityChanged).observe(panel, {attributes: true, attributeFilter: ['hidden']});
  dialog.addEventListener('close', () => clearTimeout(pollingTimer));
  document.addEventListener('visibilitychange', visibilityChanged);
})();
