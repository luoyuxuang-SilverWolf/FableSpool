(() => {
  const { invoke, convertFileSrc } = window.__TAURI__.core;
  const paths = new Map();
  const saving = new Set();
  const byId = (id) => document.getElementById(id);

  async function waitForOperation(id, signal) {
    for (;;) {
      signal?.throwIfAborted();
      const result = await invoke('engine_operation_status', {id});
      if (result.state === 'completed') return result.value;
      await new Promise(resolve => setTimeout(resolve, 400));
    }
  }

  window.fableDesktop = {
    async importRepair() {
      try {
        const result = await invoke('choose_repair_model');
        return result ? await waitForOperation(result.operation_id) : null;
      } catch (error) {
        throw window.fableClient.requestError(error);
      }
    },

    async request(path, body, signal) {
      signal?.throwIfAborted();
      try {
        let result = await invoke('workbench_request', { path, body });
        if (result.operation_id) result = await waitForOperation(result.operation_id, signal);
        signal?.throwIfAborted();
        for (const [route, file] of Object.entries(result.assets || {})) paths.set(route, file);
        return result.value;
      } catch (error) {
        throw window.fableClient.requestError(error);
      }
    },

    mediaUrl(path) {
      const [route, revision] = path.split('?');
      const file = paths.get(route);
      return file ? convertFileSrc(file) + (revision ? '?' + revision : '') : '';
    },

    async saveAsset(path, filename, onSave) {
      try {
        const result = await invoke('save_asset', { path, filename });
        if (!result?.operation_id) return result;
        onSave?.();
        return await waitForOperation(result.operation_id);
      } catch (error) {
        throw window.fableClient.requestError(error);
      }
    },

    saveLink(link, filename, message) {
      const path = link.getAttribute('href');
      link.removeAttribute('download');
      link.addEventListener('click', async (event) => {
        event.preventDefault();
        if (saving.has(path)) return;
        saving.add(path);
        link.setAttribute('aria-busy', 'true');
        try {
          const result = await window.fableDesktop.saveAsset(path, filename, () => {
            message.textContent = '正在校验并保存资产…';
          });
          if (result) message.textContent = `已保存 ${result.name}。`;
        } catch (error) {
          message.textContent = window.fableClient.requestError(error).message;
        } finally {
          saving.delete(path);
          link.removeAttribute('aria-busy');
        }
      });
    },
  };

  const tools = byId('check-environment');
  if (tools) {
    const pick = document.createElement('button');
    pick.type = 'button';
    pick.className = 'btn btn--secondary';
    pick.textContent = '选择工具目录';
    tools.after(' ', pick);
    pick.addEventListener('click', async () => {
      const message = byId('environment-message');
      pick.disabled = true;
      try {
        const selected = await invoke('choose_tools');
        if (selected) {
          window.dispatchEvent(new Event('cloud-settings-saved'));
          message.textContent = `已选择 ${selected.path}。可点击检查环境查看依赖状态。`;
        }
      } catch (error) {
        message.textContent = String(error);
      } finally {
        pick.disabled = false;
      }
    });

    const importLink = document.createElement('a');
    importLink.href = '/history-import/index.html';
    importLink.className = 'btn btn--secondary';
    importLink.textContent = '导入旧任务';
    const importTools = byId('desktop-import-tools');
    if (importTools) importTools.append(importLink);
    else byId('refresh')?.before(importLink);
  }

  for (const anchor of document.querySelectorAll('.provider-console-link')) {
    anchor.removeAttribute('target');
    const hint = anchor.querySelector('.visually-hidden');
    if (hint) hint.textContent = '（在默认浏览器打开）';
    anchor.addEventListener('click', async (event) => {
      event.preventDefault();
      try {
        await invoke('open_provider', { url: anchor.getAttribute('href') });
      } catch (error) {
        const message = document.createElement('p');
        message.setAttribute('role', 'status');
        message.textContent = String(error);
        anchor.after(message);
      }
    });
  }
})();
