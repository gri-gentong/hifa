/* ===== Shell aplikasi Hifa: sidebar + integrasi theme engine ===== */
function appShell() {
  return {
    dark: document.documentElement.classList.contains('dark'),
    sidebarCollapsed: document.documentElement.classList.contains('sidebar-mini'),
    mobileNavOpen: false,
    commandOpen: false,
    commandQuery: '',
    commandResults: [],
    commandActions: [],
    commandLoading: false,
    commandError: '',
    commandIndex: 0,
    commandReturnFocus: null,
    commandAbort: null,
    init() {
      this.setupNavAccordions();
      window.addEventListener('keydown', (event) => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
          event.preventDefault();
          if (this.commandOpen) {
            this.closeCommand();
          } else {
            this.openCommand();
          }
        }
      });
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
    openCommand() {
      this.commandReturnFocus = document.activeElement;
      this.commandOpen = true;
      this.commandError = '';
      this.commandIndex = 0;
      this.$nextTick(() => {
        this.$refs.commandInput?.focus();
        this.$refs.commandInput?.select();
      });
      this.searchCommand();
    },
    closeCommand() {
      if (!this.commandOpen) return;
      this.commandOpen = false;
      const previous = this.commandReturnFocus;
      this.commandReturnFocus = null;
      if (previous && typeof previous.focus === 'function') {
        this.$nextTick(() => previous.focus());
      }
    },
    async searchCommand() {
      const palette = document.querySelector('[data-command-palette]');
      const endpoint = palette?.dataset.commandSearchUrl;
      if (!endpoint) {
        this.commandError = 'Pencarian global belum tersedia.';
        return;
      }
      if (this.commandAbort) this.commandAbort.abort();
      const controller = new AbortController();
      this.commandAbort = controller;
      this.commandLoading = true;
      this.commandError = '';
      try {
        const response = await fetch(`${endpoint}?q=${encodeURIComponent(this.commandQuery.trim())}`, {
          headers: { Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
          credentials: 'same-origin',
          signal: controller.signal,
        });
        if (!response.ok) throw new Error('request-failed');
        const data = await response.json();
        if (controller.signal.aborted) return;
        this.commandResults = Array.isArray(data.results) ? data.results : [];
        this.commandActions = Array.isArray(data.actions) ? data.actions : [];
        this.commandIndex = 0;
      } catch (error) {
        if (error?.name === 'AbortError') return;
        this.commandResults = [];
        this.commandActions = [];
        this.commandError = 'Pencarian gagal dimuat. Periksa koneksi lalu coba lagi.';
      } finally {
        if (this.commandAbort === controller) {
          this.commandAbort = null;
          this.commandLoading = false;
        }
      }
    },
    commandTotal() {
      return this.commandResults.length + this.commandActions.length;
    },
    commandActiveDescendant() {
      if (this.commandTotal() === 0) return '';
      return `command-option-${this.commandIndex}`;
    },
    moveCommand(delta) {
      const total = this.commandTotal();
      if (total === 0) return;
      this.commandIndex = (this.commandIndex + delta + total) % total;
    },
    runCommandSelection() {
      const total = this.commandTotal();
      if (total === 0) return;
      const index = Math.min(Math.max(this.commandIndex, 0), total - 1);
      if (index < this.commandResults.length) {
        this.runCommand(this.commandResults[index].url);
      } else {
        this.runCommand(this.commandActions[index - this.commandResults.length].href);
      }
    },
    runCommand(url) {
      if (!url) return;
      window.location.href = url;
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
    setupNavAccordions() {
      const STORAGE_KEY = 'hifa-nav-accordion:v1';
      let saved = null;
      try {
        saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
      } catch {
        saved = null;
      }

      const groups = [...document.querySelectorAll('details.nav-workflow-group[data-nav-group]')];
      if (saved && typeof saved === 'object') {
        groups.forEach((group) => {
          const key = group.dataset.navGroup;
          if (Object.prototype.hasOwnProperty.call(saved, key)) {
            group.open = saved[key] === true;
          }
        });
      }

      const persist = () => {
        const state = Object.fromEntries(
          groups.map((group) => [group.dataset.navGroup, group.open]),
        );
        try {
          localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
        } catch {
          // State accordion tetap berfungsi tanpa persistence.
        }
      };

      groups.forEach((group) => group.addEventListener('toggle', persist));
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

function updateToastHost() {
  const host = document.getElementById('toast-host');
  if (!host) return;
  if (host.hasAttribute('popover') && host.showPopover && !host.matches(':popover-open')) {
    try { host.showPopover(); } catch { /* browser lama */ }
  }
}

function dismissToast(toast) {
  if (!toast || toast.dataset.toastDismissed === 'true') return;
  toast.dataset.toastDismissed = 'true';
  toast.classList.add('toast-leaving');
  window.setTimeout(() => toast.remove(), 350);
}

function bindToastBehavior(toast, duration = 7000) {
  if (toast.dataset.toastBound === 'true') return;
  toast.dataset.toastBound = 'true';
  toast.querySelector('[data-toast-close]')?.addEventListener('click', () => dismissToast(toast));
  // Error/danger toast tidak hilang otomatis: pengguna harus membaca dan
  // menutupnya sendiri. Toast lain dapat di-pause saat hover/fokus.
  const persistent = toast.dataset.toastTone === 'danger' || toast.getAttribute('role') === 'alert';
  toast.dataset.toastPersistent = persistent ? 'true' : 'false';
  if (persistent) return;

  let remaining = Math.max(1000, Number(duration) || 7000);
  let startedAt = Date.now();
  let timer = null;
  const clear = () => {
    if (timer === null) return;
    window.clearTimeout(timer);
    timer = null;
    remaining -= Date.now() - startedAt;
  };
  const arm = () => {
    if (remaining <= 0) {
      dismissToast(toast);
      return;
    }
    startedAt = Date.now();
    timer = window.setTimeout(() => dismissToast(toast), remaining);
  };
  toast.addEventListener('mouseenter', clear);
  toast.addEventListener('mouseleave', () => {
    if (!toast.matches(':focus-within')) arm();
  });
  toast.addEventListener('focusin', clear);
  toast.addEventListener('focusout', () => {
    if (!toast.matches(':hover')) arm();
  });
  arm();
}

function initializeToasts(root = document) {
  root.querySelectorAll('#toast-host [role="status"], #toast-host [role="alert"]').forEach((toast) => {
    bindToastBehavior(toast, 7000);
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
    toast.append(icon, text, close);
    host.append(toast);
    bindToastBehavior(toast, duration);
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
    const syncUniqueOptions = () => {
      window.HifaRepeaterOptions?.syncRepeater?.(repeater);
    };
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
      syncUniqueOptions();
    };
    const buildRow = (values = {}) => {
      const html = template.innerHTML.replaceAll('__prefix__', String(nextIndex++));
      const holder = document.createElement('div');
      holder.innerHTML = html.trim();
      const row = holder.firstElementChild;
      if (!row) return null;
      if (values.materialId !== undefined) {
        const select = row.querySelector('select');
        if (select) select.value = String(values.materialId ?? '');
      }
      if (values.quantity !== undefined) {
        const input = row.querySelector('input');
        if (input) {
          const raw = String(values.quantity ?? '');
          const canonical = window.Angka ? window.Angka.parse(raw) : null;
          input.value = canonical !== null && window.Angka ? window.Angka.format(canonical, 4) : raw;
        }
      }
      return row;
    };
    const appendRow = (values = {}) => {
      if (list.querySelectorAll('[data-repeater-row]').length >= maxLines) return null;
      const row = buildRow(values);
      if (row) list.append(row);
      updateControls();
      return row;
    };
    const replaceRows = (rows = []) => {
      list.replaceChildren();
      nextIndex = 0;
      const source = rows.length ? rows : [{}];
      source.slice(0, maxLines).forEach((values) => {
        const row = buildRow(values);
        if (row) list.append(row);
      });
      updateControls();
    };
    repeater.hifaRepeater = { appendRow, replaceRows, updateControls, list, template };
    addButton.addEventListener('click', () => {
      appendRow();
    });
    list.addEventListener('click', (event) => {
      const button = event.target.closest('[data-remove-line]');
      if (!button || list.querySelectorAll('[data-repeater-row]').length <= 1) return;
      button.closest('[data-repeater-row]')?.remove();
      updateControls();
    });
    list.addEventListener('change', (event) => {
      if (event.target.matches?.('select[data-unique-select]')) syncUniqueOptions();
    });
    updateControls();
  });
}

/* ===== Resep Mixing: pilih resep mengisi baris bahan dan estimasi baglog ===== */
function initializeMixingRecipePickers(root = document) {
  (root || document).querySelectorAll('form[data-mixing-recipe-form]').forEach((form) => {
    if (form.dataset.mixingRecipeReady === 'true') return;
    const select = form.querySelector('[data-mixing-recipe-select]');
    const repeater = form.querySelector('[data-line-repeater]');
    const controller = repeater?.hifaRepeater;
    if (!select || !controller) return;
    form.dataset.mixingRecipeReady = 'true';
    const dataSource = document.getElementById(form.dataset.recipeDataId || 'mixing-recipe-data');
    let recipes = [];
    try {
      recipes = JSON.parse(dataSource?.textContent || '[]');
    } catch {
      recipes = [];
    }
    const recipesById = new Map(recipes.map((recipe) => [String(recipe.id), recipe]));
    const estimateWrap = form.querySelector('[data-recipe-estimate-wrap]');
    const estimateOutput = form.querySelector('[data-recipe-estimate]');
    const manualWrap = form.querySelector('[data-manual-estimate]');
    let activeRecipe = null;
    let baseLines = new Map();

    const toScaled = (value, scale = 4) => {
      const canonical = window.Angka ? window.Angka.parse(value) : null;
      if (canonical === null) return 0n;
      const negative = canonical.startsWith('-');
      const unsigned = negative ? canonical.slice(1) : canonical;
      const [integer, fraction = ''] = unsigned.split('.');
      const scaled = BigInt((integer || '0') + (fraction + '0'.repeat(scale)).slice(0, scale));
      return negative ? -scaled : scaled;
    };
    const scaledToDisplay = (scaled, scale = 4) => {
      if (scaled <= 0n) return '';
      const factor = 10n ** BigInt(scale);
      const whole = scaled / factor;
      const fraction = (scaled % factor).toString().padStart(scale, '0').replace(/0+$/, '');
      const canonical = fraction ? `${whole}.${fraction}` : whole.toString();
      return window.Angka ? window.Angka.format(canonical, scale) : canonical;
    };
    const rowControls = () => [...controller.list.querySelectorAll('[data-repeater-row]')].map((row) => ({
      select: row.querySelector('select'),
      quantity: row.querySelector('input'),
      remove: row.querySelector('[data-remove-line]'),
    }));
    const updateEstimate = () => {
      if (!activeRecipe) return;
      const referenceId = String(activeRecipe.reference_material_id);
      const baseQuantity = toScaled(baseLines.get(referenceId) || '0', 4);
      const referenceRow = rowControls().find((row) => String(row.select?.value) === referenceId);
      const quantity = referenceRow ? toScaled(referenceRow.quantity.value, 4) : 0n;
      let estimate = 0n;
      if (baseQuantity > 0n && quantity > 0n) {
        const standard = BigInt(activeRecipe.standard_baglog_count);
        estimate = (standard * quantity * 2n + baseQuantity) / (2n * baseQuantity);
        if (estimate < 1n) estimate = 1n;
        if (estimateOutput) {
          estimateOutput.textContent = window.Angka
            ? window.Angka.formatInteger(estimate.toString())
            : estimate.toString();
        }
      } else if (estimateOutput) {
        estimateOutput.textContent = '—';
      }
    };
    const scaleFromReference = () => {
      if (!activeRecipe) return;
      const referenceId = String(activeRecipe.reference_material_id);
      const baseReference = toScaled(baseLines.get(referenceId) || '0', 4);
      const controls = rowControls();
      const referenceRow = controls.find((row) => String(row.select?.value) === referenceId);
      const referenceQuantity = referenceRow ? toScaled(referenceRow.quantity.value, 4) : 0n;
      if (baseReference <= 0n || referenceQuantity <= 0n) {
        updateEstimate();
        return;
      }
      controls.forEach(({ select: rowSelect, quantity: input }) => {
        const materialId = String(rowSelect?.value || '');
        if (!materialId || materialId === referenceId) return;
        const base = toScaled(baseLines.get(materialId) || '0', 4);
        if (base <= 0n) return;
        const scaled = (base * referenceQuantity * 2n + baseReference) / (2n * baseReference);
        input.value = scaledToDisplay(scaled, 4);
      });
      updateEstimate();
    };
    const applyLocks = () => {
      const controls = rowControls();
      if (!activeRecipe) {
        controls.forEach(({ select: rowSelect, quantity }) => {
          if (rowSelect) {
            rowSelect.classList.remove('pointer-events-none', 'opacity-70');
            rowSelect.removeAttribute('aria-disabled');
            rowSelect.removeAttribute('tabindex');
          }
          if (quantity) {
            quantity.readOnly = false;
            quantity.removeAttribute('title');
            quantity.classList.remove('opacity-70');
          }
        });
        controller.updateControls();
        return;
      }
      controls.forEach(({ select: rowSelect, quantity, remove }) => {
        if (rowSelect) {
          rowSelect.classList.add('pointer-events-none', 'opacity-70');
          rowSelect.setAttribute('aria-disabled', 'true');
          rowSelect.setAttribute('tabindex', '-1');
        }
        const isReference = rowSelect && String(rowSelect.value) === String(activeRecipe.reference_material_id);
        if (quantity) {
          quantity.readOnly = !isReference;
          if (isReference) {
            quantity.removeAttribute('title');
            quantity.classList.remove('opacity-70');
          } else {
            quantity.title = 'Jumlah mengikuti takaran bahan acuan dan tidak dapat diubah.';
            quantity.classList.add('opacity-70');
          }
        }
        if (remove) remove.disabled = true;
      });
      controller.updateControls();
      const addButton = repeater.querySelector('[data-add-line]');
      if (addButton) {
        addButton.disabled = true;
        addButton.classList.add('opacity-50');
      }
      controls.forEach(({ remove }) => {
        if (remove) remove.disabled = true;
      });
    };
    const applyRecipe = () => {
      activeRecipe = recipesById.get(String(select.value)) || null;
      if (!activeRecipe) {
        baseLines = new Map();
        if (manualWrap) manualWrap.hidden = false;
        if (estimateWrap) estimateWrap.hidden = true;
        controller.replaceRows([{}]);
        applyLocks();
        return;
      }
      baseLines = new Map(activeRecipe.lines.map((line) => [String(line.material_id), String(line.quantity)]));
      if (manualWrap) manualWrap.hidden = true;
      if (estimateWrap) estimateWrap.hidden = false;
      controller.replaceRows(activeRecipe.lines.map((line) => ({
        materialId: line.material_id,
        quantity: line.quantity,
      })));
      applyLocks();
      updateEstimate();
    };

    select.addEventListener('change', applyRecipe);
    controller.list.addEventListener('input', (event) => {
      if (!activeRecipe) return;
      const input = event.target.closest('input');
      if (!input) return;
      const row = input.closest('[data-repeater-row]');
      if (String(row?.querySelector('select')?.value) === String(activeRecipe.reference_material_id)) {
        scaleFromReference();
      }
    });

    const initialRecipe = recipesById.get(String(select.value));
    if (initialRecipe) {
      activeRecipe = initialRecipe;
      baseLines = new Map(initialRecipe.lines.map((line) => [String(line.material_id), String(line.quantity)]));
      if (manualWrap) manualWrap.hidden = true;
      if (estimateWrap) estimateWrap.hidden = false;
      applyLocks();
      updateEstimate();
    }
  });
}

/* ===== Resep bahan tahapan: pilih resep mengisi baris bahan sesuai jumlah baglog =====
 * Baris hasil prefill tetap editable; baris yang takarannya membulat ke 0
 * ditandai (server menolak dengan pesan jelas). Tanpa resep → form manual. */
function initializeStageRecipePickers(root = document) {
  (root || document).querySelectorAll('form[data-stage-recipe-form]').forEach((form) => {
    if (form.dataset.stageRecipeReady === 'true') return;
    const select = form.querySelector('[data-stage-recipe-select]');
    const repeater = form.querySelector('#stage-material-rows');
    const controller = repeater?.hifaRepeater;
    if (!select || !controller) return;
    form.dataset.stageRecipeReady = 'true';
    const dataSource = document.getElementById(
      form.dataset.stageRecipeDataId || 'stage-recipe-data'
    );
    let recipes = [];
    try {
      recipes = JSON.parse(dataSource?.textContent || '[]');
    } catch {
      recipes = [];
    }
    const recipesById = new Map(recipes.map((recipe) => [String(recipe.id), recipe]));
    const stage = form.dataset.stage;

    const toScaled = (value, scale = 4) => {
      const canonical = window.Angka ? window.Angka.parse(value) : null;
      if (canonical === null) return 0n;
      const negative = canonical.startsWith('-');
      const unsigned = negative ? canonical.slice(1) : canonical;
      const [integer, fraction = ''] = unsigned.split('.');
      const scaled = BigInt((integer || '0') + (fraction + '0'.repeat(scale)).slice(0, scale));
      return negative ? -scaled : scaled;
    };
    const scaledToDisplay = (scaled, scale = 4) => {
      if (scaled <= 0n) return '';
      const factor = 10n ** BigInt(scale);
      const whole = scaled / factor;
      const fraction = (scaled % factor).toString().padStart(scale, '0').replace(/0+$/, '');
      const canonical = fraction ? `${whole}.${fraction}` : whole.toString();
      return window.Angka ? window.Angka.format(canonical, scale) : canonical;
    };
    const roundDiv = (numerator, denominator) => {
      if (denominator <= 0n) return 0n;
      return (numerator * 2n + denominator) / (2n * denominator);
    };
    const integerPart = (value) => {
      const canonical = window.Angka ? window.Angka.parse(value) : value;
      const digits = String(canonical ?? '').split(/[.,]/)[0].replace(/[^0-9]/g, '');
      return BigInt(digits || '0');
    };
    const baglogValue = () => {
      if (stage === 'logging') {
        const value = integerPart(
          form.querySelector('input[name="baglog_count"]')?.value || ''
        );
        return value > 0n ? value : 0n;
      }
      let total = 0n;
      form
        .querySelectorAll('#inoculation-allocation-rows input[name$="-baglog_count"]')
        .forEach((input) => {
          const value = integerPart(input.value);
          if (value > 0n) total += value;
        });
      return total;
    };
    const apply = () => {
      const versionId = select.value;
      // Tanpa resep terpilih, baris manual tidak boleh disentuh (perilaku
      // form manual harus identik dengan sebelum fitur resep ada).
      if (!versionId) return;
      const recipe = recipesById.get(String(versionId));
      if (!recipe) return;
      const baglog = baglogValue();
      const standard = BigInt(recipe.standard_baglog_count || 0);
      const zeroFlags = new Set();
      const rows = recipe.lines.map((line) => {
        const base = toScaled(line.quantity, 4);
        let scaled = 0n;
        if (base > 0n && baglog > 0n) {
          scaled = roundDiv(base * baglog, standard);
        }
        if (scaled <= 0n) zeroFlags.add(String(line.material_id));
        return {
          materialId: line.material_id,
          quantity: scaled <= 0n ? '' : scaledToDisplay(scaled, 4),
        };
      });
      controller.replaceRows(rows);
      controller.list.querySelectorAll('[data-repeater-row]').forEach((row) => {
        const rowSelect = row.querySelector('select');
        if (!zeroFlags.has(String(rowSelect?.value || ''))) return;
        const input = row.querySelector('input');
        if (input) {
          input.title =
            'Takaran membulat ke 0 untuk jumlah baglog ini; sesuaikan resep atau catat manual.';
          input.classList.add('field-invalid');
        }
      });
    };
    select.addEventListener('change', apply);
    form.addEventListener('input', (event) => {
      if (stage === 'logging') {
        if (event.target.matches?.('input[name="baglog_count"]')) apply();
      } else if (
        event.target.matches?.('#inoculation-allocation-rows input[name$="-baglog_count"]')
      ) {
        apply();
      }
    });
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

function dialogHasUnsavedChanges(dialog) {
  return [...dialog.querySelectorAll('form')].some((form) => form.dataset.hifaDirty === 'true' && form.dataset.submitting !== 'true');
}

function showDiscardConfirmation(dialog) {
  let layer = dialog.querySelector(':scope > [data-discard-confirmation]');
  if (!layer) {
    layer = document.createElement('div');
    layer.className = 'mp-dialog-discard-confirmation';
    layer.dataset.discardConfirmation = '';
    layer.setAttribute('role', 'alertdialog');
    layer.setAttribute('aria-modal', 'true');
    layer.setAttribute('aria-label', 'Konfirmasi buang perubahan');
    layer.innerHTML = '<div class="mp-dialog-discard-confirmation__panel"><h2 class="text-base font-bold">Buang perubahan?</h2><p class="mt-2 text-sm text-fg-muted">Perubahan yang belum disimpan akan hilang jika formulir ditutup.</p><div class="mt-5 flex flex-wrap justify-end gap-2"><button type="button" class="btn-secondary" data-discard-stay>Lanjut mengedit</button><button type="button" class="btn-danger" data-discard-confirm>Buang perubahan</button></div></div>';
    dialog.append(layer);
  }
  layer.hidden = false;
  layer.querySelector('[data-discard-stay]')?.focus();
}

function requestDialogClose(dialog) {
  if (!dialog || !dialog.open) return;
  if (dialogHasUnsavedChanges(dialog)) {
    showDiscardConfirmation(dialog);
    return;
  }
  dialog.close();
}
/* ===== Form dan overlay eksplisit =====
   Form tetap berada pada wadah yang dipilih template. JavaScript hanya
   menambahkan perilaku aksesibilitas dan state submit; tidak membungkus form
   halaman menjadi dialog secara otomatis. */
function initializeFormErrors(root) {
  if (!root) root = document;
  const forms = [];
  if (root.matches?.('form')) forms.push(root);
  if (root.querySelectorAll) forms.push(...root.querySelectorAll('form'));
  forms.forEach((form, index) => {
    if (form.dataset.hifaErrorsAnnotated === 'true') return;
    form.dataset.hifaErrorsAnnotated = 'true';
    const errors = [...form.querySelectorAll('.field-error-tooltip[role="alert"], .form-alert[role="alert"], .errorlist')]
      .filter((error) => !error.closest('template') && !error.hidden && error.textContent.trim());
    errors.forEach((error, errorIndex) => {
      if (!error.classList.contains('field-error-tooltip') && !error.classList.contains('errorlist')) return;
      const container = error.parentElement;
      const fields = container ? [...container.querySelectorAll('input:not([type=hidden]), select, textarea')] : [];
      if (fields.length === 0) return;
      error.classList.add('field-error-tooltip');
      error.setAttribute('role', 'alert');
      const firstField = fields[0];
      const fieldId = firstField.id || `hifa-field-${index}-${errorIndex}`;
      firstField.id = fieldId;
      if (!error.id) {
        const referencedId = fields
          .flatMap((field) => (field.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean))
          .find((id) => id === `${fieldId}_error` || id === `${fieldId}-error`);
        error.id = referencedId || `${fieldId}-error`;
      }
      fields.forEach((field, fieldIndex) => {
        if (!field.id) field.id = `${fieldId}-${fieldIndex}`;
        field.setAttribute('aria-invalid', 'true');
        const describedBy = new Set((field.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean));
        describedBy.add(error.id);
        field.setAttribute('aria-describedby', [...describedBy].join(' '));
        field.classList.add('field-invalid');
      });
    });

    const invalidFields = [...form.querySelectorAll('[aria-invalid="true"]')];
    const summaryMessages = errors
      .filter((error) => error.classList.contains('form-alert'))
      .map((error) => error.textContent.trim())
      .filter(Boolean);
    if ((invalidFields.length || summaryMessages.length) && !form.querySelector(':scope > .form-error-summary')) {
      const summary = document.createElement('div');
      summary.className = 'form-error-summary';
      summary.setAttribute('role', 'alert');
      const heading = document.createElement('h2');
      heading.className = 'text-sm font-semibold';
      heading.textContent = 'Periksa kembali formulir';
      summary.append(heading);
      const list = document.createElement('ul');
      summaryMessages.forEach((message) => {
        const item = document.createElement('li');
        item.textContent = message;
        list.append(item);
      });
      invalidFields.forEach((field) => {
        const item = document.createElement('li');
        const link = document.createElement('a');
        link.href = '#' + field.id;
        link.textContent = form.querySelector('label[for="' + field.id + '"]')?.textContent.trim() || field.name || 'Field wajib';
        link.addEventListener('click', () => field.focus());
        item.append(link);
        list.append(item);
      });
      summary.append(list);
      form.prepend(summary);
    }
  });
}

function focusValidationErrors(root) {
  if (!root) root = document;
  const openDialog = root.closest?.('dialog[open]') || document.querySelector('dialog[open]');
  if (openDialog) {
    const firstInvalid = openDialog.querySelector('[aria-invalid="true"]');
    const firstControl = openDialog.querySelector('input:not([type=hidden]), select, textarea, button');
    (firstInvalid || firstControl)?.focus();
    return;
  }
  const firstInvalid = [...(root.querySelectorAll?.('[aria-invalid="true"]') || [])]
    .find((field) => !field.closest('dialog') && field.offsetParent !== null);
  firstInvalid?.focus();
}

function positionFieldTooltip(control) {
  const tooltip = control?.querySelector(':scope > .field-error-tooltip');
  if (!tooltip || tooltip.offsetParent === null) return;
  tooltip.classList.remove('field-error-tooltip--above', 'field-error-tooltip--end');
  const scroller = control.closest('.mp-form-dialog__scroll-body');
  const bounds = scroller
    ? scroller.getBoundingClientRect()
    : { top: 8, left: 8, right: window.innerWidth - 8, bottom: window.innerHeight - 8 };
  const tipRect = tooltip.getBoundingClientRect();
  const controlRect = control.getBoundingClientRect();
  if (tipRect.bottom > bounds.bottom - 8 && controlRect.top - bounds.top > tipRect.height + 16) {
    tooltip.classList.add('field-error-tooltip--above');
  }
  if (tipRect.right > bounds.right - 8) {
    tooltip.classList.add('field-error-tooltip--end');
  }
}

function setSubmitPending(form, submitter) {
  const label = submitter?.dataset?.pendingLabel || 'Menyimpan…';
  const buttons = [...form.querySelectorAll('button[type="submit"], button:not([type]), input[type="submit"]')];
  buttons.forEach((button) => {
    button.disabled = true;
    if (button !== submitter) return;
    button.classList.add('is-pending');
    button.setAttribute('aria-busy', 'true');
    if (button.tagName === 'INPUT') {
      button.dataset.originalValue = button.value;
      button.value = label;
      return;
    }
    const icon = button.querySelector('svg');
    const spinner = document.createElement('span');
    spinner.className = 'btn-spinner';
    spinner.setAttribute('aria-hidden', 'true');
    if (icon) button.replaceChildren(icon, spinner, document.createTextNode(` ${label}`));
    else button.replaceChildren(spinner, document.createTextNode(label));
  });
}

function initializeConfirmDialogs() {
  const dialog = document.getElementById('hifa-confirm-dialog');
  if (!dialog || dialog.dataset.hifaConfirmBound === 'true') return;
  dialog.dataset.hifaConfirmBound = 'true';
  const message = dialog.querySelector('[data-confirm-message]');
  const cancel = () => {
    dialog._hifaConfirm = null;
    if (dialog.open) dialog.close();
  };
  dialog.querySelectorAll('[data-confirm-cancel]').forEach((button) => button.addEventListener('click', cancel));
  dialog.querySelector('[data-confirm-ok]')?.addEventListener('click', () => {
    const pending = dialog._hifaConfirm;
    dialog._hifaConfirm = null;
    if (dialog.open) dialog.close();
    if (!pending?.form) return;
    const { form, submitter } = pending;
    form.dataset.hifaDirty = 'false';
    if (typeof form.requestSubmit === 'function') form.requestSubmit(submitter || undefined);
    else form.submit();
  });
  dialog.addEventListener('cancel', (event) => {
    event.preventDefault();
    cancel();
  });
  dialog.addEventListener('close', () => {
    const trigger = dialog._hifaConfirmReturnFocus;
    dialog._hifaConfirmReturnFocus = null;
    if (trigger?.isConnected && !trigger.disabled) trigger.focus();
  });
}

function openConfirmDialog({ message, form, submitter, title = 'Konfirmasi tindakan' }) {
  const dialog = document.getElementById('hifa-confirm-dialog');
  if (!dialog?.showModal) {
    form.dataset.hifaDirty = 'false';
    if (typeof form.requestSubmit === 'function') form.requestSubmit(submitter || undefined);
    else form.submit();
    return;
  }
  initializeConfirmDialogs();
  dialog.querySelector('#hifa-confirm-title').textContent = title;
  dialog.querySelector('[data-confirm-message]').textContent = message || 'Lanjutkan tindakan ini?';
  dialog._hifaConfirm = { form, submitter };
  dialog._hifaConfirmReturnFocus = submitter;
  dialog.showModal();
  dialog.querySelector('[data-confirm-cancel]')?.focus();
}

function initializeModals(root) {
  if (!root) root = document;
  const forms = [];
  if (root.matches?.('form[method="post"]')) forms.push(root);
  if (root.querySelectorAll) forms.push(...root.querySelectorAll('form[method="post"]'));

  forms.forEach((form) => {
    if (form.dataset.hifaFormBound === 'true') return;
    form.dataset.hifaFormBound = 'true';
    form.dataset.hifaDirty = 'false';
    form.addEventListener('input', () => {
      if (form.dataset.submitting !== 'true') form.dataset.hifaDirty = 'true';
    });
    form.addEventListener('change', () => {
      if (form.dataset.submitting !== 'true') form.dataset.hifaDirty = 'true';
    });

    const dialog = form.closest('dialog');
    if (dialog) {
      if (dialog.dataset.hifaCancelBound !== 'true') {
        dialog.dataset.hifaCancelBound = 'true';
        dialog.addEventListener('cancel', (event) => {
          event.preventDefault();
          requestDialogClose(dialog);
        });
      }
      const header = dialog.querySelector('[data-modal-header], .mp-form-dialog__header');
      const description = header?.querySelector('p');
      if (description && !dialog.hasAttribute('aria-describedby')) {
        if (!description.id) description.id = `${dialog.id || 'hifa-dialog'}-description`;
        dialog.setAttribute('aria-describedby', description.id);
      }
    }

    form.addEventListener('submit', (event) => {
      if (form.dataset.submitting === 'true') {
        event.preventDefault();
        return;
      }
      form.dataset.submitting = 'true';
      form.dataset.hifaDirty = 'false';
      form.dataset.submitStartedAt = String(performance.now());
      const submitter = event.submitter || form.querySelector('button[type="submit"], button:not([type]), input[type="submit"]');
      if (submitter) setSubmitPending(form, submitter);
    });
  });
}

function initializeFilterForms(root) {
  if (!root) root = document;
  const forms = [];
  if (root.matches?.('form.filter-form')) forms.push(root);
  if (root.querySelectorAll) forms.push(...root.querySelectorAll('form.filter-form'));
  forms.forEach((form) => {
    if (form.dataset.filterAutoBound === 'true') return;
    form.dataset.filterAutoBound = 'true';
    let timer = null;
    const submit = () => {
      if (typeof form.requestSubmit === 'function') form.requestSubmit();
      else form.submit();
    };
    form.addEventListener('input', (event) => {
      const target = event.target;
      if (!target.matches?.('input[name="q"], input[type="search"]')) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(submit, 350);
    });
    form.addEventListener('change', (event) => {
      if (!event.target.matches?.('select, input[type="checkbox"], input[type="radio"]')) return;
      window.clearTimeout(timer);
      submit();
    });
  });
}

document.addEventListener('DOMContentLoaded', () => {
  initializeFormErrors(document);
  initializeModals(document);
  initializeConfirmDialogs();
  initializeToasts(document);
  initializeRepeaters(document);
  initializeMixingRecipePickers(document);
  initializeStageRecipePickers(document);
  initializePreviewFilters(document);
  updateToastHost();
  document.querySelectorAll('dialog.mp-form-dialog[data-open-on-load="true"]').forEach((dialog) => {
    if (!dialog.open) dialog.showModal();
  });
  document.querySelectorAll('template[data-open-on-load="true"]').forEach((template) => {
    const dialog = document.getElementById('hifa-shared-modal');
    const content = dialog?.querySelector('[data-modal-content]');
    if (!dialog?.showModal || !content) return;
    content.replaceChildren(template.content.cloneNode(true));
    const heading = content.querySelector('h1[id], h2[id], h3[id]');
    const description = content.querySelector('.mp-form-dialog__header p');
    if (heading) dialog.setAttribute('aria-labelledby', heading.id);
    if (description) {
      if (!description.id) description.id = 'hifa-shared-modal-description';
      dialog.setAttribute('aria-describedby', description.id);
    }
    initializeFormErrors(dialog);
    initializeModals(dialog);
    dialog.showModal();
    focusValidationErrors(dialog);
  });
  focusValidationErrors(document);
});

document.addEventListener('htmx:afterSwap', (event) => {
  initializeFormErrors(event.detail.target);
  initializeModals(event.detail.target);
  initializeToasts(event.detail.target);
  initializeRepeaters(event.detail.target);
  initializeMixingRecipePickers(event.detail.target);
  initializeStageRecipePickers(event.detail.target);
  initializePreviewFilters(event.detail.target);
  initializeFilterForms(event.detail.target);
  focusValidationErrors(event.detail.target);
});

document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return;
  if (event.target.closest?.('dialog[open]')) return;
  document.querySelectorAll('details.row-menu[open]').forEach((menu) => {
    menu.open = false;
    menu.querySelector('summary')?.focus();
  });
});

document.addEventListener('pointerover', (event) => {
  const control = event.target.closest?.('.form-field-control');
  if (control) positionFieldTooltip(control);
});

document.addEventListener('focusin', (event) => {
  const control = event.target.closest?.('.form-field-control');
  if (control) positionFieldTooltip(control);
});

document.addEventListener('click', (event) => {
  const confirmTrigger = event.target.closest('[data-confirm-submit]');
  if (confirmTrigger) {
    const form = confirmTrigger.closest('form') || (confirmTrigger.matches('form') ? confirmTrigger : null);
    if (form) {
      event.preventDefault();
      const submitter = confirmTrigger.matches('button, input[type="submit"]') ? confirmTrigger : form.querySelector('button[type="submit"], button:not([type]), input[type="submit"]');
      openConfirmDialog({
        message: confirmTrigger.dataset.confirmSubmit,
        title: confirmTrigger.dataset.confirmTitle || 'Konfirmasi tindakan',
        form,
        submitter,
      });
      return;
    }
  }
  const payButton = event.target.closest('[data-pay-purchase]');
  const applyPaySelection = () => {
    if (!payButton) return;
    const modal = document.getElementById(payButton.dataset.payModal || 'payment-modal');
    const select = modal?.querySelector('select[name="purchase"]');
    if (select) {
      select.value = payButton.dataset.payPurchase || '';
      select.dispatchEvent(new Event('change', { bubbles: true }));
    }
    const amount = modal?.querySelector('input[name="amount"]');
    const remaining = payButton.dataset.payRemaining;
    if (amount && remaining) {
      amount.value = window.Angka?.format ? window.Angka.format(remaining, 2) : remaining;
    }
  };
  const closeButton = event.target.closest('[data-modal-close]');
  if (closeButton) {
    const dialog = closeButton.closest('dialog');
    requestDialogClose(dialog);
    return;
  }
  const stayButton = event.target.closest('[data-discard-stay]');
  if (stayButton) {
    const layer = stayButton.closest('[data-discard-confirmation]');
    if (layer) layer.hidden = true;
    const dialog = stayButton.closest('dialog');
    dialog?.querySelector('[data-modal-close]')?.focus();
    return;
  }
  const discardButton = event.target.closest('[data-discard-confirm]');
  if (discardButton) {
    const dialog = discardButton.closest('dialog');
    dialog?.querySelectorAll('form').forEach((form) => { form.dataset.hifaDirty = 'false'; });
    if (dialog?.open) dialog.close();
    return;
  }
  const templateButton = event.target.closest('[data-modal-template]');
  if (templateButton) {
    const template = document.getElementById(templateButton.dataset.modalTemplate);
    const dialog = document.getElementById(templateButton.dataset.modalTarget || 'hifa-shared-modal');
    const content = dialog?.querySelector('[data-modal-content]');
    if (template?.content && content && dialog?.showModal) {
      content.replaceChildren(template.content.cloneNode(true));
      const heading = content.querySelector('h1[id], h2[id], h3[id]');
      const description = content.querySelector('.mp-form-dialog__header p, .form-page__header p');
      if (heading) dialog.setAttribute('aria-labelledby', heading.id);
      if (description) {
        if (!description.id) description.id = `${dialog.id}-description`;
        dialog.setAttribute('aria-describedby', description.id);
      } else {
        dialog.removeAttribute('aria-describedby');
      }
      dialog._hifaReturnFocus = templateButton;
      dialog._hifaOpenedAt = performance.now();
      initializeFormErrors(dialog);
      initializeModals(dialog);
      dialog.showModal();
      focusValidationErrors(dialog);
    }
    updateToastHost();
    applyPaySelection();
    return;
  }
  const openButton = event.target.closest('[data-modal-open]');
  if (openButton) {
    const dialog = document.getElementById(openButton.dataset.modalOpen);
    if (dialog?.showModal) {
      dialog._hifaReturnFocus = openButton;
      dialog._hifaOpenedAt = performance.now();
      dialog.showModal();
    }
    updateToastHost();
    applyPaySelection();
    return;
  }
  applyPaySelection();
});

window.addEventListener('beforeunload', (event) => {
  const dirty = [...document.querySelectorAll('form[data-hifa-dirty="true"]')]
    .some((form) => form.dataset.submitting !== 'true');
  if (dirty) {
    event.preventDefault();
    event.returnValue = '';
  }
});

document.addEventListener('close', (event) => {
  const dialog = event.target;
  if (!dialog.matches?.('dialog.mp-form-dialog')) return;
  if (dialog._hifaOpenedAt) {
    window.HifaUxMetrics?.record('dialog_open', performance.now() - dialog._hifaOpenedAt, { dialog: dialog.id || '' });
    dialog._hifaOpenedAt = null;
  }
  const trigger = dialog._hifaReturnFocus;
  dialog._hifaReturnFocus = null;
  if (trigger?.isConnected && !trigger.disabled) trigger.focus();
}, true);

window.addEventListener('pagehide', () => {
  document.querySelectorAll('form[data-submitting="true"]').forEach((form) => {
    if (!form.dataset.submitStartedAt) return;
    window.HifaUxMetrics?.record('form_submit', performance.now() - Number(form.dataset.submitStartedAt), {
      form: form.getAttribute('action') || window.location.pathname,
      page: window.location.pathname,
    });
    form.dataset.submitStartedAt = '';
  });
});


