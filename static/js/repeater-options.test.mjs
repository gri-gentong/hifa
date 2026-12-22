import assert from 'node:assert/strict';
import test from 'node:test';

import './repeater-options.js';

const { allowedValues, syncRepeater } = globalThis.HifaRepeaterOptions;

class FakeOption {
  constructor(value, text = '') {
    this.value = value;
    this.textContent = text;
    this.hidden = false;
    this.disabled = false;
  }

  cloneNode() {
    return new FakeOption(this.value, this.textContent);
  }
}

class FakeSelect {
  constructor(values, value = '') {
    this.options = values.map((item) => new FakeOption(item));
    this.value = value;
  }

  replaceChildren(...nodes) {
    this.options = nodes;
    if (!nodes.some((option) => option.value === this.value)) {
      this.value = nodes[0]?.value ?? '';
    }
  }
}

function makeRepeater(values, selectedValues) {
  const templateSelect = new FakeSelect(values);
  const selects = selectedValues.map((value) => new FakeSelect(values, value));
  const rows = selects.map((select) => ({
    querySelectorAll: (selector) =>
      selector === 'select[data-unique-select]' ? [select] : [],
  }));
  const list = {
    querySelectorAll: (selector) => (selector === '[data-repeater-row]' ? rows : []),
  };
  const templateRoot = {
    querySelectorAll: (selector) =>
      selector === 'select[data-unique-select]' ? [templateSelect] : [],
  };
  const template = { content: templateRoot };
  const repeater = {
    querySelector(selector) {
      if (selector === '[data-repeater-rows]') return list;
      if (selector === 'template[data-line-template]') return template;
      return null;
    },
  };
  return { repeater, templateSelect, selects };
}

test('allowedValues menyembunyikan opsi yang dipilih baris lain', () => {
  const values = ['', '1', '2', '3'];
  assert.deepEqual(allowedValues(values, ['1', '', ''], 1), ['', '2', '3']);
  assert.deepEqual(allowedValues(values, ['1', '', ''], 0), ['', '1', '2', '3']);
  assert.deepEqual(allowedValues(values, ['1', '2', '3'], 0), ['', '1']);
  assert.deepEqual(allowedValues(values, ['1', '1', ''], 1), ['', '1', '2', '3']);
  assert.deepEqual(allowedValues(values, ['', '', ''], 0), values);
});

test('syncRepeater memperbarui opsi saat pilihan dan baris berubah', () => {
  const values = ['', '1', '2', '3'];
  const { repeater, templateSelect, selects } = makeRepeater(values, ['1', '', '3']);

  syncRepeater(repeater);

  assert.deepEqual(
    selects.map((select) => select.options.map((option) => option.value)),
    [
      ['', '1', '2'],
      ['', '2'],
      ['', '2', '3'],
    ],
  );
  assert.deepEqual(selects.map((select) => select.value), ['1', '', '3']);
  assert.deepEqual(templateSelect.options.map((option) => option.value), values);

  selects[0].value = '2';
  syncRepeater(repeater);
  assert.deepEqual(
    selects.map((select) => select.options.map((option) => option.value)),
    [
      ['', '1', '2'],
      ['', '1'],
      ['', '1', '3'],
    ],
  );
  assert.deepEqual(selects.map((select) => select.value), ['2', '', '3']);

  selects[2].value = '';
  syncRepeater(repeater);
  assert.deepEqual(
    selects.map((select) => select.options.map((option) => option.value)),
    [
      ['', '1', '2', '3'],
      ['', '1', '3'],
      ['', '1', '3'],
    ],
  );
});
