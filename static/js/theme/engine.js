/* Mesin tema Hifa (murni, tanpa DOM).
 *
 * Tiga lapis token:
 *   1. Preset palette (hex seed primary, accent, base, fg) + preset gaya.
 *   2. Modifier (saturasi, kontras, radius, bayangan, transparansi, blur,
 *      border, kepadatan, gerak, latar).
 *   3. Token semantik (--surface, --fg, --primary, ...) dihitung dalam OKLCH
 *      dan dijaga agar memenuhi kontras WCAG AA.
 *
 * Modul ini dipakai browser (controller/studio) dan Node (tes unit).
 */

import {
  BACKGROUNDS,
  DEFAULT_MODIFIERS,
  DEFAULT_STATE,
  MODIFIER_RANGES,
  PALETTES,
  SCHEMA_VERSION,
  STORAGE_KEY,
  STYLES,
} from './presets.js';

export * from './presets.js';

const EPSILON = 0.0002;

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function clamp01(value) {
  return clamp(value, 0, 1);
}

/* ===== Konversi warna: sRGB <-> OKLab/OKLCH ===== */

export function hexToLinear(hex) {
  const clean = String(hex).trim().replace(/^#/, '');
  const full =
    clean.length === 3
      ? clean
          .split('')
          .map((ch) => ch + ch)
          .join('')
      : clean;
  if (!/^[0-9a-fA-F]{6}$/.test(full)) {
    throw new Error(`Warna hex tidak valid: ${hex}`);
  }
  const channels = [0, 2, 4].map((index) => parseInt(full.slice(index, index + 2), 16) / 255);
  return channels.map((channel) =>
    channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4,
  );
}

export function linearToSrgb(channel) {
  const value = clamp01(channel);
  return value <= 0.0031308 ? value * 12.92 : 1.055 * value ** (1 / 2.4) - 0.055;
}

export function linearToOklab([r, g, b]) {
  const l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b;
  const m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b;
  const s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b;
  const lRoot = Math.cbrt(l);
  const mRoot = Math.cbrt(m);
  const sRoot = Math.cbrt(s);
  return [
    0.2104542553 * lRoot + 0.793617785 * mRoot - 0.0040720468 * sRoot,
    1.9779984951 * lRoot - 2.428592205 * mRoot + 0.4505937099 * sRoot,
    0.0259040371 * lRoot + 0.7827717662 * mRoot - 0.808675766 * sRoot,
  ];
}

export function oklabToLinear([lightness, a, b]) {
  const lRoot = lightness + 0.3963377774 * a + 0.2158037573 * b;
  const mRoot = lightness - 0.1055613458 * a - 0.0638541728 * b;
  const sRoot = lightness - 0.0894841775 * a - 1.291485548 * b;
  const l = lRoot ** 3;
  const m = mRoot ** 3;
  const s = sRoot ** 3;
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
}

export function hexToOklch(hex) {
  const [lightness, a, b] = linearToOklab(hexToLinear(hex));
  const chroma = Math.sqrt(a * a + b * b);
  let hue = (Math.atan2(b, a) * 180) / Math.PI;
  if (hue < 0) hue += 360;
  return { l: clamp01(lightness), c: Math.max(0, chroma), h: hue };
}

export function oklchToLinear(color) {
  const hue = (color.h * Math.PI) / 180;
  const a = color.c * Math.cos(hue);
  const b = color.c * Math.sin(hue);
  return oklabToLinear([color.l, a, b]);
}

function inGamut([r, g, b]) {
  return [r, g, b].every((channel) => channel >= -EPSILON && channel <= 1 + EPSILON);
}

/** Petakan warna OKLCH ke dalam gamut sRGB dengan menurunkan chroma. */
export function gamutMap(color) {
  const lightness = clamp01(color.l);
  const chroma = Math.max(0, color.c);
  const hue = ((color.h % 360) + 360) % 360;
  if (lightness <= 0.0005) return { l: 0, c: 0, h: hue };
  if (lightness >= 0.9995) return { l: 1, c: 0, h: hue };
  if (chroma <= 0.0001) return { l: lightness, c: 0, h: hue };
  if (inGamut(oklchToLinear({ l: lightness, c: chroma, h: hue }))) {
    return { l: lightness, c: chroma, h: hue };
  }
  let low = 0;
  let high = chroma;
  for (let step = 0; step < 24; step += 1) {
    const mid = (low + high) / 2;
    if (inGamut(oklchToLinear({ l: lightness, c: mid, h: hue }))) low = mid;
    else high = mid;
  }
  return { l: lightness, c: low, h: hue };
}

export function toLinearRgb(color) {
  const mapped = gamutMap(color);
  return oklchToLinear(mapped).map(clamp01);
}

export function relativeLuminance(color) {
  const [r, g, b] = toLinearRgb(color);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrastRatio(first, second) {
  const lightA = relativeLuminance(first);
  const lightB = relativeLuminance(second);
  const lighter = Math.max(lightA, lightB);
  const darker = Math.min(lightA, lightB);
  return (lighter + 0.05) / (darker + 0.05);
}

export function formatOklch(color, alpha = 1) {
  const mapped = gamutMap(color);
  const parts = [
    mapped.l.toFixed(4),
    mapped.c.toFixed(4),
    (((mapped.h % 360) + 360) % 360).toFixed(1),
  ];
  if (alpha < 0.999) {
    return `oklch(${parts.join(' ')} / ${clamp01(alpha).toFixed(3)})`;
  }
  return `oklch(${parts.join(' ')})`;
}

/** Representasi hex untuk pratinjau/ekspor; dipetakan balik dari OKLCH. */
export function oklchToHex(color) {
  const linear = toLinearRgb(color);
  const channels = linear.map((channel) =>
    Math.round(clamp01(linearToSrgb(channel)) * 255)
      .toString(16)
      .padStart(2, '0'),
  );
  return `#${channels.join('')}`;
}

/* ===== Operasi OKLCH ===== */

/* Campuran di ruang OKLab: interpolasi hue membuat warna status berbelok ke
   hue permukaan (mis. hijau menjadi ungu di atas kanvas lavender). */
function mix(first, second, weightSecond) {
  const t = clamp01(weightSecond);
  const toAB = ({ c, h }) => [c * Math.cos((h * Math.PI) / 180), c * Math.sin((h * Math.PI) / 180)];
  const [a1, b1] = toAB(first);
  const [a2, b2] = toAB(second);
  const a = a1 + (a2 - a1) * t;
  const b = b1 + (b2 - b1) * t;
  return {
    l: first.l + (second.l - first.l) * t,
    c: Math.hypot(a, b),
    h: ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360,
  };
}

function applyModifiers(color, modifiers) {
  return {
    l: clamp01(0.5 + (color.l - 0.5) * modifiers.contrast),
    c: Math.max(0, color.c * modifiers.saturation),
    h: color.h,
  };
}

function shiftLightness(color, delta) {
  return { ...color, l: clamp01(color.l + delta) };
}

function lowerChroma(color, maxChroma) {
  return color.c <= maxChroma ? color : { ...color, c: maxChroma };
}

/**
 * Pastikan `foreground` mencapai rasio kontras minimum terhadap `background`.
 * Menyesuaikan lightness OKLCH foreground seperlunya.
 */
export function ensureContrast(foreground, background, minRatio, direction = 'auto') {
  if (contrastRatio(foreground, background) >= minRatio) {
    return { color: foreground, adjusted: false, ratio: contrastRatio(foreground, background) };
  }
  const bgLight = relativeLuminance(background);
  const directions =
    direction === 'auto' ? (bgLight > 0.4 ? ['darken', 'lighten'] : ['lighten', 'darken']) : [direction];
  for (const choice of directions) {
    const target = choice === 'darken' ? 0 : 1;
    const candidate = { ...foreground, l: target };
    if (contrastRatio(candidate, background) < minRatio) continue;
    let low = 0;
    let high = 1;
    for (let step = 0; step < 28; step += 1) {
      const mid = (low + high) / 2;
      const l = foreground.l + (target - foreground.l) * mid;
      const probe = { ...foreground, l };
      if (contrastRatio(probe, background) >= minRatio) high = mid;
      else low = mid;
    }
    const color = { ...foreground, l: foreground.l + (target - foreground.l) * high };
    return { color, adjusted: true, ratio: contrastRatio(color, background) };
  }
  return {
    color: foreground,
    adjusted: false,
    ratio: contrastRatio(foreground, background),
  };
}

function pickOnColor(background) {
  const white = { l: 1, c: 0, h: 0 };
  const ink = { l: 0.16, c: 0.012, h: background.h };
  const best = contrastRatio(background, white) >= contrastRatio(background, ink) ? white : ink;
  // Nada tengah: tinta gelap belum cukup, pakai hitam murni.
  return contrastRatio(background, best) >= 4.5 ? best : { l: 0, c: 0, h: 0 };
}

/** Jaga kontras terhadap beberapa latar sekaligus (arah penyesuaian sama). */
function ensureAgainst(color, backgrounds, minRatio, direction) {
  let result = color;
  let adjusted = false;
  for (const background of backgrounds) {
    const step = ensureContrast(result, background, minRatio, direction);
    result = step.color;
    adjusted ||= step.adjusted;
  }
  return { color: result, adjusted };
}

/* ===== Resolusi state ===== */

function sanitizeNumber(key, value) {
  const range = MODIFIER_RANGES[key];
  if (!range || typeof value !== 'number' || !Number.isFinite(value)) return undefined;
  return clamp(value, range.min, range.max);
}

/** Bersihkan input (localStorage/impor) menjadi state tema yang valid. */
export function resolveState(input) {
  const source = input && typeof input === 'object' ? input : {};
  const palette = Object.hasOwn(PALETTES, source.palette) ? source.palette : DEFAULT_STATE.palette;
  const style = Object.hasOwn(STYLES, source.style) ? source.style : DEFAULT_STATE.style;
  const scheme = ['light', 'dark', 'system'].includes(source.scheme) ? source.scheme : DEFAULT_STATE.scheme;
  const modifiers = {};
  const rawModifiers = source.modifiers && typeof source.modifiers === 'object' ? source.modifiers : {};
  for (const key of Object.keys(MODIFIER_RANGES)) {
    const value = sanitizeNumber(key, rawModifiers[key]);
    if (value !== undefined) modifiers[key] = value;
  }
  if (typeof rawModifiers.background === 'string' && Object.hasOwn(BACKGROUNDS, rawModifiers.background)) {
    modifiers.background = rawModifiers.background;
  }
  return { version: SCHEMA_VERSION, palette, style, scheme, modifiers };
}

export function resolveModifiers(state) {
  const resolved = { ...DEFAULT_MODIFIERS, ...STYLES[state.style].mods, ...state.modifiers };
  const clean = {};
  for (const key of Object.keys(MODIFIER_RANGES)) {
    clean[key] = sanitizeNumber(key, resolved[key]) ?? DEFAULT_MODIFIERS[key];
  }
  clean.background = Object.hasOwn(BACKGROUNDS, resolved.background)
    ? resolved.background
    : DEFAULT_MODIFIERS.background;
  return clean;
}

export function resolveScheme(state, prefersDark = false) {
  if (state.scheme === 'system') return prefersDark ? 'dark' : 'light';
  return state.scheme;
}

/** State awal yang disarankan gaya: gaya gelap memilih skema gelap. */
export function applyStyleToState(state, styleId) {
  const clean = resolveState(state);
  if (!Object.hasOwn(STYLES, styleId)) return clean;
  const preferred = STYLES[styleId].preferredScheme;
  return { ...clean, style: styleId, scheme: preferred || clean.scheme };
}

/* ===== Perhitungan token semantik ===== */

const STATUS_SEEDS = {
  light: {
    success: { l: 0.5, c: 0.13, h: 152 },
    warning: { l: 0.6, c: 0.14, h: 70 },
    danger: { l: 0.54, c: 0.19, h: 25 },
    info: { l: 0.53, c: 0.13, h: 242 },
  },
  dark: {
    success: { l: 0.76, c: 0.14, h: 152 },
    warning: { l: 0.8, c: 0.14, h: 78 },
    danger: { l: 0.73, c: 0.16, h: 25 },
    info: { l: 0.75, c: 0.12, h: 242 },
  },
};

function deriveStatus(seed, scheme, surfaces, modifiers) {
  const surface = surfaces[0];
  const direction = scheme === 'dark' ? 'lighten' : 'darken';
  let solid = ensureContrast(applyModifiers(seed, modifiers), surface, scheme === 'dark' ? 5 : 4.6, direction).color;
  // Permukaan dinetralkan dulu agar tint tetap terbaca sebagai warna status.
  const neutral = lowerChroma(surface, 0.012);
  let soft = mix(solid, neutral, 0.84);
  // Badge memakai warna solid sebagai teks di atas soft.
  for (let pass = 0; pass < 3; pass += 1) {
    solid = ensureContrast(solid, soft, 4.55, direction).color;
    soft = mix(solid, neutral, 0.84);
  }
  return { solid, soft, onSolid: pickOnColor(solid) };
}

/**
 * Hitung token semantik lengkap dari state tema.
 * @returns {{tokens: Record<string, object>, cssVars: Record<string,string>, cssText: string,
 *   resolvedScheme: 'light'|'dark', modifiers: object, state: object, meta: object}}
 */
export function computeTheme(inputState, options = {}) {
  const state = resolveState(inputState);
  const modifiers = resolveModifiers(state);
  const resolvedScheme = resolveScheme(state, Boolean(options.prefersDark));
  const palette = PALETTES[state.palette];
  const seeds = palette[resolvedScheme];
  const mods = modifiers;
  let adjustments = 0;

  const seedBase = applyModifiers(hexToOklch(seeds.base), mods);
  const seedFg = applyModifiers(hexToOklch(seeds.fg), mods);
  const seedPrimary = applyModifiers(hexToOklch(seeds.primary), mods);
  const seedAccent = applyModifiers(hexToOklch(seeds.accent), mods);

  let surface;
  let surfaceRaised;
  let surfaceMuted;
  let surfaceInput;
  let fgMuted;
  let fgSubtle;
  let line;
  let lineStrong;

  if (resolvedScheme === 'light') {
    surface = lowerChroma(seedBase, 0.06);
    surfaceRaised = lowerChroma(shiftLightness(surface, 0.03), 0.03);
    surfaceMuted = lowerChroma(shiftLightness(surface, -0.035), 0.05);
    surfaceInput = lowerChroma(shiftLightness(surface, -0.02), 0.045);
  } else {
    const elevation = { raised: 0.045, muted: 0.07, input: 0.1, ...palette.elevation?.dark };
    surface = lowerChroma(seedBase, 0.07);
    surfaceRaised = lowerChroma(shiftLightness(surface, elevation.raised), 0.055);
    surfaceMuted = lowerChroma(shiftLightness(surface, elevation.muted), 0.06);
    surfaceInput = lowerChroma(shiftLightness(surface, elevation.input), 0.06);
  }
  surface = clampL(surface);
  surfaceRaised = clampL(surfaceRaised);
  surfaceMuted = clampL(surfaceMuted);
  surfaceInput = clampL(surfaceInput);

  const prefer = resolvedScheme === 'dark' ? 'lighten' : 'darken';
  // Teks dipakai di semua lapisan, jadi kontras dijaga terhadap semuanya.
  const surfaces = [surface, surfaceRaised, surfaceMuted, surfaceInput];

  // Teks utama & turunannya; hierarki dijaga lewat target kontras berbeda.
  const fgResult = ensureContrast(seedFg, surface, resolvedScheme === 'dark' ? 11 : 9, prefer);
  const fg = lowerChroma(fgResult.color, 0.08);
  if (fgResult.adjusted) adjustments += 1;

  const mutedTarget = resolvedScheme === 'dark' ? 7 : 6.2;
  const mutedBase = ensureContrast(mix(fg, surface, 0.32), surface, mutedTarget, prefer);
  const mutedResult = ensureAgainst(mutedBase.color, surfaces, 4.6, prefer);
  fgMuted = lowerChroma(mutedResult.color, 0.06);
  if (mutedBase.adjusted || mutedResult.adjusted) adjustments += 1;

  const subtleResult = ensureAgainst(mix(fg, surface, 0.5), surfaces, 4.6, prefer);
  fgSubtle = lowerChroma(subtleResult.color, 0.05);
  if (subtleResult.adjusted) adjustments += 1;

  // Garis & border.
  line = lowerChroma(
    resolvedScheme === 'light' ? mix(seedFg, surface, 0.88) : mix(seedFg, surface, 0.84),
    0.022,
  );
  const strongSeed = resolvedScheme === 'light' ? mix(seedFg, surface, 0.52) : mix(seedFg, surface, 0.48);
  const strongResult = ensureContrast(lowerChroma(strongSeed, 0.03), surface, 3.1, prefer);
  lineStrong = strongResult.color;
  if (strongResult.adjusted) adjustments += 1;

  // Warna utama + turunannya.
  const primaryResult = ensureAgainst(lowerChroma(seedPrimary, 0.24), surfaces, 4.6, prefer);
  let primary = lowerChroma(primaryResult.color, 0.24);
  if (primaryResult.adjusted) adjustments += 1;

  const softWeight = resolvedScheme === 'dark' ? 0.84 : 0.89;
  let primarySoft = mix(primary, surface, softWeight);
  for (let pass = 0; pass < 3; pass += 1) {
    primary = ensureContrast(primary, primarySoft, 4.6, prefer).color;
    primarySoft = mix(primary, surface, softWeight);
  }
  const primaryLines = lowerChroma(mix(primary, surface, 0.58), 0.14);
  const primaryLine = ensureContrast(primaryLines, surface, 1.7, prefer).color;

  const onPrimary = pickOnColor(primary);
  const hoverDelta = resolvedScheme === 'light' ? -0.045 : 0.05;
  let primaryHover = shiftLightness(primary, hoverDelta);
  const hoverResult = ensureContrast(primaryHover, surface, 4.5, prefer);
  primaryHover = hoverResult.color;
  if (contrastRatio(primaryHover, onPrimary) < 4.5) {
    primaryHover = ensureContrast(primaryHover, onPrimary, 4.5, 'auto').color;
  }

  // Aksen sekunder (highlight, grafik, elemen dekoratif).
  const accentBase = lowerChroma(seedAccent, 0.24);
  const accentResult = ensureContrast(accentBase, surface, resolvedScheme === 'dark' ? 4.5 : 3.2, prefer);
  let accent = accentResult.color;
  if (accentResult.adjusted) adjustments += 1;
  const accentSoft = mix(accent, surface, resolvedScheme === 'dark' ? 0.84 : 0.88);
  const accentForSoft = ensureContrast(accent, accentSoft, 4.5, prefer);
  accent = accentForSoft.color;
  const accentLine = ensureContrast(lowerChroma(mix(accent, surface, 0.58), 0.14), surface, 1.7, prefer).color;
  const onAccent = pickOnColor(accent);

  // Token status.
  const statusSeeds = { ...STATUS_SEEDS[resolvedScheme], ...palette.status?.[resolvedScheme] };
  const status = {};
  for (const [name, seed] of Object.entries(statusSeeds)) {
    status[name] = deriveStatus(seed, resolvedScheme, surfaces, mods);
  }

  const surfaceOpacity = clamp01(mods.surfaceOpacity);
  const tokens = {
    surface,
    'surface-raised': surfaceRaised,
    'surface-muted': surfaceMuted,
    'surface-input': surfaceInput,
    line,
    'line-strong': lineStrong,
    fg,
    'fg-muted': fgMuted,
    'fg-subtle': fgSubtle,
    primary,
    'primary-hover': primaryHover,
    'primary-soft': primarySoft,
    'primary-line': primaryLine,
    'on-primary': onPrimary,
    accent,
    'accent-soft': accentSoft,
    'accent-line': accentLine,
    'on-accent': onAccent,
    'success': status.success.solid,
    'success-soft': status.success.soft,
    'on-success': status.success.onSolid,
    'warning': status.warning.solid,
    'warning-soft': status.warning.soft,
    'on-warning': status.warning.onSolid,
    'danger': status.danger.solid,
    'danger-soft': status.danger.soft,
    'on-danger': status.danger.onSolid,
    'info': status.info.solid,
    'info-soft': status.info.soft,
    'on-info': status.info.onSolid,
  };

  const transparentKeys = new Set(['surface-raised']);
  const cssVars = {};
  for (const [name, color] of Object.entries(tokens)) {
    const alpha = transparentKeys.has(name) ? surfaceOpacity : 1;
    cssVars[`--${name}`] = formatOklch(color, alpha);
  }
  cssVars['--hifa-radius-scale'] = String(round(mods.radiusScale, 2));
  cssVars['--hifa-shadow-intensity'] = String(round(mods.shadowIntensity, 2));
  cssVars['--hifa-density'] = String(round(mods.density, 2));
  cssVars['--hifa-blur'] = `${Math.round(mods.blur)}px`;
  cssVars['--hifa-border-width'] = `${round(mods.borderWidth, 1)}px`;
  cssVars['--hifa-motion-scale'] = String(round(mods.motionScale, 2));
  cssVars['--hifa-surface-opacity'] = String(round(surfaceOpacity, 2));
  cssVars['--theme-color'] = oklchToHex(primary);

  const pairs = {
    'fg/surface': [fg, surface, 4.5],
    'fg/surface-raised': [fg, surfaceRaised, 4.5],
    'fg-muted/surface': [fgMuted, surface, 4.5],
    'fg-subtle/surface': [fgSubtle, surface, 4.5],
    'primary/surface': [primary, surface, 4.5],
    'on-primary/primary': [onPrimary, primary, 4.5],
    'primary/primary-soft': [primary, primarySoft, 4.5],
    'accent/surface': [accent, surface, 3],
    'line-strong/surface': [lineStrong, surface, 3],
  };
  for (const [name, value] of Object.entries(status)) {
    pairs[`${name}/${name}-soft`] = [value.solid, value.soft, 4.5];
    pairs[`on-${name}/${name}`] = [value.onSolid, value.solid, 4.5];
  }
  for (const [name, background] of [['raised', surfaceRaised], ['muted', surfaceMuted], ['input', surfaceInput]]) {
    pairs[`fg/surface-${name}`] = [fg, background, 4.5];
    pairs[`fg-muted/surface-${name}`] = [fgMuted, background, 4.5];
    pairs[`fg-subtle/surface-${name}`] = [fgSubtle, background, 4.5];
    pairs[`primary/surface-${name}`] = [primary, background, 4.5];
  }
  pairs['on-primary/primary-hover'] = [onPrimary, primaryHover, 4.5];
  pairs['on-accent/accent'] = [onAccent, accent, 4.5];
  const contrast = {};
  let aa = true;
  for (const [label, [foreground, background, minimum]] of Object.entries(pairs)) {
    const ratio = contrastRatio(foreground, background);
    contrast[label] = { ratio: round(ratio, 2), minimum, pass: ratio + 1e-6 >= minimum };
    if (!contrast[label].pass) aa = false;
  }

  const cssText = Object.entries(cssVars)
    .map(([name, value]) => `${name}: ${value};`)
    .join(' ');

  return {
    state,
    resolvedScheme,
    modifiers,
    tokens,
    cssVars,
    cssText,
    meta: {
      palette: palette.id,
      paletteName: palette.name,
      style: state.style,
      styleName: STYLES[state.style].name,
      resolvedScheme,
      contrast,
      aa,
      adjustments,
    },
  };
}

function round(value, digits) {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function clampL(color) {
  return { ...color, l: clamp01(color.l) };
}

/* ===== Serialisasi & impor ===== */

export function serializeState(state) {
  return JSON.stringify(resolveState(state), null, 2);
}

/** Parse JSON ekspor/impor; melempar Error dengan pesan Indonesia bila gagal. */
export function parseImportedState(text) {
  let parsed;
  try {
    parsed = JSON.parse(String(text));
  } catch {
    throw new Error('JSON tema tidak valid.');
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('Format tema harus berupa objek JSON.');
  }
  if (parsed.version && parsed.version !== SCHEMA_VERSION) {
    throw new Error(`Versi tema ${parsed.version} tidak didukung (versi saat ini ${SCHEMA_VERSION}).`);
  }
  if (parsed.palette && !Object.hasOwn(PALETTES, parsed.palette)) {
    throw new Error(`Palet "${parsed.palette}" tidak dikenal.`);
  }
  if (parsed.style && !Object.hasOwn(STYLES, parsed.style)) {
    throw new Error(`Gaya "${parsed.style}" tidak dikenal.`);
  }
  if (parsed.scheme && !['light', 'dark', 'system'].includes(parsed.scheme)) {
    throw new Error(`Skema "${parsed.scheme}" tidak dikenal.`);
  }
  return resolveState(parsed);
}

export function storageKey() {
  return STORAGE_KEY;
}

export function defaultState() {
  return resolveState(DEFAULT_STATE);
}
