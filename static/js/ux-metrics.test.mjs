import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const code = readFileSync(new URL('./ux-metrics.js', import.meta.url), 'utf8');

function makeStorage({ throwing = false } = {}) {
  const store = new Map();
  return {
    getItem(key) {
      if (throwing) throw new Error('penyimpanan lokal diblokir');
      return store.has(key) ? store.get(key) : null;
    },
    setItem(key, value) {
      if (throwing) throw new Error('penyimpanan lokal diblokir');
      store.set(key, String(value));
    },
    removeItem(key) {
      if (throwing) throw new Error('penyimpanan lokal diblokir');
      store.delete(key);
    },
  };
}

function loadMetrics(storage) {
  const window = { localStorage: storage };
  new Function('window', code)(window);
  assert.ok(window.HifaUxMetrics, 'HifaUxMetrics harus terdefinisi');
  return window.HifaUxMetrics;
}

test('summary kosong mengembalikan objek kosong', () => {
  const metrics = loadMetrics(makeStorage());
  assert.deepEqual(metrics.summary(), {});
});

test('record satu entri: count, median, p90, dan max sama dengan nilainya', () => {
  const metrics = loadMetrics(makeStorage());
  metrics.record('form_submit', 850);
  assert.deepEqual(metrics.summary(), {
    form_submit: { count: 1, median_ms: 850, p90_ms: 850, max_ms: 850 },
  });
});

test('summary menghitung median dan p90 nearest-rank dengan benar', () => {
  const metrics = loadMetrics(makeStorage());
  for (const duration of [100, 400, 200, 300]) {
    metrics.record('dialog_open', duration);
  }
  assert.deepEqual(metrics.summary(), {
    dialog_open: { count: 4, median_ms: 250, p90_ms: 400, max_ms: 400 },
  });
});

test('summary memisahkan nama metrik berbeda', () => {
  const metrics = loadMetrics(makeStorage());
  metrics.record('form_submit', 100);
  metrics.record('dialog_open', 200);
  const summary = metrics.summary();
  assert.deepEqual(Object.keys(summary).sort(), ['dialog_open', 'form_submit']);
  assert.equal(summary.form_submit.median_ms, 100);
  assert.equal(summary.dialog_open.median_ms, 200);
});

test('record menormalkan durasi negatif/non-angka dan menggabungkan meta', () => {
  const metrics = loadMetrics(makeStorage());
  metrics.record('form_submit', -5);
  metrics.record('form_submit', 'bukan-angka');
  metrics.record('form_submit', 12.6, { page: '/produksi/bibit/' });
  const entries = metrics.snapshot();
  assert.equal(entries.length, 3);
  assert.equal(entries[0].duration_ms, 0);
  assert.equal(entries[1].duration_ms, 0);
  assert.equal(entries[2].duration_ms, 13);
  assert.equal(entries[2].page, '/produksi/bibit/');
});

test('snapshot menyimpan maksimal 100 entri terakhir', () => {
  const metrics = loadMetrics(makeStorage());
  for (let i = 0; i < 105; i += 1) {
    metrics.record('form_submit', i);
  }
  const entries = metrics.snapshot();
  assert.equal(entries.length, 100);
  assert.equal(entries[0].duration_ms, 5);
  assert.equal(entries[99].duration_ms, 104);
});

test('clear menghapus seluruh data', () => {
  const metrics = loadMetrics(makeStorage());
  metrics.record('form_submit', 10);
  metrics.clear();
  assert.deepEqual(metrics.snapshot(), []);
  assert.deepEqual(metrics.summary(), {});
});

test('penyimpanan lokal yang melempar tidak membuat API melempar', () => {
  const metrics = loadMetrics(makeStorage({ throwing: true }));
  assert.doesNotThrow(() => metrics.record('form_submit', 10));
  assert.deepEqual(metrics.snapshot(), []);
  assert.doesNotThrow(() => metrics.clear());
  assert.deepEqual(metrics.summary(), {});
});