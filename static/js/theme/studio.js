/* Theme Studio Hifa: panel pengaturan tema langsung (tanpa framework).
 *
 * Memakai API controller (`themeApi`) dan data preset. Semua elemen dinamis
 * dibuat lewat DOM API agar teks dari impor/preset tidak pernah disisipkan
 * sebagai HTML mentah.
 */

import {
  BACKGROUNDS,
  MODIFIER_RANGES,
  PALETTES,
  STYLES,
} from './presets.js';
import * as themeApi from './controller.js';

const SCHEME_LABELS = { light: 'Terang', dark: 'Gelap', system: 'Sistem' };
const SWATCH_TOKENS = [
  'surface',
  'surface-raised',
  'surface-muted',
  'fg',
  'fg-muted',
  'fg-subtle',
  'primary',
  'primary-hover',
  'primary-soft',
  'on-primary',
  'accent',
  'line-strong',
  'success',
  'warning',
  'danger',
  'info',
];

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (name === 'className') node.className = value;
    else if (name === 'text') node.textContent = value;
    else if (name === 'style') Object.assign(node.style, value);
    else if (name === 'dataset') Object.assign(node.dataset, value);
    else if (name.startsWith('on') && typeof value === 'function') {
      node.addEventListener(name.slice(2).toLowerCase(), value);
    } else node.setAttribute(name, value === true ? '' : String(value));
  }
  for (const child of Array.isArray(children) ? children : [children]) {
    if (child === undefined || child === null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function notify(type, message) {
  const announcer = document.querySelector('[data-studio-announcer]');
  if (announcer) announcer.textContent = message;
  if (window.HifaToast) window.HifaToast.show({ type, message });
}

function formatModifierValue(key, value, config) {
  const numeric = Number(value);
  let text;
  if (config.unit) {
    text = Number.isInteger(numeric) ? String(numeric) : numeric.toFixed(1);
    text += config.unit;
  } else if (key === 'density' || key === 'saturation' || key === 'contrast') {
    text = numeric.toFixed(2);
  } else {
    text = Number.isInteger(numeric) ? String(numeric) : numeric.toFixed(2);
  }
  return text;
}

function initStudio(root) {
  const els = {
    palettes: root.querySelector('[data-studio-palettes]'),
    paletteName: root.querySelector('[data-studio-palette-name]'),
    styles: root.querySelector('[data-studio-styles]'),
    styleName: root.querySelector('[data-studio-style-name]'),
    schemes: root.querySelector('[data-studio-schemes]'),
    background: root.querySelector('[data-studio-background]'),
    modifiers: root.querySelector('[data-studio-modifiers]'),
    meta: root.querySelector('[data-studio-meta]'),
    aa: root.querySelector('[data-studio-aa]'),
    contrast: root.querySelector('[data-studio-contrast]'),
    swatches: root.querySelector('[data-studio-swatches]'),
    exportArea: root.querySelector('[data-studio-export]'),
    importArea: root.querySelector('[data-studio-import]'),
    importError: root.querySelector('[data-studio-import-error]'),
    reset: document.querySelector('[data-studio-reset]'),
    resetModifiers: root.querySelector('[data-studio-reset-modifiers]'),
    copy: root.querySelector('[data-studio-copy]'),
    download: root.querySelector('[data-studio-download]'),
    applyImport: root.querySelector('[data-studio-apply-import]'),
  };

  const paletteButtons = new Map();
  const styleButtons = new Map();
  const schemeButtons = new Map();
  const modifierInputs = new Map();
  const modifierOutputs = new Map();
  let currentTheme = themeApi.getTheme();

  /* ===== Palet ===== */
  for (const palette of Object.values(PALETTES)) {
    const swatches = el(
      'span',
      { className: 'grid grid-cols-4 gap-1.5' },
      ['primary', 'accent', 'base', 'fg'].map((key) =>
        el('span', {
          className: 'theme-swatch theme-swatch-sm',
          style: { backgroundColor: palette.light[key] },
          dataset: { palette: palette.id, seed: key },
          'aria-hidden': 'true',
        }),
      ),
    );
    const button = el(
      'button',
      {
        type: 'button',
        className:
          'rounded-2xl border border-line bg-surface-raised p-3.5 text-left transition hover:border-primary-line focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary',
        'aria-pressed': 'false',
        onclick: () => {
          themeApi.setPalette(palette.id);
          notify('success', `Palet ${palette.name} diterapkan.`);
        },
      },
      [
        swatches,
        el('span', { className: 'mt-2.5 block text-sm font-bold', text: palette.name }),
        el('span', { className: 'mt-0.5 block text-xs leading-snug text-fg-muted', text: palette.description }),
      ],
    );
    paletteButtons.set(palette.id, button);
    els.palettes?.append(button);
  }

  /* ===== Gaya ===== */
  for (const style of Object.values(STYLES)) {
    const badge = style.preferredScheme
      ? el('span', {
          className: 'rounded-full bg-surface-muted px-2 py-0.5 text-xs font-semibold text-fg-muted',
          text: style.preferredScheme === 'dark' ? 'Disarankan gelap' : 'Disarankan terang',
        })
      : null;
    const body = el('span', { className: 'block' }, [
      el('span', { className: 'flex items-center gap-2' }, [
        el('span', { className: 'text-sm font-bold', text: style.name }),
        badge,
      ]),
      el('span', { className: 'mt-0.5 block text-xs leading-snug text-fg-muted', text: style.description }),
    ]);
    const button = el(
      'button',
      {
        type: 'button',
        className:
          'rounded-2xl border border-line bg-surface-raised p-3.5 text-left transition hover:border-primary-line focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary',
        'aria-pressed': 'false',
        onclick: () => {
          themeApi.setStyle(style.id);
          notify('success', `Gaya ${style.name} diterapkan.`);
        },
      },
      body,
    );
    styleButtons.set(style.id, button);
    els.styles?.append(button);
  }

  /* ===== Skema ===== */
  for (const [value, label] of Object.entries(SCHEME_LABELS)) {
    const button = el('button', {
      type: 'button',
      className: 'rounded-lg px-3 py-1.5 text-xs font-semibold transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary',
      'aria-pressed': 'false',
      'data-scheme': value,
      text: label,
      onclick: () => {
        themeApi.setScheme(value);
        notify('success', `Skema ${label.toLowerCase()} diterapkan.`);
      },
    });
    schemeButtons.set(value, button);
    els.schemes?.append(button);
  }

  /* ===== Latar ===== */
  if (els.background) {
    for (const [value, label] of Object.entries(BACKGROUNDS)) {
      els.background.append(el('option', { value, text: label }));
    }
    els.background.addEventListener('change', () => {
      themeApi.setModifier('background', els.background.value);
      notify('success', `Latar ${BACKGROUNDS[els.background.value]} diterapkan.`);
    });
  }

  /* ===== Modifier ===== */
  for (const [key, config] of Object.entries(MODIFIER_RANGES)) {
    const inputId = `theme-mod-${key}`;
    const output = el('output', {
      for: inputId,
      className: 'rounded-full bg-surface-muted px-2 py-0.5 font-mono text-xs font-semibold text-fg',
      text: formatModifierValue(key, currentTheme.modifiers[key], config),
    });
    const input = el('input', {
      id: inputId,
      type: 'range',
      className: 'theme-range mt-2',
      min: config.min,
      max: config.max,
      step: config.step,
      value: String(currentTheme.modifiers[key]),
      'data-modifier': key,
      'aria-describedby': `${inputId}-hint`,
    });
    input.addEventListener('input', () => {
      themeApi.setModifier(key, Number(input.value));
    });
    input.addEventListener('change', () => {
      notify('success', `${config.label} diubah ke ${formatModifierValue(key, input.value, config)}.`);
    });
    modifierInputs.set(key, input);
    modifierOutputs.set(key, output);
    els.modifiers?.append(
      el('div', { className: 'rounded-xl border border-line bg-surface-muted/40 p-3.5' }, [
        el('div', { className: 'flex items-center justify-between gap-2' }, [
          el('label', { for: inputId, className: 'text-xs font-semibold text-fg-muted', text: config.label }),
          output,
        ]),
        input,
        el('p', { id: `${inputId}-hint`, className: 'mt-1 text-xs text-fg-subtle', text: config.hint }),
      ]),
    );
  }

  /* ===== Aksi ===== */
  els.reset?.addEventListener('click', () => {
    themeApi.resetTheme();
    if (els.importError) els.importError.textContent = '';
    notify('success', 'Tema dikembalikan ke default Hifa.');
  });
  els.resetModifiers?.addEventListener('click', () => {
    themeApi.resetModifiers();
    notify('success', 'Penyesuaian dikembalikan ke preset gaya.');
  });
  els.copy?.addEventListener('click', async () => {
    const text = themeApi.exportState();
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
      else {
        els.exportArea?.select();
        document.execCommand('copy');
      }
      notify('success', 'JSON tema disalin.');
    } catch {
      notify('error', 'Gagal menyalin JSON. Salin manual dari kotak ekspor.');
    }
  });
  els.download?.addEventListener('click', () => {
    const blob = new Blob([themeApi.exportState()], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = el('a', { href: url, download: 'hifa-tema.json' });
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    notify('success', 'Berkas tema diunduh.');
  });
  els.applyImport?.addEventListener('click', () => {
    const raw = (els.importArea?.value || '').trim();
    if (!raw) {
      if (els.importError) els.importError.textContent = 'Tempel JSON tema terlebih dahulu.';
      return;
    }
    try {
      themeApi.importState(raw);
      if (els.importError) els.importError.textContent = '';
      notify('success', 'Tema hasil impor diterapkan.');
    } catch (error) {
      if (els.importError) els.importError.textContent = error.message;
    }
  });

  /* ===== Render dari state aktif ===== */
  function toggleButton(button, active) {
    if (!button) return;
    button.setAttribute('aria-pressed', active ? 'true' : 'false');
    button.classList.toggle('border-primary', active);
    button.classList.toggle('ring-2', active);
    button.classList.toggle('ring-primary/30', active);
    button.classList.toggle('bg-primary-soft', active);
  }

  function renderContrast(theme) {
    if (!els.contrast) return;
    els.contrast.replaceChildren();
    for (const [label, result] of Object.entries(theme.meta.contrast)) {
      const pass = result.pass;
      els.contrast.append(
        el('li', { className: 'flex items-center justify-between gap-3 rounded-lg bg-surface-muted/50 px-3 py-2' }, [
          el('span', { className: 'min-w-0' }, [
            el('span', { className: 'block truncate font-mono text-xs text-fg', text: label }),
            el('span', { className: 'block text-xs text-fg-subtle', text: `Minimum ${result.minimum}:1` }),
          ]),
          el('span', { className: 'flex shrink-0 items-center gap-2' }, [
            el('span', { className: 'font-mono text-xs font-semibold', text: `${Number(result.ratio).toFixed(2)}:1` }),
            el('span', {
              className: `rounded-full px-2 py-0.5 text-xs font-semibold ${
                pass ? 'bg-success-soft text-success' : 'bg-danger-soft text-danger'
              }`,
              text: pass ? 'Lolos' : 'Gagal',
            }),
          ]),
        ]),
      );
    }
  }

  function renderSwatches(theme) {
    if (!els.swatches) return;
    els.swatches.replaceChildren();
    for (const token of SWATCH_TOKENS) {
      const value = theme.cssVars[`--${token}`] || '';
      els.swatches.append(
        el('div', { className: 'min-w-0' }, [
          el('span', {
            className: 'block h-9 rounded-lg border border-line',
            style: { backgroundColor: `var(--${token})` },
            title: `${token}: ${value}`,
            'aria-hidden': 'true',
          }),
          el('span', { className: 'mt-1 block truncate font-mono text-xs text-fg-subtle', text: token }),
        ]),
      );
    }
  }

  function render(theme) {
    currentTheme = theme;
    const state = theme.state;
    for (const swatch of els.palettes?.querySelectorAll('[data-seed]') || []) {
      const { palette, seed } = swatch.dataset;
      swatch.style.backgroundColor = PALETTES[palette][theme.resolvedScheme][seed];
    }
    for (const [id, button] of paletteButtons) toggleButton(button, state.palette === id);
    for (const [id, button] of styleButtons) toggleButton(button, state.style === id);
    for (const [value, button] of schemeButtons) {
      const active = state.scheme === value;
      button.setAttribute('aria-pressed', active ? 'true' : 'false');
      button.classList.toggle('bg-primary', active);
      button.classList.toggle('text-on-primary', active);
      button.classList.toggle('text-fg-muted', !active);
    }
    if (els.paletteName) els.paletteName.textContent = theme.meta.paletteName;
    if (els.styleName) els.styleName.textContent = theme.meta.styleName;
    if (els.background) els.background.value = theme.modifiers.background;
    for (const [key, input] of modifierInputs) {
      const value = theme.modifiers[key];
      if (document.activeElement !== input) input.value = String(value);
      const config = MODIFIER_RANGES[key];
      const output = modifierOutputs.get(key);
      if (output) output.textContent = formatModifierValue(key, value, config);
    }
    if (els.meta) {
      const schemeText =
        state.scheme === 'system'
          ? `Sistem (${SCHEME_LABELS[theme.resolvedScheme]})`
          : SCHEME_LABELS[theme.resolvedScheme];
      els.meta.textContent = `${theme.meta.paletteName} · ${theme.meta.styleName} · ${schemeText}`;
    }
    if (els.aa) {
      els.aa.textContent = theme.meta.aa ? 'Kontras AA terjaga' : 'Kontras perlu ditinjau';
      els.aa.className = `rounded-full px-2.5 py-1 text-xs font-semibold ${
        theme.meta.aa ? 'bg-success-soft text-success' : 'bg-danger-soft text-danger'
      }`;
      els.aa.title = `${theme.meta.adjustments} penyesuaian lightness otomatis`;
    }
    if (els.exportArea) els.exportArea.value = themeApi.exportState();
    renderContrast(theme);
    renderSwatches(theme);
  }

  themeApi.subscribe(({ theme }) => render(theme));
  render(themeApi.getTheme());
}

function start() {
  const root = document.querySelector('[data-theme-studio]');
  if (root) initStudio(root);
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', start, { once: true });
} else {
  start();
}
