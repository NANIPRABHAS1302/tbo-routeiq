/**
 * Interactive Dual-Month Date-Range Calendar (Milestone 3.5A).
 * - Dual-month desktop view, single-month mobile view
 * - Month & Year navigation, range highlighting, local-date past disabling
 * - Automatic night calculation, Today / Clear / Apply Dates controls
 * - Full keyboard navigation & Escape dismissal
 * - Keeps underlying ISO inputs (#agent-checkin, #agent-checkout) synced
 */

const MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];
const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];

function localTodayIso() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function addDaysIso(iso, delta) {
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d + delta);
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
}

function diffNights(startIso, endIso) {
  if (!startIso || !endIso) return 0;
  const [y1, m1, d1] = startIso.split("-").map(Number);
  const [y2, m2, d2] = endIso.split("-").map(Number);
  const t1 = new Date(y1, m1 - 1, d1).getTime();
  const t2 = new Date(y2, m2 - 1, d2).getTime();
  return Math.max(0, Math.round((t2 - t1) / 86400000));
}

function formatReadable(iso) {
  if (!iso) return "Select date";
  const [y, m, d] = iso.split("-").map(Number);
  return `${String(d).padStart(2, "0")} ${MONTHS[m - 1].slice(0, 3)} ${y}`;
}

export function createDateRangePicker({ checkInInputId, checkOutInputId, triggerBtnId, popoverId, onApply }) {
  const checkInEl = document.getElementById(checkInInputId);
  const checkOutEl = document.getElementById(checkOutInputId);
  const triggerBtn = document.getElementById(triggerBtnId);
  const popover = document.getElementById(popoverId);

  if (!checkInEl || !checkOutEl || !triggerBtn || !popover) {
    return { refreshSummary: () => {} };
  }

  const today = localTodayIso();
  if (!checkInEl.value || checkInEl.value < today) {
    checkInEl.value = addDaysIso(today, 7);
    checkOutEl.value = addDaysIso(today, 9);
  }

  let draftStart = checkInEl.value;
  let draftEnd = checkOutEl.value;
  const initParts = draftStart.split("-").map(Number);
  let viewYear = initParts[0];
  let viewMonth = initParts[1] - 1; // 0-indexed

  function updateTriggerSummary() {
    const nights = diffNights(checkInEl.value, checkOutEl.value);
    const label = `${formatReadable(checkInEl.value)} → ${formatReadable(checkOutEl.value)} · ${nights} ${nights === 1 ? "night" : "nights"}`;
    const span = triggerBtn.querySelector(".drp-summary-text");
    if (span) span.textContent = label;
    else triggerBtn.textContent = label;
  }

  function renderMonthGrid(year, monthIdx) {
    const firstDay = new Date(year, monthIdx, 1).getDay();
    const daysInMonth = new Date(year, monthIdx + 1, 0).getDate();
    const minIso = localTodayIso();

    let cells = WEEKDAYS.map((w) => `<span class="drp-wd">${w}</span>`).join("");
    for (let i = 0; i < firstDay; i += 1) {
      cells += `<span class="drp-empty"></span>`;
    }
    for (let d = 1; d <= daysInMonth; d += 1) {
      const iso = `${year}-${String(monthIdx + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
      const isPast = iso < minIso;
      const isStart = draftStart && iso === draftStart;
      const isEnd = draftEnd && iso === draftEnd;
      const inRange = draftStart && draftEnd && iso > draftStart && iso < draftEnd;
      const cls = [
        "drp-day",
        isPast ? "drp-disabled" : "",
        isStart ? "drp-start" : "",
        isEnd ? "drp-end" : "",
        inRange ? "drp-in-range" : "",
        iso === minIso ? "drp-today" : "",
      ]
        .filter(Boolean)
        .join(" ");
      cells += `<button type="button" class="${cls}" data-iso="${iso}" ${isPast ? "disabled" : ""} aria-label="${formatReadable(iso)}">${d}</button>`;
    }

    return `
      <div class="drp-month">
        <div class="drp-month-title">${MONTHS[monthIdx]} ${year}</div>
        <div class="drp-grid">${cells}</div>
      </div>
    `;
  }

  function render() {
    const isMobile = window.innerWidth < 768;
    const nextMonth = viewMonth === 11 ? 0 : viewMonth + 1;
    const nextYear = viewMonth === 11 ? viewYear + 1 : viewYear;
    const nights = diffNights(draftStart, draftEnd);
    const curYear = new Date().getFullYear();

    popover.innerHTML = `
      <div class="drp-header">
        <button type="button" class="icon-btn drp-prev" aria-label="Previous month">&lsaquo;</button>
        <div class="drp-selects">
          <select class="drp-month-sel" aria-label="Select month">
            ${MONTHS.map((m, idx) => `<option value="${idx}" ${idx === viewMonth ? "selected" : ""}>${m}</option>`).join("")}
          </select>
          <select class="drp-year-sel" aria-label="Select year">
            ${Array.from({ length: 4 }, (_, i) => curYear + i)
              .map((y) => `<option value="${y}" ${y === viewYear ? "selected" : ""}>${y}</option>`)
              .join("")}
          </select>
        </div>
        <button type="button" class="icon-btn drp-next" aria-label="Next month">&rsaquo;</button>
      </div>

      <div class="drp-months ${isMobile ? "single" : "dual"}">
        ${renderMonthGrid(viewYear, viewMonth)}
        ${isMobile ? "" : renderMonthGrid(nextYear, nextMonth)}
      </div>

      <div class="drp-footer">
        <div class="drp-status">
          <strong>${draftStart ? formatReadable(draftStart) : "Check-in"} &rarr; ${draftEnd ? formatReadable(draftEnd) : "Check-out"}</strong>
          <span class="muted">${nights > 0 ? `${nights} ${nights === 1 ? "night" : "nights"}` : "Select check-out date"}</span>
        </div>
        <div class="drp-actions">
          <button type="button" class="btn btn-ghost btn-sm drp-btn-today">Today</button>
          <button type="button" class="btn btn-ghost btn-sm drp-btn-clear">Clear</button>
          <button type="button" class="btn btn-primary btn-sm drp-btn-apply" ${nights <= 0 ? "disabled" : ""}>Apply Dates</button>
        </div>
      </div>
    `;

    popover.querySelector(".drp-prev").addEventListener("click", () => {
      if (viewMonth === 0) {
        viewMonth = 11;
        viewYear -= 1;
      } else {
        viewMonth -= 1;
      }
      render();
    });

    popover.querySelector(".drp-next").addEventListener("click", () => {
      if (viewMonth === 11) {
        viewMonth = 0;
        viewYear += 1;
      } else {
        viewMonth += 1;
      }
      render();
    });

    popover.querySelector(".drp-month-sel").addEventListener("change", (e) => {
      viewMonth = Number(e.target.value);
      render();
    });
    popover.querySelector(".drp-year-sel").addEventListener("change", (e) => {
      viewYear = Number(e.target.value);
      render();
    });

    popover.querySelectorAll(".drp-day:not(:disabled)").forEach((btn) => {
      btn.addEventListener("click", () => {
        const picked = btn.dataset.iso;
        if (!draftStart || (draftStart && draftEnd) || picked <= draftStart) {
          draftStart = picked;
          draftEnd = "";
        } else {
          draftEnd = picked;
        }
        render();
      });
    });

    popover.querySelector(".drp-btn-today").addEventListener("click", () => {
      const t = localTodayIso();
      draftStart = t;
      draftEnd = addDaysIso(t, 1);
      const parts = t.split("-").map(Number);
      viewYear = parts[0];
      viewMonth = parts[1] - 1;
      render();
    });

    popover.querySelector(".drp-btn-clear").addEventListener("click", () => {
      draftStart = "";
      draftEnd = "";
      render();
    });

    popover.querySelector(".drp-btn-apply").addEventListener("click", () => {
      if (!draftStart || !draftEnd || draftEnd <= draftStart) return;
      checkInEl.value = draftStart;
      checkOutEl.value = draftEnd;
      updateTriggerSummary();
      close();
      if (onApply) onApply({ checkIn: draftStart, checkOut: draftEnd, nights: diffNights(draftStart, draftEnd) });
    });
  }

  function open() {
    draftStart = checkInEl.value;
    draftEnd = checkOutEl.value;
    if (draftStart) {
      const p = draftStart.split("-").map(Number);
      viewYear = p[0];
      viewMonth = p[1] - 1;
    }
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

  updateTriggerSummary();
  return { refreshSummary: updateTriggerSummary, open, close };
}
