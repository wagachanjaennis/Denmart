(() => {
  "use strict";
  const grid = document.getElementById("storefrontOrderGrid");
  const form = document.getElementById("storefrontOrderForm");
  const output = document.getElementById("orderedProductIds");
  const universalToggle = document.getElementById("universalEditToggle");
  const universalSave = document.getElementById("universalEditSave");
  if (!grid || !form || !output) return;

  const cards = () => Array.from(grid.querySelectorAll(":scope > .storefront-order-card"));
  const sync = () => { output.value = JSON.stringify(cards().map(card => card.dataset.productId)); };
  const setUniversalEdit = active => {
    grid.classList.toggle("is-editing", active);
    if (universalSave) universalSave.value = active ? "1" : "0";
    if (universalToggle) {
      universalToggle.setAttribute("aria-pressed", active ? "true" : "false");
      universalToggle.textContent = active ? "Universal edit is on" : "Enable Universal edit";
    }
  };

  universalToggle?.addEventListener("click", () => {
    setUniversalEdit(!grid.classList.contains("is-editing"));
  });

  const move = (card, direction) => {
    if (!card) return;
    if (direction === "up" && card.previousElementSibling) grid.insertBefore(card, card.previousElementSibling);
    if (direction === "down" && card.nextElementSibling) grid.insertBefore(card.nextElementSibling, card);
    sync();
  };
  grid.addEventListener("click", event => {
    const button = event.target.closest("button[data-move]");
    if (!button) return;
    move(button.closest(".storefront-order-card"), button.dataset.move);
  });

  // A photo may be chosen normally or dropped directly onto its matching product card.
  grid.addEventListener("change", event => {
    const input = event.target.closest(".storefront-photo-input");
    if (!input) return;
    const card = input.closest(".storefront-order-card");
    const status = card?.querySelector(".storefront-photo-filename");
    const file = input.files?.[0];
    if (status) status.textContent = file ? `Ready to save: ${file.name}` : "No new photo selected";
    if (file && card) {
      const old = card.querySelector(".storefront-card-image");
      const preview = URL.createObjectURL(file);
      if (old) old.src = preview;
      else {
        const empty = card.querySelector(".storefront-order-no-image");
        if (empty) {
          const img = document.createElement("img");
          img.className = "storefront-card-image";
          img.alt = card.dataset.productName || "Selected product photo";
          img.src = preview;
          empty.replaceWith(img);
        }
      }
    }
  });

  const hasFiles = event => Array.from(event.dataTransfer?.types || []).includes("Files");
  grid.addEventListener("dragover", event => {
    if (!hasFiles(event)) return;
    const card = event.target.closest(".storefront-order-card");
    if (!card) return;
    event.preventDefault();
    card.classList.add("is-photo-over");
    if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
  });
  grid.addEventListener("dragleave", event => {
    const card = event.target.closest(".storefront-order-card");
    if (card && !card.contains(event.relatedTarget)) card.classList.remove("is-photo-over");
  });
  grid.addEventListener("drop", event => {
    if (!hasFiles(event)) return;
    const card = event.target.closest(".storefront-order-card");
    if (!card) return;
    event.preventDefault();
    card.classList.remove("is-photo-over");
    const file = Array.from(event.dataTransfer.files || []).find(item => item.type.startsWith("image/"));
    if (!file) return;
    const input = card.querySelector(".storefront-photo-input");
    if (!input) return;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    input.dispatchEvent(new Event("change", {bubbles:true}));
  });

  let dragged = null;
  let pointerId = null;
  let moved = false;
  let startX = 0;
  let startY = 0;
  const clearDrag = () => {
    if (dragged) dragged.classList.remove("is-dragging");
    cards().forEach(card => card.classList.remove("is-over"));
    dragged = null; pointerId = null; moved = false;
    sync();
  };
  const insertAtPointer = (x, y) => {
    const target = document.elementFromPoint(x, y)?.closest(".storefront-order-card");
    if (!target || target === dragged || !grid.contains(target)) return;
    const rect = target.getBoundingClientRect();
    const after = (y > rect.top + rect.height / 2) ||
      (Math.abs(y - (rect.top + rect.height / 2)) < rect.height / 2 && x > rect.left + rect.width / 2);
    grid.insertBefore(dragged, after ? target.nextElementSibling : target);
  };
  grid.addEventListener("pointerdown", event => {
    const handle = event.target.closest(".storefront-drag-handle");
    if (!handle || event.button !== 0) return;
    dragged = handle.closest(".storefront-order-card");
    if (!dragged) return;
    pointerId = event.pointerId; startX = event.clientX; startY = event.clientY; moved = false;
    event.preventDefault();
  });
  document.addEventListener("pointermove", event => {
    if (!dragged || event.pointerId !== pointerId) return;
    if (!moved && Math.hypot(event.clientX - startX, event.clientY - startY) < 5) return;
    moved = true; dragged.classList.add("is-dragging");
    dragged.style.pointerEvents = "none";
    insertAtPointer(event.clientX, event.clientY);
    dragged.style.pointerEvents = "";
  });
  document.addEventListener("pointerup", event => {
    if (!dragged || event.pointerId !== pointerId) return;
    clearDrag();
  });
  document.addEventListener("pointercancel", event => {
    if (dragged && event.pointerId === pointerId) clearDrag();
  });
  grid.addEventListener("keydown", event => {
    if (!event.target.matches(".storefront-drag-handle")) return;
    if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      event.preventDefault();
      move(event.target.closest(".storefront-order-card"), event.key === "ArrowUp" ? "up" : "down");
    }
  });
  form.addEventListener("submit", sync);
  sync();
})();
