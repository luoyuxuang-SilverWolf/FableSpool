(() => {
  const chrome = document.querySelector('.window-chrome');
  const appWindow = window.__TAURI__?.window?.getCurrentWindow();
  if (!appWindow) return;

  const error = chrome.querySelector('.window-error');
  const maximize = chrome.querySelector('[data-window-action="toggleMaximize"]');
  let resizeTimer;
  let queryId = 0;
  async function updateMaximized() {
    const id = ++queryId;
    const maximized = await appWindow.isMaximized();
    if (id !== queryId) return;
    const label = maximized ? '还原窗口' : '最大化';
    maximize.toggleAttribute('data-maximized', maximized);
    maximize.setAttribute('aria-label', label);
    maximize.title = label;
  }

  function showError() {
    error.hidden = false;
    error.textContent = '窗口操作失败，请重试。';
  }

  for (const button of chrome.querySelectorAll('[data-window-action]')) {
    button.addEventListener('click', async () => {
      error.hidden = true;
      try {
        await appWindow[button.dataset.windowAction]();
        if (button === maximize) await updateMaximized();
      } catch {
        showError();
      }
    });
  }
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => updateMaximized().catch(showError), 80);
  });
  updateMaximized().catch(showError);
})();
