import assert from 'node:assert/strict';
import test from 'node:test';
import { readBootCache, serializeBootCache } from './controller.js';

import {
  DEFAULT_MODIFIERS,
  DEFAULT_STATE,
  PALETTES,
  STORAGE_KEY,
  STYLES,
  applyStyleToState,
  computeTheme,
  contrastRatio,
  defaultState,
  ensureContrast,
  formatOklch,
  gamutMap,
  hexToOklch,
  oklchToHex,
  oklchToLinear,
  parseImportedState,
  resolveScheme,
  resolveState,
  serializeState,
  toLinearRgb,
} from './engine.js';

const WHITE = { l: 1, c: 0, h: 0 };
const BLACK = { l: 0, c: 0, h: 0 };

test('konversi hex <-> OKLCH mendekati nilai asli', () => {
  for (const palette of Object.values(PALETTES)) {
    for (const scheme of ['light', 'dark']) {
      for (const hex of Object.values(palette[scheme])) {
        const oklch = hexToOklch(hex);
        const back = oklchToHex(oklch);
        const original = hex.toLowerCase();
        for (let index = 1; index < 7; index += 1) {
          const diff = Math.abs(parseInt(back.slice(index, index + 1), 16) - parseInt(original.slice(index, index + 1), 16));
          assert.ok(diff <= 2, `${hex} -> ${back}`);
        }
      }
    }
  }
});

test('gamutMap menjaga chroma dalam gamut sRGB', () => {
  const mapped = gamutMap({ l: 0.74, c: 0.42, h: 150 });
  assert.ok(mapped.c < 0.42);
  const linear = toLinearRgb({ l: 0.74, c: 0.42, h: 150 });
  for (const channel of linear) assert.ok(channel >= 0 && channel <= 1);
});

test('contrastRatio sesuai rumus WCAG', () => {
  assert.equal(Number(contrastRatio(WHITE, BLACK).toFixed(2)), 21);
  assert.equal(contrastRatio(WHITE, WHITE), 1);
  assert.ok(contrastRatio(hexToOklch('#767676'), WHITE) >= 4.5);
  assert.ok(contrastRatio(hexToOklch('#767676'), WHITE) < 4.6);
});

test('ensureContrast menyesuaikan lightness seperlunya', () => {
  const pale = hexToOklch('#dddddd');
  const result = ensureContrast(pale, WHITE, 9, 'darken');
  assert.equal(result.adjusted, true);
  assert.ok(contrastRatio(result.color, WHITE) >= 9);
  const already = ensureContrast(BLACK, WHITE, 9, 'darken');
  assert.equal(already.adjusted, false);
});

test('computeTheme default Studio Mobile lolos WCAG AA', () => {
  const theme = computeTheme(defaultState());
  assert.equal(theme.state.palette, 'studio-mobile');
  assert.equal(theme.state.style, 'studio-rack');
  assert.equal(theme.meta.paletteName, 'Studio Mobile');
  assert.equal(theme.resolvedScheme, 'dark');
  assert.equal(theme.meta.aa, true);
  for (const [label, entry] of Object.entries(theme.meta.contrast)) {
    assert.ok(entry.pass, label);
  }
  for (const token of [
    '--surface', '--surface-raised', '--fg', '--primary', '--on-primary',
    '--accent', '--success', '--danger', '--hifa-radius-scale', '--theme-color',
  ]) {
    assert.ok(theme.cssVars[token], token);
  }
  assert.equal(theme.cssVars['--hifa-radius-scale'], '0.55');
  assert.equal(theme.cssVars['--hifa-shadow-intensity'], '0.8');
  assert.equal(theme.modifiers.background, 'plain');
  assert.match(theme.cssText, /--primary: oklch\(/);
});

test('cache anti-FOUC hanya dipakai untuk skema yang cocok', () => {
  const lightTheme = computeTheme({ ...defaultState(), scheme: 'light' });
  const darkTheme = computeTheme({ ...defaultState(), scheme: 'dark' });
  const cache = serializeBootCache(darkTheme);

  assert.equal(readBootCache(cache, 'dark'), darkTheme.cssText);
  assert.equal(readBootCache(cache, 'light'), null);
  assert.equal(readBootCache('{invalid json', 'light'), null);
  assert.equal(readBootCache(serializeBootCache(lightTheme), 'light'), lightTheme.cssText);
});

test('cache anti-FOUC menyimpan atribut dokumen untuk dipulihkan sebelum paint', () => {
  const theme = computeTheme({
    ...defaultState(),
    palette: 'berry-bloom',
    style: 'liquid-glass',
    scheme: 'dark',
    modifiers: { surfaceOpacity: 0.6, blur: 16, background: 'mesh', motionScale: 0 },
  });
  const cache = JSON.parse(serializeBootCache(theme));

  assert.equal(cache.scheme, 'dark');
  assert.equal(cache.css, theme.cssText);
  assert.deepEqual(cache.attrs, {
    palette: 'berry-bloom',
    style: 'liquid-glass',
    scheme: 'dark',
    bg: 'mesh',
    blur: 'on',
    surface: 'glass',
    motion: 'reduced',
    themeColor: theme.cssVars['--theme-color'],
  });
});

test('semua palet, skema, dan gaya memenuhi kontras AA', () => {
  for (const palette of Object.keys(PALETTES)) {
    for (const scheme of ['light', 'dark']) {
      for (const style of Object.keys(STYLES)) {
        const theme = computeTheme({ palette, style, scheme });
        assert.equal(theme.meta.aa, true, `${palette}/${style}/${scheme}`);
        assert.equal(
          theme.modifiers.surfaceOpacity < 1,
          STYLES[style].mods.surfaceOpacity < 1,
          `${palette}/${style}/${scheme}`,
        );
      }
    }
  }
});

test('modifier ekstrem tetap menjaga kontras teks AA', () => {
  const variants = [
    { saturation: 0, contrast: 0.8 },
    { saturation: 1.6, contrast: 1.3 },
    { saturation: 0, contrast: 1.3, radiusScale: 2, shadowIntensity: 0, borderWidth: 3 },
    { surfaceOpacity: 0.5, blur: 28, motionScale: 0, density: 1.25 },
  ];
  for (const palette of Object.keys(PALETTES)) {
    for (const scheme of ['light', 'dark']) {
      for (const modifiers of variants) {
        const theme = computeTheme({ palette, scheme, modifiers });
        assert.equal(theme.meta.aa, true, JSON.stringify({ palette, scheme, modifiers }));
      }
    }
  }
});

test('modifier memengaruhi token CSS', () => {
  const opaque = computeTheme({ ...defaultState(), style: 'bento-clean', modifiers: { surfaceOpacity: 1 } });
  const glass = computeTheme({
    ...defaultState(),
    style: 'liquid-glass',
    modifiers: { surfaceOpacity: 0.6, blur: 16, radiusScale: 1.8, background: 'mesh' },
  });
  assert.equal(opaque.cssVars['--hifa-surface-opacity'], '1');
  assert.ok(!opaque.cssVars['--surface-raised'].includes('/'));
  assert.equal(glass.cssVars['--hifa-surface-opacity'], '0.6');
  assert.match(glass.cssVars['--surface-raised'], /\/ 0\.600\)$/);
  assert.equal(glass.cssVars['--hifa-blur'], '16px');
  assert.equal(glass.cssVars['--hifa-radius-scale'], '1.8');
  assert.equal(glass.modifiers.background, 'mesh');

  const gray = computeTheme(defaultState(), {});
  const desaturated = computeTheme({ ...defaultState(), modifiers: { saturation: 0 } });
  assert.ok(desaturated.tokens.primary.c === 0);
  assert.ok(gray.tokens.primary.c > 0);
});

test('resolveState membersihkan input tidak valid', () => {
  const resolved = resolveState({
    palette: 'tidak-ada',
    style: 'tidak-ada',
    scheme: 'neon',
    modifiers: { radiusScale: 99, saturation: 'banyak', background: 'fire', blur: -10 },
  });
  assert.equal(resolved.palette, DEFAULT_STATE.palette);
  assert.equal(resolved.style, DEFAULT_STATE.style);
  assert.equal(resolved.scheme, DEFAULT_STATE.scheme);
  assert.equal(resolved.modifiers.radiusScale, 2);
  assert.equal(resolved.modifiers.blur, 0);
  assert.equal(resolved.modifiers.saturation, undefined);
  assert.equal(resolved.modifiers.background, undefined);
});

test('skema sistem mengikuti preferensi perangkat', () => {
  assert.equal(resolveScheme({ ...DEFAULT_STATE, scheme: 'system' }, true), 'dark');
  assert.equal(resolveScheme({ ...DEFAULT_STATE, scheme: 'system' }, false), 'light');
  const theme = computeTheme({ ...defaultState(), scheme: 'system' }, { prefersDark: true });
  assert.equal(theme.resolvedScheme, 'dark');
  assert.equal(theme.state.scheme, 'system');
});

test('gaya dengan preferensi gelap mengganti skema saat dipilih', () => {
  const next = applyStyleToState({ ...defaultState(), scheme: 'light' }, 'aurora-dark');
  assert.equal(next.style, 'aurora-dark');
  assert.equal(next.scheme, 'dark');
  const keep = applyStyleToState({ ...defaultState(), scheme: 'dark' }, 'bento-clean');
  assert.equal(keep.scheme, 'dark');
  assert.equal(keep.style, 'bento-clean');
});

test('serialisasi dan impor state tervalidasi', () => {
  const state = resolveState({ palette: 'berry-bloom', style: 'neural', scheme: 'dark', modifiers: { density: 0.9 } });
  const text = serializeState(state);
  const parsed = parseImportedState(text);
  assert.deepEqual(parsed, resolveState({ ...state, style: 'studio-rack' }));

  assert.throws(() => parseImportedState('bukan json'), /JSON tema tidak valid/);
  assert.throws(() => parseImportedState('[]'), /harus berupa objek/);
  assert.throws(() => parseImportedState('{"palette":"neon"}'), /tidak dikenal/);
  assert.throws(() => parseImportedState('{"style":"neon"}'), /tidak dikenal/);
  assert.throws(() => parseImportedState('{"scheme":"neon"}'), /tidak dikenal/);
  assert.throws(() => parseImportedState('{"version":99}'), /tidak didukung/);
});

test('konstanta publik konsisten', () => {
  assert.equal(STORAGE_KEY, 'hifa-theme:v1');
  assert.equal(Object.keys(PALETTES).length, 8);
  assert.equal(Object.keys(STYLES).length, 8);
  assert.equal(Object.keys(DEFAULT_MODIFIERS).length, 10);
  assert.ok(formatOklch({ l: 0.5, c: 0.1, h: 120 }).startsWith('oklch(0.5000 0.1000 120.0'));
  assert.ok(oklchToLinear({ l: 0.5, c: 0.1, h: 120 }).length === 3);
});

test('warna status tidak berbelok hue saat dicampur permukaan', () => {
  for (const palette of Object.keys(PALETTES)) {
    for (const scheme of ['light', 'dark']) {
      const { tokens } = computeTheme({ palette, scheme });
      const delta = Math.abs(((tokens['success-soft'].h - tokens.success.h + 540) % 360) - 180);
      // Hanya bermakna bila warna soft cukup berkroma.
      if (tokens['success-soft'].c > 0.04) assert.ok(delta < 60, `${palette}/${scheme}: ${delta}`);
    }
  }
});

test('tokens.css sinkron dengan engine', async () => {
  const { readFile } = await import('node:fs/promises');
  const css = await readFile(new URL('../../css/theme/tokens.css', import.meta.url), 'utf8');
  for (const scheme of ['light', 'dark']) {
    const { cssVars } = computeTheme({ ...defaultState(), scheme });
    for (const [name, value] of Object.entries(cssVars)) assert.ok(css.includes(`${name}: ${value};`), name);
  }
});
