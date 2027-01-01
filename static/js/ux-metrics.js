/* ===== Metrik UX ringan (latensi submit/dialog) =====
 * Disimpan lokal di browser, tanpa mengirim data ke server. Target ada di
 * docs/UX-METRIK.md. Diuji lewat `npm run test:js` (ux-metrics.test.mjs).
 * Dimuat sebelum app.js di templates/base.html. */
const HIFA_UX_METRICS_KEY = 'hifa:ux-metrics';
const HIFA_UX_METRICS_LIMIT = 100;

function _medianMs(values) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  if (sorted.length % 2 === 1) return sorted[mid];
  return Math.round((sorted[mid - 1] + sorted[mid]) / 2);
}

function _p90Ms(values) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const rank = Math.max(1, Math.ceil(0.9 * sorted.length));
  return sorted[rank - 1];
}

function _durationMs(value) {
  return Math.max(0, Math.round(Number(value) || 0));
}

window.HifaUxMetrics = {
  record(name, durationMs, meta = {}) {
    try {
      const entries = JSON.parse(window.localStorage.getItem(HIFA_UX_METRICS_KEY) || '[]');
      entries.push({
        name,
        duration_ms: _durationMs(durationMs),
        at: new Date().toISOString(),
        ...meta,
      });
      window.localStorage.setItem(
        HIFA_UX_METRICS_KEY,
        JSON.stringify(entries.slice(-HIFA_UX_METRICS_LIMIT)),
      );
    } catch { /* penyimpanan lokal tidak tersedia */ }
  },
  snapshot() {
    try { return JSON.parse(window.localStorage.getItem(HIFA_UX_METRICS_KEY) || '[]'); }
    catch { return []; }
  },
  clear() {
    try { window.localStorage.removeItem(HIFA_UX_METRICS_KEY); } catch { /* noop */ }
  },
  summary() {
    const groups = {};
    for (const entry of this.snapshot()) {
      const key = entry && entry.name ? String(entry.name) : '';
      if (!key) continue;
      (groups[key] || (groups[key] = [])).push(_durationMs(entry.duration_ms));
    }
    const out = {};
    for (const [key, values] of Object.entries(groups)) {
      out[key] = {
        count: values.length,
        median_ms: _medianMs(values),
        p90_ms: _p90Ms(values),
        max_ms: Math.max(...values),
      };
    }
    return out;
  },
};