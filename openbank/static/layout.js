"use strict";

const dashboardLayout = (() => {
  const root = document.getElementById("view");
  const menu = document.getElementById("nav");
  const menuItems = [...menu.children].map(link => {
    const item = document.createElement("div");
    item.className = "layout-menu-item";
    item.dataset.layoutItem = link.hash;
    item.dataset.layoutLabel = link.textContent.trim();
    link.before(item);
    item.append(link);
    return item;
  });
  const menuKey = "openbank-menu-layout";
  const toggle = document.getElementById("layout-toggle");
  const reset = document.getElementById("layout-reset");
  const status = document.getElementById("layout-status");
  let active = false;
  let storageKey = "";
  let groups = [];
  let dragged = null;

  function order(key = storageKey) {
    try { return JSON.parse(localStorage.getItem(key)) || {}; }
    catch { return {}; }
  }

  function save() {
    const layout = Object.fromEntries(groups.map(({key, parent}) => [key,
      [...parent.children].filter(item => item.dataset.layoutItem).map(item => item.dataset.layoutItem)]));
    const menuOrder = layout.menu;
    delete layout.menu;
    try {
      localStorage.setItem(storageKey, JSON.stringify({...order(), ...layout}));
      localStorage.setItem(menuKey, JSON.stringify({menu: menuOrder}));
    }
    catch { status.textContent = "El navegador no pudo guardar el orden."; }
  }

  function move(item, target) {
    if (!target || item === target || item.parentElement !== target.parentElement) return;
    const following = Boolean(item.compareDocumentPosition(target) & Node.DOCUMENT_POSITION_FOLLOWING);
    target.insertAdjacentElement(following ? "afterend" : "beforebegin", item);
    status.textContent = "Elemento movido.";
    save();
  }

  function controls() {
    root.classList.toggle("layout-editing", active);
    menu.classList.toggle("layout-editing", active);
    toggle.setAttribute("aria-pressed", String(active));
    toggle.textContent = active ? "Terminar edición" : "Editar distribución";
    reset.hidden = !active;
    for (const panel of [root, menu]) {
      panel.querySelectorAll(".layout-controls").forEach(element => element.remove());
    }
    if (!active) return;
    for (const {items} of groups) {
      for (const item of items) {
        const actions = document.createElement("div");
        actions.className = "layout-controls";
        for (const [symbol, direction, label] of [["↑", -1, "Mover antes"], ["↓", 1, "Mover después"], ["⠿", 0, "Arrastrar"]]) {
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = symbol;
          button.title = label;
          button.setAttribute("aria-label", label + " · " + (item.dataset.layoutLabel || item.dataset.layoutItem));
          if (direction) button.onclick = () => {
            const items = [...item.parentElement.children].filter(node => node.dataset.layoutItem);
            move(item, items[items.indexOf(item) + direction]);
            button.focus();
          };
          else {
            button.draggable = true;
            button.ondragstart = event => {
              dragged = item;
              event.dataTransfer.effectAllowed = "move";
              event.dataTransfer.setData("text/plain", item.dataset.layoutItem);
            };
            button.ondragend = () => { dragged = null; };
          }
          actions.append(button);
        }
        item.prepend(actions);
      }
    }
  }

  function dropTarget(element) {
    let target = element.closest("[data-layout-item]");
    while (target && dragged && target.parentElement !== dragged.parentElement) {
      target = target.parentElement.closest("[data-layout-item]");
    }
    return target;
  }

  document.addEventListener("dragover", event => {
    const target = dropTarget(event.target);
    if (dragged && target?.parentElement === dragged.parentElement) event.preventDefault();
  });
  document.addEventListener("drop", event => {
    const target = dropTarget(event.target);
    if (!dragged || !target) return;
    event.preventDefault();
    move(dragged, target);
    dragged = null;
  });

  toggle.onclick = () => { active = !active; controls(); };
  reset.onclick = () => {
    try {
      localStorage.removeItem(storageKey);
      localStorage.removeItem(menuKey);
    } catch {}
    groups.forEach(({parent, items}) => items.forEach(item => parent.append(item)));
    status.textContent = "Orden original restaurado.";
  };

  return function apply(page) {
    storageKey = "openbank-layout-" + page;
    groups = [{key: "menu", parent: menu, items: menuItems}];
    for (const id of order(menuKey).menu || []) {
      const item = menuItems.find(node => node.dataset.layoutItem === id);
      if (item) menu.append(item);
    }
    const saved = order();
    const selectors = [["sections", root, ".section, .card-grid, .grid-two"],
      ...[...root.querySelectorAll(".card-grid, .grid-two, .drive-list, .briefing, .brief-content, .brief-report-grid, .brief-voice-grid")]
        .map(parent => [parent.className + ":" + (parent.closest(".section")?.querySelector("h2")?.textContent || ""), parent,
          ".panel, .section, .drive-folder, .brief-cohort, .brief-actions, .brief-rail, .brief-content"])];
    for (const [key, parent, selector] of selectors) {
      const items = [...parent.children].filter(item => item.matches(selector) && !item.matches(".layout-controls"));
      if (items.length < 2) continue;
      items.forEach((item, index) => {
        item.dataset.layoutItem = item.querySelector("h2,h3,summary")?.textContent.trim() || "Bloque " + (index + 1);
      });
      groups.push({key, parent, items});
      for (const label of Array.isArray(saved[key]) ? saved[key] : []) {
        const item = items.find(node => node.dataset.layoutItem === label);
        if (item) parent.append(item);
      }
    }
    toggle.hidden = !groups.length;
    controls();
    if (!groups.length) reset.hidden = true;
  };
})();
