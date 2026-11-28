(() => {
  function requestError(value, fallback = '本机服务请求失败。') {
    if (value instanceof Error) return value;
    const message = value?.message || value?.error || (typeof value === 'string' && value) || fallback;
    return Object.assign(new Error(message), {
      code: value?.code, retriable: value?.retriable, details: value?.details,
    });
  }

  async function request(path, payload, signal) {
    if (window.fableDesktop) return window.fableDesktop.request(path, payload, signal);
    const response = await fetch(path, payload === undefined ? {signal} : {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload), signal,
    });
    const value = await response.json();
    if (!response.ok) throw Object.assign(requestError(value), {status: response.status});
    return value;
  }

  const operationIds = new Map();
  const taskWrites = new Set();

  async function mutateTask(path, payload) {
    if (taskWrites.has(path)) throw requestError('此任务操作正在提交，请等待结果。');
    taskWrites.add(path);
    try { return await submitTaskOperation(path, payload); }
    finally { taskWrites.delete(path); }
  }

  async function submitTaskOperation(path, payload) {
    const key = 'fablespool.operation:' + path;
    let stored;
    try { stored = sessionStorage.getItem(key); } catch { /* use this page's memory */ }
    const identifier = operationIds.get(path) || stored ||
      Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
    operationIds.set(path, identifier);
    try { sessionStorage.setItem(key, identifier); } catch { /* use this page's memory */ }

    function clear() {
      if (operationIds.get(path) !== identifier) return;
      operationIds.delete(path);
      try { sessionStorage.removeItem(key); } catch { /* memory already cleared */ }
    }

    if (stored) {
      try {
        const saved = await request('/api/job-operations/' + identifier);
        clear();
        return {id: saved.job_id};
      } catch (error) {
        if (error.code !== 'not_found') throw error;
      }
    }
    try {
      const result = await request(path, {...payload, operation_id: identifier});
      clear();
      return result;
    } catch (error) {
      const uncertain = !error.code || error.status >= 500 || [
        'engine_timeout', 'engine_disconnected', 'engine_unavailable', 'engine_io', 'operation_conflict',
      ].includes(error.code);
      if (!uncertain) {
        clear();
        throw error;
      }
      try {
        const result = await request('/api/job-operations/' + identifier);
        clear();
        return {id: result.job_id};
      } catch {
        throw requestError({code: 'operation_unconfirmed', message:
          '暂未确认操作结果。请先查看运行记录；再次执行同一操作会沿用原编号。'});
      }
    }
  }

  function confirmAction(message, title = '确认操作', accept = '继续') {
    const dialog = document.createElement('dialog');
    dialog.className = 'dialog panel fable-confirm';
    const heading = document.createElement('h2');
    heading.id = 'fable-confirm-title';
    heading.textContent = title;
    dialog.setAttribute('aria-labelledby', heading.id);
    const copy = document.createElement('p');
    copy.textContent = message;
    const form = document.createElement('form');
    form.method = 'dialog';
    for (const [label, value, className] of [['取消', 'cancel', 'btn--secondary'], [accept, 'confirm', 'btn--primary']]) {
      const button = document.createElement('button');
      button.type = 'submit';
      button.className = 'btn ' + className;
      button.value = value;
      button.autofocus = value === 'cancel';
      form.append(button);
    }
    dialog.append(heading, copy, form);
    document.body.append(dialog);
    return new Promise(resolve => {
      dialog.addEventListener('close', () => {
        dialog.remove();
        resolve(dialog.returnValue === 'confirm');
      }, {once: true});
      dialog.showModal();
    });
  }

  function attachReferences(form, root) {
    const message = document.getElementById('reference-error');
    function validate(file) {
      if (!file.size || file.size > 5 * 1024 * 1024) return '图片须小于或等于 5 MiB，且文件不能为空。';
      if (file.type ? !['image/png', 'image/jpeg'].includes(file.type) : !/\.(png|jpe?g)$/i.test(file.name)) {
        return '请选择 PNG 或 JPEG 图片。';
      }
      return '';
    }

    for (const slot of root.querySelectorAll('[data-view]')) {
      const input = slot.querySelector('input[type="file"]');
      const thumbnail = slot.querySelector('.reference-preview');
      const filename = slot.querySelector('small');
      const emptyName = filename.textContent;
      const remove = slot.querySelector('button');
      let imageUrl;
      let shownFile;

      function render() {
        const file = input.disabled ? undefined : input.files[0];
        if (file === shownFile) return;
        shownFile = file;
        if (imageUrl) URL.revokeObjectURL(imageUrl);
        imageUrl = undefined;
        thumbnail.textContent = '＋';
        filename.textContent = file?.name || emptyName;
        remove.hidden = !file;
        if (file) {
          imageUrl = URL.createObjectURL(file);
          const image = document.createElement('img');
          image.alt = '';
          image.src = imageUrl;
          thumbnail.replaceChildren(image);
        }
      }

      function report(error) {
        if (error) {
          message.textContent = error;
          message.dataset.view = slot.dataset.view;
          input.setAttribute('aria-invalid', 'true');
        } else {
          if (message.dataset.view === slot.dataset.view) message.textContent = '';
          input.removeAttribute('aria-invalid');
        }
        slot.toggleAttribute('data-invalid', Boolean(error));
      }

      function changed() {
        const error = input.files[0] ? validate(input.files[0]) : '';
        if (error) input.value = '';
        report(error);
        render();
        form.dispatchEvent(new Event('input', {bubbles: true}));
      }

      input.setAttribute('aria-describedby', message.id);
      input.addEventListener('change', changed);
      input.addEventListener('invalid', event => {
        if (!input.validity.valueMissing) return;
        event.preventDefault();
        report('请选择正面参考图。');
        input.focus({preventScroll: true});
        slot.scrollIntoView({block: 'nearest'});
      });
      remove.addEventListener('click', () => { input.value = ''; changed(); input.focus(); });
      form.addEventListener('reset', () => queueMicrotask(() => { report(''); render(); }));
      new MutationObserver(() => {
        if (input.disabled || !input.required && slot.dataset.view === 'front') report('');
        render();
      }).observe(input, {attributes: true, attributeFilter: ['disabled', 'required']});

      slot.addEventListener('dragover', event => {
        if (input.disabled || !event.dataTransfer.types.includes('Files')) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
        slot.setAttribute('data-drop', '');
      });
      slot.addEventListener('dragleave', event => {
        if (!slot.contains(event.relatedTarget)) slot.removeAttribute('data-drop');
      });
      slot.addEventListener('drop', event => {
        event.preventDefault();
        slot.removeAttribute('data-drop');
        if (input.disabled) return;
        if (event.dataTransfer.files.length !== 1) {
          report('每个视角放一张参考图，请分别拖入对应位置。');
          return;
        }
        const file = event.dataTransfer.files[0];
        const error = validate(file);
        if (error) { report(error); return; }
        const transfer = new DataTransfer();
        transfer.items.add(file);
        input.files = transfer.files;
        changed();
      });
    }
    for (const name of ['dragover', 'drop']) {
      document.addEventListener(name, event => {
        if (event.dataTransfer.types.includes('Files')) event.preventDefault();
      });
    }
  }

  window.fableClient = {request, requestError, mutateTask, confirmAction, attachReferences};
})();
