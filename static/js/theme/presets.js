/* Preset palette dan gaya tema Hifa. Semua nilai warna berupa hex seed;
   engine mengonversinya ke OKLCH dan menurunkan token semantik. */

export const STORAGE_KEY = 'hifa-theme:v1';
export const SCHEMA_VERSION = 1;

export const PALETTES = {
  'studio-mobile': {
    id: 'studio-mobile',
    name: 'Studio Mobile',
    description: 'Panel abu-biru gelap dengan aksen oranye dan hijau ala DAW seluler.',
    light: { primary: '#a45500', accent: '#4a7a1c', base: '#e6ebee', fg: '#1d272d' },
    dark: { primary: '#ff9f2e', accent: '#9bd65a', base: '#29333a', fg: '#e9eff2' },
    /* Selisih lightness OKLCH terhadap surface; input dibuat cekung. */
    elevation: { dark: { raised: 0.045, muted: 0.08, input: -0.045 } },
    /* Peringatan dibuat kuning agar tidak tertukar dengan primary oranye. */
    status: { dark: { warning: { l: 0.86, c: 0.15, h: 98 } } },
  },
  forest: {
    id: 'forest',
    name: 'Hifa Command',
    description: 'Teal kontras tinggi dengan koral aksi dan tipografi nila yang tegas.',
    light: { primary: '#075d68', accent: '#d45a3c', base: '#f4f5ff', fg: '#1b1542' },
    dark: { primary: '#5cd6c3', accent: '#ff9b77', base: '#16123a', fg: '#f2f0ff' },
  },
  'muted-earth': {
    id: 'muted-earth',
    name: 'Muted Earth',
    description: 'Tanah, kayu, dan kertas alami yang lembut.',
    light: { primary: '#6b4f3a', accent: '#a8743c', base: '#f5f1ea', fg: '#2b2118' },
    dark: { primary: '#c9a27e', accent: '#dfa96a', base: '#14100c', fg: '#f5eee6' },
  },
  'aurora-mesh': {
    id: 'aurora-mesh',
    name: 'Aurora Mesh',
    description: 'Ungu-biru elektrik dengan gradien cahaya kutub.',
    light: { primary: '#4f46e5', accent: '#0ea5e9', base: '#f4f5ff', fg: '#1b1833' },
    dark: { primary: '#9b8cff', accent: '#4dd6ff', base: '#090916', fg: '#f0efff' },
  },
  'coastal-mist': {
    id: 'coastal-mist',
    name: 'Coastal Mist',
    description: 'Teal pesisir yang sejuk dan lapang.',
    light: { primary: '#0f6b7a', accent: '#3b82a0', base: '#f2f7f8', fg: '#122a30' },
    dark: { primary: '#6cc5d4', accent: '#7db8df', base: '#071316', fg: '#eef8fa' },
  },
  'citrus-grove': {
    id: 'citrus-grove',
    name: 'Citrus Grove',
    description: 'Hijau limau segar dengan aksen oranye cerah.',
    light: { primary: '#4d7c0f', accent: '#d97706', base: '#f8f7ed', fg: '#22270f' },
    dark: { primary: '#a3d053', accent: '#f6ad55', base: '#0f1207', fg: '#f6f8e9' },
  },
  'berry-bloom': {
    id: 'berry-bloom',
    name: 'Berry Bloom',
    description: 'Magenta beri yang ekspresif untuk brand berani.',
    light: { primary: '#9d2865', accent: '#c2418f', base: '#faf4f8', fg: '#2d1222' },
    dark: { primary: '#f08cbc', accent: '#e879f9', base: '#160711', fg: '#fdf1f8' },
  },
  'mono-editorial': {
    id: 'mono-editorial',
    name: 'Mono Editorial',
    description: 'Hitam-putih editorial yang fokus pada tipografi.',
    light: { primary: '#18181b', accent: '#52525b', base: '#f7f7f5', fg: '#111113' },
    dark: { primary: '#e4e4e7', accent: '#a1a1aa', base: '#0c0c0d', fg: '#f4f4f5' },
  },
};

export const STYLES = {
  'studio-rack': {
    id: 'studio-rack',
    name: 'Studio Rack',
    description: 'Panel rata bertepi tegas, tombol timbul, dan indikator menyala. Disarankan mode gelap.',
    preferredScheme: 'dark',
    mods: {
      radiusScale: 0.55,
      shadowIntensity: 0.8,
      surfaceOpacity: 1,
      blur: 0,
      borderWidth: 1,
      density: 1,
      motionScale: 0.9,
      background: 'plain',
    },
  },
  'soft-organic': {
    id: 'soft-organic',
    name: 'ERP Clear',
    description: 'Kontras tegas, batas rapi, dan permukaan ringkas untuk pekerjaan operasional.',
    mods: {
      radiusScale: 0.7,
      shadowIntensity: 0.4,
      surfaceOpacity: 1,
      blur: 0,
      borderWidth: 1,
      density: 1,
      motionScale: 1,
      background: 'soft',
    },
  },
  'liquid-glass': {
    id: 'liquid-glass',
    name: 'Liquid Glass',
    description: 'Permukaan kaca transparan dengan blur dan tepi cahaya.',
    mods: {
      radiusScale: 1.55,
      shadowIntensity: 0.55,
      surfaceOpacity: 0.68,
      blur: 18,
      borderWidth: 1,
      density: 0.95,
      motionScale: 1.05,
      background: 'mesh',
    },
  },
  'aurora-dark': {
    id: 'aurora-dark',
    name: 'Aurora Dark',
    description: 'Cahaya aurora di atas kanvas gelap. Disarankan mode gelap.',
    preferredScheme: 'dark',
    mods: {
      radiusScale: 1.15,
      shadowIntensity: 1.1,
      surfaceOpacity: 0.86,
      blur: 12,
      borderWidth: 1,
      density: 1,
      motionScale: 1.1,
      background: 'aurora',
    },
  },
  'bento-clean': {
    id: 'bento-clean',
    name: 'Bento Clean',
    description: 'Kartu rapi terstruktur dengan bayangan minimal.',
    mods: {
      radiusScale: 0.9,
      shadowIntensity: 0.25,
      surfaceOpacity: 1,
      blur: 0,
      borderWidth: 1,
      density: 0.92,
      motionScale: 0.9,
      background: 'plain',
    },
  },
  'neobrutalist-accent': {
    id: 'neobrutalist-accent',
    name: 'Neobrutalist Accent',
    description: 'Border tegas, sudut tajam, dan bayangan blok solid.',
    mods: {
      radiusScale: 0.25,
      shadowIntensity: 1.4,
      surfaceOpacity: 1,
      blur: 0,
      borderWidth: 2,
      density: 1.05,
      motionScale: 0.85,
      background: 'dots',
    },
  },
  'editorial-swiss': {
    id: 'editorial-swiss',
    name: 'Editorial Swiss',
    description: 'Grid bersih, tipografi serif, dan warna tenang.',
    mods: {
      radiusScale: 0.15,
      shadowIntensity: 0,
      surfaceOpacity: 1,
      blur: 0,
      borderWidth: 1,
      density: 1,
      motionScale: 0.8,
      background: 'grid',
      saturation: 0.85,
      contrast: 1.06,
    },
  },
  'dark-technical': {
    id: 'dark-technical',
    name: 'Dark Technical',
    description: 'Antarmuka teknis gelap dengan aksen presisi.',
    preferredScheme: 'dark',
    mods: {
      radiusScale: 0.45,
      shadowIntensity: 0.8,
      surfaceOpacity: 0.92,
      blur: 8,
      borderWidth: 1,
      density: 0.95,
      motionScale: 0.9,
      background: 'grid',
    },
  },
};

export const BACKGROUNDS = {
  soft: 'Radial lembut',
  mesh: 'Mesh gradien',
  aurora: 'Aurora',
  grid: 'Garis grid',
  dots: 'Titik halus',
  plain: 'Polos',
};

export const DEFAULT_MODIFIERS = {
  saturation: 1,
  contrast: 1,
  radiusScale: 1,
  shadowIntensity: 1,
  surfaceOpacity: 1,
  blur: 0,
  borderWidth: 1,
  density: 1,
  motionScale: 1,
  background: 'soft',
};

export const MODIFIER_RANGES = {
  saturation: { min: 0, max: 1.6, step: 0.05, label: 'Saturasi', hint: '0 = abu-abu, 1 = normal' },
  contrast: { min: 0.8, max: 1.3, step: 0.02, label: 'Kontras', hint: 'Memperkuat pemisahan terang-gelap' },
  radiusScale: { min: 0, max: 2, step: 0.05, label: 'Skala radius', hint: '0 = sudut tajam, 2 = sangat membulat' },
  shadowIntensity: { min: 0, max: 2, step: 0.05, label: 'Intensitas bayangan', hint: '0 = tanpa bayangan' },
  borderWidth: { min: 0, max: 3, step: 0.5, label: 'Lebar border', unit: 'px', hint: 'Ketebalan garis dan outline' },
  density: { min: 0.8, max: 1.25, step: 0.01, label: 'Kepadatan', hint: 'Ruang padding kontrol dan kartu' },
  surfaceOpacity: { min: 0.5, max: 1, step: 0.02, label: 'Opasitas permukaan', hint: 'Transparansi kartu dan panel' },
  blur: { min: 0, max: 28, step: 1, label: 'Blur kaca', unit: 'px', hint: 'Backdrop blur saat permukaan transparan' },
  motionScale: { min: 0, max: 1.5, step: 0.05, label: 'Skala gerak', hint: '0 = tanpa animasi' },
};

export const DEFAULT_STATE = {
  version: SCHEMA_VERSION,
  palette: 'studio-mobile',
  style: 'studio-rack',
  scheme: 'dark',
  modifiers: {},
};
