/* ===== Shell aplikasi Hifa: sidebar + integrasi theme engine ===== */
function appShell() {
  return {
    dark: document.documentElement.classList.contains('dark'),
    sidebarCollapsed: document.documentElement.classList.contains('sidebar-mini'),
    mobileNavOpen: false,
    init() {
      this.$watch('sidebarCollapsed', (value) => {
        document.documentElement.classList.toggle('sidebar-mini', value);
        localStorage.setItem('hifa-sidebar', value ? 'mini' : 'full');
      });
      window.matchMedia('(min-width: 1024px)').addEventListener('change', (event) => {
        if (event.matches) this.mobileNavOpen = false;
      });
      if (window.HifaTheme) {
        this.syncTheme(window.HifaTheme.getTheme());
        window.HifaTheme.subscribe(({ theme }) => this.syncTheme(theme));
      }
    },
    toggleNav() {
      if (window.matchMedia('(min-width: 1024px)').matches) {
        this.sidebarCollapsed = !this.sidebarCollapsed;
        return;
      }
      this.mobileNavOpen = !this.mobileNavOpen;
    },
    syncTheme(theme) {
      this.dark = theme.resolvedScheme === 'dark';
    },
    toggleDark() {
      const nextDark = !this.dark;
      if (window.HifaTheme) {
        window.HifaTheme.setScheme(nextDark ? 'dark' : 'light');
        return;
      }
      document.documentElement.classList.toggle('dark', nextDark);
      try {
        localStorage.setItem('hifa-theme', nextDark ? 'dark' : 'light');
      } catch (e) {}
      this.dark = nextDark;
    },
  };
}

/* ===== Toast runtime global (tanpa alert/confirm bawaan browser) =====
 * Warna, radius, border, bayangan, kepadatan, dan blur diatur lewat kelas
 * `.hifa-toast` berbasis token theme engine sehingga ikut berubah saat tema
 * diganti (termasuk saat toast sedang tampil). */
const TOAST_TONES = {
  success: { tone: 'success', icon: 'check' },
  error: { tone: 'danger', icon: 'alert' },
  danger: { tone: 'danger', icon: 'alert' },
  warning: { tone: 'warning', icon: 'alert' },
  info: { tone: 'info', icon: 'bell' },
};

function createToastIcon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'ui-icon');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.8');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#icon-${name}`);
  svg.append(use);
  return svg;
}

function ensureToastHost() {
  let host = document.getElementById('toast-host');
  if (!host) {
    host = document.createElement('div');
    host.id = 'toast-host';
    host.setAttribute('popover', 'manual');
    host.className = 'mp-toast-host';
    host.setAttribute('aria-live', 'polite');
    (document.querySelector('[data-authenticated-app]') || document.body).append(host);
  }
  return host;
}

function scheduleToastRemoval(toast) {
  window.setTimeout(() => {
    toast.classList.add('toast-leaving');
    window.setTimeout(() => toast.remove(), 350);
  }, 7000);
}

function updateToastHost() {
  const host = document.getElementById('toast-host');
  if (!host) return;
  if (host.hasAttribute('popover') && host.showPopover && !host.matches(':popover-open')) {
    try { host.showPopover(); } catch { /* browser lama */ }
  }
}

function initializeToasts(root = document) {
  root.querySelectorAll('#toast-host [role="status"], #toast-host [role="alert"]').forEach((toast) => {
    if (toast.dataset.toastBound === 'true') return;
    toast.dataset.toastBound = 'true';
    scheduleToastRemoval(toast);
    toast.querySelector('[data-toast-close]')?.addEventListener('click', () => toast.remove());
  });
}

window.HifaToast = {
  show({ type = 'success', message = '', duration = 7000 } = {}) {
    if (!message) return;
    const host = ensureToastHost();
    updateToastHost();
    const tone = TOAST_TONES[type] || TOAST_TONES.success;
    const toast = document.createElement('div');
    toast.className = 'hifa-toast';
    toast.dataset.toastTone = tone.tone;
    toast.setAttribute('role', type === 'error' || type === 'danger' ? 'alert' : 'status');
    const icon = document.createElement('span');
    icon.className = 'hifa-toast__icon';
    icon.setAttribute('aria-hidden', 'true');
    icon.append(createToastIcon(tone.icon));
    const text = document.createElement('span');
    text.className = 'hifa-toast__text';
    text.textContent = message;
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'hifa-toast__close';
    close.setAttribute('data-toast-close', '');
    close.setAttribute('aria-label', 'Tutup notifikasi');
    close.append(createToastIcon('close'));
    close.addEventListener('click', () => toast.remove());
    toast.append(icon, text, close);
    host.append(toast);
    window.setTimeout(() => {
      toast.classList.add('toast-leaving');
      window.setTimeout(() => toast.remove(), 350);
    }, duration);
  },
};

/* ===== Angka Indonesia =====
 * Input dengan atribut data-angka diformat memakai pemisah ribuan titik dan
 * desimal koma. Nilai dikirim apa adanya ke server lalu diparse ketat oleh
 * tenancy.form_fields.AngkaDecimalField / core.angka.parse_angka. */
window.Angka = {
  scales: { rupiah: 0, uang: 2, qty: 4, takaran: 6, tarif: 4, int: 0, selisih: 0 },
  // Saat pengguna mengetik, titik selalu pemisah ribuan yang disisipkan
  // formatter. Buang titik itu sebelum diformat ulang agar digit baru pada
  // grup terakhir tidak dibaca sebagai desimal lalu terpotong.
  sanitizeInput(value, preset = 'rupiah') {
    let text = String(value ?? '').replace(/[^0-9,.-]/g, '');
    const negative = preset === 'selisih' && text.startsWith('-');
    text = text.replace(/-/g, '');
    const comma = text.indexOf(',');
    const integer = (comma >= 0 ? text.slice(0, comma) : text).replace(/\./g, '').replace(/^0+(?=\d)/, '');
    const fraction = comma >= 0 ? text.slice(comma + 1).replace(/\./g, '') : '';
    const hasDecimal = preset !== 'int' && comma >= 0;
    if (!integer && !hasDecimal) return negative ? '-' : '';
    return `${negative ? '-' : ''}${integer || '0'}${hasDecimal ? ',' + fraction : ''}`;
  },
  parse(value) {
    const text = String(value ?? '').trim();
    if (!text) return null;
    if (!/^-?[0-9.,]+$/.test(text)) return null;
    let canonical = text;
    if (text.includes(',')) {
      if (!/^-?(?:(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)(?:,[0-9]+)?|,[0-9]+)$/.test(text)) return null;
      canonical = text.replace(/\./g, '').replace(',', '.');
    } else {
      const unsigned = text.replace(/^-/, '');
      const dotCount = (text.match(/\./g) || []).length;
      if (dotCount > 1) {
        if (!/^-?[0-9]{1,3}(?:\.[0-9]{3})+$/.test(text)) return null;
        const [integer, ...groups] = unsigned.split('.');
        const isThousands = integer !== '0' && groups.every((group) => group.length === 3);
        if (isThousands) canonical = text.replace(/\./g, '');
      } else if (dotCount === 1) {
        const [integer, fraction] = unsigned.split('.');
        const isThousands = integer !== '' && integer !== '0' && integer.length <= 3 && fraction.length === 3;
        if (isThousands) canonical = text.replace(/\./g, '');
      }
    }
    return /^-?(?:\d+(?:\.\d+)?|\.\d+)$/.test(canonical) ? canonical : null;
  },
  multiplyRounded(left, right) {
    const parseParts = (value) => {
      const canonical = this.parse(value);
      if (canonical === null) return null;
      const negative = canonical.startsWith('-');
      const unsigned = negative ? canonical.slice(1) : canonical;
      const [integer, fraction = ''] = unsigned.split('.');
      return { negative, coefficient: BigInt((integer || '0') + fraction), scale: fraction.length };
    };
    const a = parseParts(left);
    const b = parseParts(right);
    if (!a || !b) return 0n;
    const product = a.coefficient * b.coefficient;
    const denominator = 10n ** BigInt(a.scale + b.scale);
    const rounded = (product + denominator / 2n) / denominator;
    return a.negative !== b.negative ? -rounded : rounded;
  },
  sum(values) {
    return values.reduce((total, value) => total + BigInt(value || 0), 0n);
  },
  roundScaled(value, scale) {
    let amount = BigInt(value || 0);
    const precision = BigInt(scale);
    if (precision <= 0n) return amount;
    const negative = amount < 0n;
    if (negative) amount = -amount;
    const divisor = 10n ** precision;
    amount = (amount + divisor / 2n) / divisor;
    return negative ? -amount : amount;
  },
  format(value, maxDecimals = null) {
    let text = String(value ?? '').trim();
    if (!/^-?\d+(?:\.\d+)?$/.test(text)) return text;
    const negative = text.startsWith('-') && !/^-0(?:\.0*)?$/.test(text);
    if (text.startsWith('-')) text = text.slice(1);
    let [integer, fraction = ''] = text.split('.');
    if (maxDecimals !== null) {
      fraction = (fraction + '0'.repeat(maxDecimals + 1)).slice(0, maxDecimals + 1);
      const roundUp = fraction.charAt(maxDecimals) >= '5';
      fraction = fraction.slice(0, maxDecimals);
      if (roundUp) {
        const digits = (integer + fraction).split('');
        let index = digits.length - 1;
        while (index >= 0 && digits[index] === '9') { digits[index] = '0'; index--; }
        if (index >= 0) digits[index] = String(Number(digits[index]) + 1);
        else digits.unshift('1');
        const joined = digits.join('');
        const splitAt = joined.length - maxDecimals;
        integer = joined.slice(0, splitAt) || '0';
        fraction = maxDecimals > 0 ? joined.slice(splitAt) : '';
      }
    }
    fraction = fraction.replace(/0+$/, '');
    integer = integer.replace(/^0+(?=\d)/, '');
    integer = integer.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return `${negative ? '-' : ''}${integer}${fraction ? ',' + fraction : ''}`;
  },
  formatInteger(value) {
    return this.format(String(value ?? '').replace(/\.\d+$/, ''), 0);
  },
  formatRupiah(value) {
    return new Intl.NumberFormat('id-ID', {
      style: 'currency', currency: 'IDR', minimumFractionDigits: 0, maximumFractionDigits: 0,
    }).format(BigInt(value || 0));
  },
};

(() => {
  let formatNumeral = null;
  const scriptSrc = (document.currentScript || {}).src || '';
  const cleaveUrl = scriptSrc ? new URL('./vendor/cleave-zen-0.0.17.module.js', scriptSrc).href : '';
  (cleaveUrl ? import(cleaveUrl) : Promise.reject(new Error('vendor cleave-zen tidak ditemukan')))
    .then((module) => { formatNumeral = module.formatNumeral; })
    .catch((error) => console.warn('Cleave-Zen vendor tidak dapat dimuat; memakai formatter angka lokal.', error));
  const scales = window.Angka.scales;
  const fromCanonical = (value) => {
    const text = String(value ?? '').trim();
    const dots = (text.match(/\./g) || []).length;
    if (text.includes(',') || dots !== 1 || !/^-?\.?\d+\.\d+$/.test(text)) return text;
    const dot = text.lastIndexOf('.');
    const integer = text.slice(0, dot).replace(/^-/, '');
    const fraction = text.slice(dot + 1);
    const isThousands = integer !== '' && integer !== '0' && integer.length <= 3 && fraction.length === 3;
    return isThousands ? text : text.slice(0, dot) + ',' + fraction;
  };
  const formatLocal = (value, preset) => {
    let text = String(value ?? '').replace(/[^0-9,.-]/g, '');
    const negative = text.startsWith('-');
    text = text.replace(/-/g, '');
    const comma = text.indexOf(',');
    const hasDecimal = preset !== 'int' && comma >= 0;
    let integer = (hasDecimal ? text.slice(0, comma) : text).replace(/[.,]/g, '');
    const fraction = hasDecimal ? text.slice(comma + 1).replace(/[.,]/g, '').slice(0, scales[preset] ?? 4) : '';
    integer = integer.replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return `${negative ? '-' : ''}${integer}${hasDecimal ? ',' + fraction : ''}`;
  };
  const formatValue = (value, preset, options) => (formatNumeral ? formatNumeral(value, options) : formatLocal(value, preset));
  const trimDecimalZeros = (value) => {
    const text = String(value ?? '');
    const comma = text.indexOf(',');
    if (comma < 0) return text;
    const fraction = text.slice(comma + 1).replace(/0+$/, '');
    return fraction ? `${text.slice(0, comma)},${fraction}` : text.slice(0, comma);
  };
  const caretFromEnd = (text, digits) => {
    let index = text.length;
    while (digits > 0 && index > 0) {
      index--;
      if (/[0-9]/.test(text[index])) digits--;
    }
    return index;
  };
  const initialize = (input) => {
    if (input.dataset.angkaReady === 'true') return;
    input.dataset.angkaReady = 'true';
    const preset = input.dataset.angka || 'rupiah';
    const options = {
      numeral: true,
      numeralThousandsGroupStyle: 'thousand',
      numeralDecimalMark: ',',
      delimiter: '.',
      numeralDecimalScale: scales[preset] ?? 4,
      numeralPositiveOnly: !['selisih'].includes(preset),
    };
    input.addEventListener('input', () => {
      const raw = input.value;
      const tail = Math.max(0, raw.length - (input.selectionEnd ?? raw.length));
      const endsWithDecimal = preset !== 'int' && /[.,]$/.test(raw);
      let formatted = formatValue(window.Angka.sanitizeInput(raw, preset), preset, options);
      if (endsWithDecimal && !/[,.]$/.test(formatted)) formatted += ',';
      input.value = formatted;
      if (document.activeElement === input) {
        const position = tail > 0 ? caretFromEnd(formatted, tail) : formatted.length;
        input.setSelectionRange(position, position);
      }
      input.dispatchEvent(new CustomEvent('angka:input', { bubbles: true }));
    });
    input.addEventListener('blur', () => { input.value = trimDecimalZeros(input.value); });
    if (input.value) {
      input.value = trimDecimalZeros(
        formatValue(window.Angka.sanitizeInput(fromCanonical(input.value), preset), preset, options),
      );
    }
  };
  const scan = (root) => {
    if (root.matches?.('[data-angka]')) initialize(root);
    root.querySelectorAll?.('[data-angka]').forEach(initialize);
  };
  scan(document);
  new MutationObserver((records) => records.forEach((record) => record.addedNodes.forEach((node) => {
    if (node.nodeType === 1) scan(node);
  }))).observe(document.documentElement, { childList: true, subtree: true });
})();

/* ===== Repeater baris formulir (mis. baris pembelian) ===== */
function initializeRepeaters(root) {
  (root || document).querySelectorAll('[data-line-repeater]').forEach((repeater) => {
    if (repeater.dataset.repeaterReady === 'true') return;
    const template = repeater.querySelector('template[data-line-template]');
    const list = repeater.querySelector('[data-repeater-rows]');
    const addButton = repeater.querySelector('[data-add-line]');
    if (!template || !list || !addButton) return;
    repeater.dataset.repeaterReady = 'true';
    const maxLines = Number(repeater.dataset.maxLines || 20);
    let nextIndex = Number(repeater.dataset.nextIndex || list.querySelectorAll('[data-repeater-row]').length);
    const updateControls = () => {
      const rows = list.querySelectorAll('[data-repeater-row]');
      rows.forEach((row) => {
        const remove = row.querySelector('[data-remove-line]');
        if (remove) {
          remove.disabled = rows.length <= 1;
          remove.classList.toggle('opacity-50', remove.disabled);
        }
      });
      addButton.disabled = rows.length >= maxLines;
      addButton.classList.toggle('opacity-50', addButton.disabled);
    };
    addButton.addEventListener('click', () => {
      if (list.querySelectorAll('[data-repeater-row]').length >= maxLines) return;
      const html = template.innerHTML.replaceAll('__prefix__', String(nextIndex++));
      const holder = document.createElement('div');
      holder.innerHTML = html.trim();
      const row = holder.firstElementChild;
      if (row) list.append(row);
      updateControls();
    });
    list.addEventListener('click', (event) => {
      const button = event.target.closest('[data-remove-line]');
      if (!button || list.querySelectorAll('[data-repeater-row]').length <= 1) return;
      button.closest('[data-repeater-row]')?.remove();
      updateControls();
    });
    updateControls();
  });
}

/* ===== Filter baris pratinjau impor ===== */
function initializePreviewFilters(root = document) {
  (root || document).querySelectorAll('[data-preview-toggle-errors]').forEach((toggle) => {
    if (toggle.dataset.previewToggleReady === 'true') return;
    toggle.dataset.previewToggleReady = 'true';
    const table = document.getElementById(toggle.dataset.previewTable || 'import-preview-table');
    if (!table) return;
    const apply = () => {
      table.querySelectorAll('tr[data-preview-row]').forEach((row) => {
        row.hidden = toggle.checked && row.dataset.previewValid === 'true';
      });
    };
    toggle.addEventListener('change', apply);
    apply();
  });
}

/* ===== Modal otomatis =====
   Form POST di area aplikasi yang belum dibungkus <dialog> akan dibungkus
   modal seragam; form dengan data-no-modal atau aksi logout/tenant select
   dikecualikan. Form yang gagal validasi otomatis terbuka kembali. */
const EXEMPT_ACTION = /logout|tenant\/select|resend-verification/;

function prepareModalLayout(dialog, form) {
  if (!dialog || !form || dialog.dataset.modalLayoutPrepared === 'true') return;
  dialog.dataset.modalLayoutPrepared = 'true';
  dialog.classList.add('mp-form-dialog');
  form.classList.add('mp-form-dialog__form');
  const children = [...form.children];
  const header = children.find((el) => el.matches('[data-modal-header]'));
  const submit = form.querySelector('button[type="submit"], button:not([type]), input[type="submit"]');
  let footer = children.find((el) => el.matches('[data-modal-footer]'));
  if (header) header.classList.add('mp-form-dialog__header');
  if (footer && footer !== header) footer.classList.add('mp-form-dialog__footer');
  let scrollBody = children.find((el) => el.matches('.mp-form-dialog__scroll-body'));
  if (!scrollBody) {
    scrollBody = document.createElement('div');
    scrollBody.className = 'mp-form-dialog__scroll-body';
    for (const child of [...form.children]) {
      if (child !== header && child !== footer) scrollBody.append(child);
    }
    form.insertBefore(scrollBody, footer || null);
  }
}

function initializeModals(root) {
  if (!root) root = document;
  const app = root.querySelector('[data-authenticated-app]');
  if (!app) return;
  app.querySelectorAll('form[method="post"]').forEach((form, index) => {
    const action = form.getAttribute('action') || location.pathname;
    if (form.matches('[data-no-modal]') || EXEMPT_ACTION.test(action)) return;
    let dialog = form.closest('dialog');
    const hasFormFields = Boolean(form.querySelector('input:not([type=hidden]), select, textarea'));
    if (!dialog && !hasFormFields) return;
    const shouldWrap = !dialog;
    const submit = form.querySelector('button[type="submit"], button:not([type]), input[type="submit"]');
    const errors = [...form.querySelectorAll('.field-error-tooltip[role="alert"], .errorlist')]
      .filter((error) => !error.closest('template') && !error.hidden && error.textContent.trim());
    errors.forEach((error, errorIndex) => {
      const container = error.parentElement;
      const fields = container ? [...container.querySelectorAll('input:not([type=hidden]), select, textarea')] : [];
      const field = fields.length === 1 ? fields[0] : null;
      if (!field) return;
      error.classList.add('field-error-tooltip');
      error.setAttribute('role', 'alert');
      const fieldId = field.id || `hifa-field-${index}-${errorIndex}`;
      field.id = fieldId;
      error.id = error.id || `${fieldId}-error`;
      field.setAttribute('aria-invalid', 'true');
      const describedBy = new Set((field.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean));
      describedBy.add(error.id);
      field.setAttribute('aria-describedby', [...describedBy].join(' '));
      field.classList.add('field-invalid');
    });
    if (shouldWrap) {
      dialog = document.createElement('dialog');
      dialog.className = 'mp-form-dialog';
      dialog.setAttribute('aria-modal', 'true');
      form.classList.add('mp-form-dialog__body');
      const close = document.createElement('button');
      close.type = 'button';
      close.className = 'mp-form-dialog__close';
      close.setAttribute('aria-label', 'Tutup formulir');
      close.textContent = '×';
      close.addEventListener('click', () => dialog.close());
      const heading = document.createElement('h2');
      heading.className = 'mp-form-dialog__title';
      const container = form.closest('section, article');
      heading.textContent =
        form.getAttribute('aria-label') ||
        form.querySelector('h1, h2, h3')?.textContent.trim() ||
        container?.querySelector('h2, h3')?.textContent.trim() ||
        submit?.textContent.trim() ||
        submit?.value ||
        'Formulir';
      heading.id = `hifa-form-title-${index}`;
      dialog.setAttribute('aria-labelledby', heading.id);
      const header = document.createElement('div');
      header.className = 'mp-form-dialog__header';
      header.append(heading, close);
      form.prepend(header);
      const trigger = document.createElement('button');
      trigger.type = 'button';
      trigger.className = 'btn-secondary mp-form-trigger';
      trigger.textContent = `Buka: ${heading.textContent}`;
      trigger.addEventListener('click', () => {
        dialog.showModal();
        updateToastHost();
      });
      const parent = form.parentNode;
      parent.insertBefore(trigger, form);
      parent.insertBefore(dialog, form);
      dialog.append(form);
    }
    if (hasFormFields) prepareModalLayout(dialog, form);
    if (errors.length > 0) {
      if (!dialog.open) dialog.showModal();
      const trigger = dialog.previousElementSibling;
      if (trigger?.matches('.mp-form-trigger')) trigger.hidden = true;
      window.HifaToast.show({
        type: 'error',
        message: 'Formulir belum tersimpan. Periksa tooltip validasi pada field yang ditandai.',
      });
    }
    if (shouldWrap) {
      dialog.addEventListener('close', () => {
        const trigger = dialog.previousElementSibling;
        if (trigger?.matches('.mp-form-trigger')) trigger.hidden = false;
      });
    }
    form.addEventListener('submit', () => {
      if (submit) submit.disabled = true;
    });
  });
}

document.addEventListener('DOMContentLoaded', () => {
  initializeModals(document);
  initializeToasts(document);
  initializeRepeaters(document);
  initializePreviewFilters(document);
  updateToastHost();
  document.querySelectorAll('dialog.mp-form-dialog[data-open-on-load="true"]').forEach((dialog) => {
    if (!dialog.open) dialog.showModal();
  });
  document.querySelectorAll('dialog[open]').forEach((dialog) => {
    const firstInvalid = dialog.querySelector('[aria-invalid="true"]');
    const firstControl = dialog.querySelector('input:not([type=hidden]), select, textarea, button');
    (firstInvalid || firstControl)?.focus();
  });
});

document.addEventListener('htmx:afterSwap', (event) => {
  initializeModals(event.detail.target);
  initializeToasts(event.detail.target);
  initializeRepeaters(event.detail.target);
  initializePreviewFilters(event.detail.target);
});

document.addEventListener('click', (event) => {
  const payButton = event.target.closest('[data-pay-purchase]');
  const applyPaySelection = () => {
    if (!payButton) return;
    const modal = document.getElementById(payButton.dataset.payModal || 'payment-modal');
    const select = modal?.querySelector('select[name="purchase"]');
    if (!select) return;
    select.value = payButton.dataset.payPurchase || '';
    select.dispatchEvent(new Event('change', { bubbles: true }));
  };
  const closeButton = event.target.closest('[data-modal-close]');
  if (closeButton) {
    closeButton.closest('dialog')?.close();
    return;
  }
  const openButton = event.target.closest('[data-modal-open]');
  if (openButton) {
    document.getElementById(openButton.dataset.modalOpen)?.showModal();
    updateToastHost();
    applyPaySelection();
    return;
  }
  applyPaySelection();
});

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') {
    document.querySelectorAll('dialog.mp-form-dialog[open]').forEach((dialog) => dialog.close());
  }
});
