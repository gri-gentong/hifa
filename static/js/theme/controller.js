/* Controller tema Hifa untuk browser.
 *
 * Tanggung jawab:
 *  - memuat/menyimpan state tema ke localStorage (`hifa-theme:v1`),
 *  - menerapkan token CSS + atribut root (`dark`, data-hifa-*),
 *  - menyediakan API `window.HifaTheme` untuk shell & Theme Studio,
 *  - menyinkronkan perubahan antar-tab dan preferensi sistem.
 */

import {
  DEFAULT_STATE,
  PALETTES,
  STYLES,
  STORAGE_KEY,
  computeTheme,
  defaultState,
  parseImportedState,
  resolveScheme,
  resolveState,
  serializeState,
} from './engine.js';

export const BOOT_CSS_KEY = 'hifa-theme:css:v5';
const LEGACY_SCHEME_KEY = 'hifa-theme';

let currentState = defaultState();
let currentTheme = computeTheme(currentState);
let messageMedia = null;
const listeners = new Set();

export function documentAttributes(theme) {
  const isGlass = theme.modifiers.surfaceOpacity < 1;
  return {
    palette: theme.state.palette,
    style: theme.state.style,
    scheme: theme.resolvedScheme,
    bg: theme.modifiers.background,
    blur: theme.modifiers.blur > 0 && isGlass ? 'on' : 'off',
    surface: isGlass ? 'glass' : 'solid',
    motion: theme.modifiers.motionScale === 0 ? 'reduced' : 'normal',
    themeColor: theme.cssVars['--theme-color'],
  };
}

export function serializeBootCache(theme) {
  return JSON.stringify({
    scheme: theme.resolvedScheme,
    css: theme.cssText,
    attrs: documentAttributes(theme),
  });
}

export function readBootCache(raw, scheme) {
  try {
    const cache = JSON.parse(raw);
    if (cache?.scheme === scheme && typeof cache.css === 'string') return cache.css;
  } catch {
    return null;
  }
  return null;
}

function prefersDark() {
  if (typeof window.matchMedia !== 'function') return false;
  return window.matchMedia('(prefers-color-scheme: dark)').matches;
}

function readStoredState() {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      return resolveState(parsed);
    }
    const legacy = window.localStorage.getItem(LEGACY_SCHEME_KEY);
    if (legacy === 'dark' || legacy === 'light') {
      return resolveState({ ...DEFAULT_STATE, scheme: legacy });
    }
  } catch {
    /* localStorage diblokir atau isinya rusak: pakai default. */
  }
  return defaultState();
}

function persistBootCache(theme) {
  try {
    window.localStorage.setItem(BOOT_CSS_KEY, serializeBootCache(theme));
  } catch {
    /* Mode privat dengan storage penuh tetap berjalan tanpa persistensi. */
  }
}

function persist(state, theme) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    if (theme) persistBootCache(theme);
  } catch {
    /* Mode privat dengan storage penuh tetap berjalan tanpa persistensi. */
  }
}

function applyToDocument(theme) {
  const root = document.documentElement;
  for (const [name, value] of Object.entries(theme.cssVars)) {
    root.style.setProperty(name, value);
  }
  const attrs = documentAttributes(theme);
  root.classList.toggle('dark', attrs.scheme === 'dark');
  root.dataset.hifaPalette = attrs.palette;
  root.dataset.hifaStyle = attrs.style;
  root.dataset.hifaScheme = attrs.scheme;
  root.dataset.hifaBg = attrs.bg;
  root.dataset.hifaBlur = attrs.blur;
  root.dataset.hifaSurface = attrs.surface;
  root.dataset.hifaMotion = attrs.motion;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', attrs.themeColor);
  document.getElementById('hifa-theme-boot')?.remove();
}

function notify() {
  const detail = { state: currentState, theme: currentTheme };
  for (const listener of listeners) {
    try {
      listener(detail);
    } catch (error) {
      console.error('[HifaTheme] listener gagal:', error);
    }
  }
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent('hifa-theme-change', { detail }));
  }
}

/**
 * Terapkan state tema. `persist` false dipakai saat sinkronisasi antar-tab
 * agar tidak menulis ulang storage tanpa perlu.
 */
export function applyTheme(nextState, { persist: shouldPersist = true, silent = false } = {}) {
  currentState = resolveState(nextState);
  currentTheme = computeTheme(currentState, { prefersDark: prefersDark() });
  applyToDocument(currentTheme);
  if (shouldPersist) persist(currentState, currentTheme);
  if (!silent) notify();
  return currentTheme;
}

export function getState() {
  return { ...currentState, modifiers: { ...currentState.modifiers } };
}

export function getTheme() {
  return currentTheme;
}

export function setState(nextState) {
  return applyTheme(nextState);
}

export function updateState(partial) {
  const merged = {
    ...currentState,
    ...partial,
    modifiers: { ...currentState.modifiers, ...(partial?.modifiers || {}) },
  };
  return applyTheme(merged);
}

export function setScheme(scheme) {
  return applyTheme({ ...currentState, scheme });
}

export function setPalette(palette) {
  if (!Object.hasOwn(PALETTES, palette)) return currentTheme;
  return applyTheme({ ...currentState, palette });
}

export function setStyle(style) {
  if (!Object.hasOwn(STYLES, style)) return currentTheme;
  const preferred = STYLES[style].preferredScheme;
  return applyTheme({ ...currentState, style, scheme: preferred || currentState.scheme });
}

export function setModifier(key, value) {
  return applyTheme({
    ...currentState,
    modifiers: { ...currentState.modifiers, [key]: value },
  });
}

/** Kembalikan penyesuaian manual (modifier) ke default gaya terpilih. */
export function resetModifiers() {
  return applyTheme({ ...currentState, modifiers: {} });
}

/** Kembalikan seluruh tema ke default Studio Mobile. */
export function resetTheme() {
  return applyTheme(defaultState());
}

export function exportState() {
  return serializeState(currentState);
}

export function importState(text) {
  return applyTheme(parseImportedState(text));
}

export function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function setupSystemWatcher() {
  if (typeof window.matchMedia !== 'function') return;
  messageMedia = window.matchMedia('(prefers-color-scheme: dark)');
  const onChange = () => {
    if (currentState.scheme === 'system') applyTheme(currentState, { persist: false });
  };
  if (typeof messageMedia.addEventListener === 'function') messageMedia.addEventListener('change', onChange);
  else if (typeof messageMedia.addListener === 'function') messageMedia.addListener(onChange);
}

function init() {
  if (typeof document === 'undefined') return;
  const stored = readStoredState();
  applyTheme(stored, { persist: false, silent: true });
  persistBootCache(currentTheme);
  setupSystemWatcher();

  window.addEventListener('storage', (event) => {
    if (event.key !== STORAGE_KEY || !event.newValue) return;
    try {
      applyTheme(JSON.parse(event.newValue), { persist: false });
    } catch {
      /* Abaikan nilai rusak dari tab lain. */
    }
  });

  window.HifaTheme = {
    applyTheme,
    getState,
    getTheme,
    setState,
    updateState,
    setScheme,
    setPalette,
    setStyle,
    setModifier,
    resetModifiers,
    resetTheme,
    exportState,
    importState,
    subscribe,
    resolveScheme,
    defaultState,
    storageKey: STORAGE_KEY,
    bootCssKey: BOOT_CSS_KEY,
  };
  document.documentElement.dataset.hifaReady = 'true';
}

if (typeof document !== 'undefined') {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
}
