/* ===== Opsi unik pada repeater =====
 * Select dengan atribut data-unique-select di dalam [data-line-repeater]
 * tidak menampilkan opsi yang sudah dipilih pada baris lain. Daftar opsi asli
 * selalu diambil dari <template data-line-template>, sehingga opsi kembali
 * tersedia saat baris dihapus atau pilihannya diubah. */
(function (global) {
  'use strict';

  function allowedValues(allValues, selectedValues, rowIndex) {
    const current = String(selectedValues[rowIndex] ?? '');
    const taken = new Set();
    selectedValues.forEach((value, index) => {
      const normalized = String(value ?? '');
      if (index !== rowIndex && normalized) taken.add(normalized);
    });
    return allValues.filter((value) => {
      const normalized = String(value ?? '');
      return normalized === '' || normalized === current || !taken.has(normalized);
    });
  }

  function syncRepeater(repeater) {
    if (!repeater) return;
    const list = repeater.querySelector('[data-repeater-rows]');
    const template = repeater.querySelector('template[data-line-template]');
    const templateRoot = template?.content || template;
    if (!list || !templateRoot) return;

    const templateSelects = [...templateRoot.querySelectorAll('select[data-unique-select]')];
    if (!templateSelects.length) return;
    const rows = [...list.querySelectorAll('[data-repeater-row]')];
    const rowSelects = rows.map((row) => [
      ...row.querySelectorAll('select[data-unique-select]'),
    ]);

    templateSelects.forEach((templateSelect, groupIndex) => {
      const allOptions = [...templateSelect.options];
      if (!allOptions.length) return;
      const allValues = allOptions.map((option) => option.value);
      const selects = rowSelects
        .map((selectsInRow) => selectsInRow[groupIndex])
        .filter(Boolean);
      const selectedValues = selects.map((select) => select.value);

      selects.forEach((select, rowIndex) => {
        const currentValue = select.value;
        const allowed = new Set(
          allowedValues(allValues, selectedValues, rowIndex),
        );
        const nodes = allOptions
          .filter((option) => allowed.has(option.value))
          .map((option) => option.cloneNode(true));
        select.replaceChildren(...nodes);
        select.value = currentValue;
      });
    });
  }

  global.HifaRepeaterOptions = { allowedValues, syncRepeater };
})(typeof window !== 'undefined' ? window : globalThis);
