(() => {
  const key = 'fablespool.desktop.preferences';
  const defaults = Object.freeze({
    theme: 'dark', accent: '#00b96b', zoom: '100', taskSide: 'left',
    mode: 'local', kind: 'figurine', restoreTask: false, followLog: true, showAssets: true,
    localModel: '', cloudModel: '', downloadSource: 'auto',
  });
  const choices = {
    theme: ['dark', 'light', 'system'], zoom: ['80', '90', '100', '110', '125'],
    taskSide: ['left', 'right'], mode: ['local', 'cloud_api'], kind: ['figurine', 'dimension'],
  };
  function valid(name, value) {
    if (name === 'accent') return typeof value === 'string' && /^#[a-f0-9]{6}$/i.test(value);
    if (Object.hasOwn(choices, name)) return choices[name].includes(value);
    if (typeof defaults[name] === 'boolean') return typeof value === 'boolean';
    return Object.hasOwn(defaults, name) && typeof value === 'string' && /^[a-z0-9_.-]{0,96}$/i.test(value);
  }
  let saved;
  try { saved = JSON.parse(localStorage.getItem(key)); } catch { /* use defaults */ }
  let values = Object.fromEntries(Object.entries(defaults).map(([name, value]) =>
    [name, valid(name, saved?.[name]) ? saved[name] : value]));
  if (!saved?.paletteVersion && values.accent.toLowerCase() === '#d7fa9d') values.accent = defaults.accent;
  const system = matchMedia('(prefers-color-scheme: light)');

  function applyAppearance() {
    const root = document.documentElement;
    root.dataset.theme = values.theme === 'system' ? (system.matches ? 'light' : 'dark') : values.theme;
    root.dataset.taskSide = values.taskSide;
    if (values.accent === defaults.accent) {
      for (const property of ['--action', '--action-ink']) root.style.removeProperty(property);
      return;
    }
    const rgb = values.accent.slice(1).match(/../g).map(value => parseInt(value, 16) / 255);
    const channel = value => value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4;
    const luminance = rgb.reduce((sum, value, i) => sum + [.2126, .7152, .0722][i] * channel(value), 0);
    root.style.setProperty('--action', values.accent);
    root.style.setProperty('--action-ink', luminance > .179 ? '#141414' : '#fff');
  }

  async function applyZoom(value) {
    await window.__TAURI__.webview.getCurrentWebview().setZoom(Number(value) / 100);
  }

  async function set(name, value) {
    if (!valid(name, value)) throw new Error('无效的设置值。');
    if (values[name] === value) return;
    const previous = values[name];
    if (name === 'zoom') await applyZoom(value);
    const next = {...values, [name]: value};
    try {
      localStorage.setItem(key, JSON.stringify({...next, paletteVersion: 1}));
    } catch {
      if (name === 'zoom') await applyZoom(previous);
      throw new Error('无法保存设置，请检查工作区是否可写。');
    }
    values = next;
    applyAppearance();
    window.dispatchEvent(new CustomEvent('desktop-preference-changed', {detail: {name, value}}));
  }

  window.fablePreferences = { get: name => values[name], set };
  system.addEventListener('change', applyAppearance);
  applyAppearance();
  if (values.zoom !== defaults.zoom) {
    document.addEventListener('DOMContentLoaded', () => {
      applyZoom(values.zoom).catch(() => {
        values.zoom = defaults.zoom;
        window.dispatchEvent(new CustomEvent('desktop-preference-changed', {detail: {name: 'zoom', value: defaults.zoom}}));
      });
    }, {once: true});
  }
})();
