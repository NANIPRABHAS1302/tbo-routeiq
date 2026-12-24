/**
 * Unified Editable Guests & Rooms Selector (Milestone 3.5B).
 * - Adults (1–30), Children (0–15), Rooms (1–10) with [-] [input] [+]
 * - Direct numerical keyboard entry rejecting negative/fractional/invalid values
 * - Dynamic Child Age selectors (0–17 yrs) with complimentary-age policy hint
 * - Summary string ("2 Adults, 1 Child, 1 Room") + Apply & Reset controls
 * - Keeps underlying #agent-adults, #agent-children, #agent-rooms inputs synced
 */

const BOUNDS = {
  adults: { min: 1, max: 30 },
  children: { min: 0, max: 15 },
  rooms: { min: 1, max: 10 },
};

function clampInt(val, min, max, fallback) {
  const n = Math.floor(Number(val));
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, n));
}

export function createOccupancyPicker({
  adultsInputId,
  childrenInputId,
  roomsInputId,
  triggerBtnId,
  popoverId,
  onApply,
}) {
  const adultsEl = document.getElementById(adultsInputId);
  const childrenEl = document.getElementById(childrenInputId);
  const roomsEl = document.getElementById(roomsInputId);
  const triggerBtn = document.getElementById(triggerBtnId);
  const popover = document.getElementById(popoverId);

  if (!adultsEl || !childrenEl || !roomsEl || !triggerBtn || !popover) {
    return { getState: () => ({ adults: 2, children: 0, rooms: 1, childrenAges: [] }) };
  }

  let committed = {
    adults: clampInt(adultsEl.value || 2, BOUNDS.adults.min, BOUNDS.adults.max, 2),
    children: clampInt(childrenEl.value || 0, BOUNDS.children.min, BOUNDS.children.max, 0),
    rooms: clampInt(roomsEl.value || 1, BOUNDS.rooms.min, BOUNDS.rooms.max, 1),
    childrenAges: [],
  };

  let draft = { ...committed, childrenAges: [...committed.childrenAges] };

  function syncChildrenAgesArray(target) {
    while (target.childrenAges.length < target.children) {
      target.childrenAges.push(6);
    }
    if (target.childrenAges.length > target.children) {
      target.childrenAges = target.childrenAges.slice(0, target.children);
    }
  }

  function formatSummary(st) {
    const aLbl = `${st.adults} ${st.adults === 1 ? "Adult" : "Adults"}`;
    const cLbl = `${st.children} ${st.children === 1 ? "Child" : "Children"}`;
    const rLbl = `${st.rooms} ${st.rooms === 1 ? "Room" : "Rooms"}`;
    return `${aLbl}, ${cLbl}, ${rLbl}`;
  }

  function syncHiddenInputs() {
    adultsEl.value = String(committed.adults);
    childrenEl.value = String(committed.children);
    roomsEl.value = String(committed.rooms);
    const span = triggerBtn.querySelector(".occ-summary-text");
    if (span) span.textContent = formatSummary(committed);
    else triggerBtn.textContent = formatSummary(committed);
  }

  function render() {
    syncChildrenAgesArray(draft);
    if (draft.adults < draft.rooms) {
      draft.adults = draft.rooms;
    }

    const rowHtml = (key, label, sub) => `
      <div class="occ-row">
        <div>
          <strong>${label}</strong>
          <small class="muted">${sub}</small>
        </div>
        <div class="occ-stepper">
          <button type="button" class="occ-btn occ-dec" data-key="${key}" aria-label="Decrease ${label}">&minus;</button>
          <input type="number" class="occ-num" data-key="${key}" value="${draft[key]}" min="${BOUNDS[key].min}" max="${BOUNDS[key].max}" step="1" aria-label="${label}" />
          <button type="button" class="occ-btn occ-inc" data-key="${key}" aria-label="Increase ${label}">+</button>
        </div>
      </div>
    `;

    const agesHtml = draft.children
      ? `
      <div class="occ-ages-box">
        <span class="corridor-mini-label">Child Ages at Check-In (0–5 yrs complimentary on standard rules)</span>
        <div class="occ-ages-grid">
          ${draft.childrenAges
            .map(
              (age, idx) => `
            <label class="field">
              <span>Child ${idx + 1}</span>
              <select class="occ-child-age" data-idx="${idx}">
                ${Array.from({ length: 18 }, (_, a) => `<option value="${a}" ${a === age ? "selected" : ""}>${a} ${a === 1 ? "yr" : "yrs"}</option>`).join("")}
              </select>
            </label>`
            )
            .join("")}
        </div>
      </div>`
      : "";

    popover.innerHTML = `
      ${rowHtml("adults", "Adults", "Ages 18+ (1–30)")}
      ${rowHtml("children", "Children", "Ages 0–17 (0–15)")}
      ${rowHtml("rooms", "Rooms", "Min 1 adult/room (1–10)")}
      ${agesHtml}
      <div class="occ-footer">
        <span class="muted" style="font-size:0.75rem;">${formatSummary(draft)}</span>
        <div class="row-actions">
          <button type="button" class="btn btn-ghost btn-sm occ-reset">Reset</button>
          <button type="button" class="btn btn-primary btn-sm occ-apply">Apply</button>
        </div>
      </div>
    `;

    popover.querySelectorAll(".occ-dec").forEach((btn) => {
      btn.addEventListener("click", () => {
        const k = btn.dataset.key;
        draft[k] = clampInt(draft[k] - 1, BOUNDS[k].min, BOUNDS[k].max, draft[k]);
        if (k === "adults" && draft.adults < draft.rooms) draft.rooms = draft.adults;
        render();
      });
    });

    popover.querySelectorAll(".occ-inc").forEach((btn) => {
      btn.addEventListener("click", () => {
        const k = btn.dataset.key;
        draft[k] = clampInt(draft[k] + 1, BOUNDS[k].min, BOUNDS[k].max, draft[k]);
        if (k === "rooms" && draft.adults < draft.rooms) draft.adults = draft.rooms;
        render();
      });
    });

    popover.querySelectorAll(".occ-num").forEach((inp) => {
      inp.addEventListener("change", () => {
        const k = inp.dataset.key;
        draft[k] = clampInt(inp.value, BOUNDS[k].min, BOUNDS[k].max, draft[k]);
        if (k === "rooms" && draft.adults < draft.rooms) draft.adults = draft.rooms;
        if (k === "adults" && draft.adults < draft.rooms) draft.rooms = draft.adults;
        render();
      });
    });

    popover.querySelectorAll(".occ-child-age").forEach((sel) => {
      sel.addEventListener("change", () => {
        draft.childrenAges[Number(sel.dataset.idx)] = clampInt(sel.value, 0, 17, 6);
      });
    });

    popover.querySelector(".occ-reset").addEventListener("click", () => {
      draft = { adults: 2, children: 0, rooms: 1, childrenAges: [] };
      render();
    });

    popover.querySelector(".occ-apply").addEventListener("click", () => {
      syncChildrenAgesArray(draft);
      committed = { ...draft, childrenAges: [...draft.childrenAges] };
      syncHiddenInputs();
      close();
      if (onApply) onApply({ ...committed });
    });
  }

  function open() {
    draft = { ...committed, childrenAges: [...committed.childrenAges] };
    popover.hidden = false;
    triggerBtn.setAttribute("aria-expanded", "true");
    render();
  }

  function close() {
    popover.hidden = true;
    triggerBtn.setAttribute("aria-expanded", "false");
  }

  popover.addEventListener("click", (e) => e.stopPropagation());

  triggerBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (popover.hidden) open();
    else close();
  });

  document.addEventListener("click", (e) => {
    if (!popover.hidden && !popover.contains(e.target) && !triggerBtn.contains(e.target)) {
      close();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !popover.hidden) {
      close();
      triggerBtn.focus();
    }
  });

  syncHiddenInputs();
  return {
    getState: () => ({ ...committed, childrenAges: [...committed.childrenAges] }),
    open,
    close,
  };
}
