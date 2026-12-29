const board = document.querySelector('[data-workspace-board]');
const dialog = document.querySelector('[data-workspace-dialog]');

if (board && dialog) {
  const panels = [...board.querySelectorAll('[data-workspace-panel]')];
  const panelById = new Map(panels.map((panel) => [panel.dataset.panelId, panel]));
  const controls = dialog.querySelector('[data-workspace-controls]');
  const userId = board.dataset.workspaceUser || 'anonymous';
  const storageKey = `hifa-workspace:v1:${userId}`;
  const defaultOrder = panels.map((panel) => panel.dataset.panelId);

  const readState = () => {
    try {
      const stored = JSON.parse(localStorage.getItem(storageKey) || 'null');
      const requestedOrder = Array.isArray(stored?.order) ? stored.order : [];
      const order = [
        ...requestedOrder.filter((id, index) => panelById.has(id) && requestedOrder.indexOf(id) === index),
        ...defaultOrder.filter((id) => !requestedOrder.includes(id)),
      ];
      const visible = {};
      panels.forEach((panel) => {
        const value = stored?.visible?.[panel.dataset.panelId];
        visible[panel.dataset.panelId] = typeof value === 'boolean' ? value : true;
      });
      return { order, visible };
    } catch {
      return { order: [...defaultOrder], visible: Object.fromEntries(defaultOrder.map((id) => [id, true])) };
    }
  };

  let state = readState();

  const saveState = () => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(state));
    } catch {
      // Workspace tetap bisa diatur sementara bila storage browser tidak tersedia.
    }
  };

  const applyState = () => {
    state.order.forEach((id) => {
      const panel = panelById.get(id);
      if (!panel) return;
      panel.hidden = !state.visible[id];
      board.appendChild(panel);
    });
  };

  const movePanel = (id, offset) => {
    const index = state.order.indexOf(id);
    const target = index + offset;
    if (index < 0 || target < 0 || target >= state.order.length) return;
    [state.order[index], state.order[target]] = [state.order[target], state.order[index]];
    applyState();
    renderControls();
    saveState();
  };

  function renderControls() {
    controls.replaceChildren();
    state.order.forEach((id, index) => {
      const panel = panelById.get(id);
      if (!panel) return;

      const row = document.createElement('li');
      row.className = 'workspace-panel-settings__row';

      const label = document.createElement('label');
      label.className = 'workspace-panel-settings__visibility';
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.checked = state.visible[id];
      checkbox.setAttribute('aria-label', `Tampilkan panel ${panel.dataset.panelLabel}`);
      checkbox.addEventListener('change', () => {
        state.visible[id] = checkbox.checked;
        applyState();
        saveState();
      });
      const title = document.createElement('span');
      title.textContent = panel.dataset.panelLabel;
      label.append(checkbox, title);

      const order = document.createElement('span');
      order.className = 'workspace-panel-settings__order';
      const up = document.createElement('button');
      up.type = 'button';
      up.textContent = 'Naikkan';
      up.title = `Naikkan panel ${panel.dataset.panelLabel}`;
      up.disabled = index === 0;
      up.addEventListener('click', () => movePanel(id, -1));
      const down = document.createElement('button');
      down.type = 'button';
      down.textContent = 'Turunkan';
      down.title = `Turunkan panel ${panel.dataset.panelLabel}`;
      down.disabled = index === state.order.length - 1;
      down.addEventListener('click', () => movePanel(id, 1));
      order.append(up, down);

      row.append(label, order);
      controls.append(row);
    });
  }

  applyState();
  renderControls();

  document.querySelector('[data-workspace-open]')?.addEventListener('click', () => dialog.showModal());
  dialog.querySelector('[data-workspace-close]')?.addEventListener('click', () => dialog.close());
  dialog.querySelector('[data-workspace-done]')?.addEventListener('click', () => dialog.close());
  dialog.querySelector('[data-workspace-reset]')?.addEventListener('click', () => {
    state = {
      order: [...defaultOrder],
      visible: Object.fromEntries(defaultOrder.map((id) => [id, true])),
    };
    applyState();
    renderControls();
    try {
      localStorage.removeItem(storageKey);
    } catch {
      saveState();
    }
  });
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });
}