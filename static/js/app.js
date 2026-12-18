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
});

document.addEventListener('click', (event) => {
  const openButton = event.target.closest('[data-modal-open]');
  if (openButton) {
    document.getElementById(openButton.dataset.modalOpen)?.showModal();
    updateToastHost();
    return;
  }
  const closeButton = event.target.closest('[data-modal-close]');
  if (closeButton) closeButton.closest('dialog')?.close();
});

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') {
    document.querySelectorAll('dialog.mp-form-dialog[open]').forEach((dialog) => dialog.close());
  }
});
