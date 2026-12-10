import { FloorScene } from "./floor3d.js";

const sessionId = "web-" + Math.random().toString(36).slice(2, 10);
let currentInspectTime = "19:00";
let selectedTableId = null;
let latestState = null;

const els = {
  chatMessages: document.getElementById("chatMessages"),
  chatForm: document.getElementById("chatForm"),
  chatInput: document.getElementById("chatInput"),
  timeSelect: document.getElementById("timeSelect"),
  windowLabel: document.getElementById("windowLabel"),
  bookingCount: document.getElementById("bookingCount"),
  bookingsList: document.getElementById("bookingsList"),
  ragSearchInput: document.getElementById("ragSearchInput"),
  ragResults: document.getElementById("ragResults"),
  hoverId: document.getElementById("hoverId"),
  hoverDetail: document.getElementById("hoverDetail"),
  bookingsDrawer: document.getElementById("bookingsDrawer"),
  rulesDrawer: document.getElementById("rulesDrawer"),
  btnToggleBookings: document.getElementById("btnToggleBookings"),
  btnToggleRules: document.getElementById("btnToggleRules"),
  tablePopover: document.getElementById("tablePopover"),
  popTableId: document.getElementById("popTableId"),
  popTableSeats: document.getElementById("popTableSeats"),
  popTableStatus: document.getElementById("popTableStatus"),
  popBookForm: document.getElementById("popBookForm"),
  popGuestName: document.getElementById("popGuestName"),
  popParty: document.getElementById("popParty"),
  popTime: document.getElementById("popTime"),
  popActions: document.getElementById("popActions"),
  popBlocksList: document.getElementById("popBlocksList"),
  btnPopCancel: document.getElementById("btnPopCancel"),
  btnPopBlockToggle: document.getElementById("btnPopBlockToggle"),
  popBlockForm: document.getElementById("popBlockForm"),
  popBlockReason: document.getElementById("popBlockReason"),
  popBlockStart: document.getElementById("popBlockStart"),
  popBlockEnd: document.getElementById("popBlockEnd"),
};

function esc(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function formatRefs(str) {
  return esc(str).replace(/\b(R\d+(?:-relaxed)?)\b/g, '<span class="rule-ref">$1</span>');
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const detail = Array.isArray(err.detail) ? err.detail.map(d => d.msg).join("; ") : err.detail;
    throw new Error(detail || "Request failed");
  }
  return res.json();
}

// Every mutating call carries the time the floor is being inspected at, so the
// server answers with the floor at *that* time and the 3D view never silently
// jumps to a different time slot (which made new blocks look like they vanished).
async function post(path, body = {}) {
  return api(path, {
    method: "POST",
    body: JSON.stringify({ ...body, view_time: currentInspectTime }),
  });
}

// Run an action, render its state, and surface any error in the chat.
async function act(fn) {
  try {
    await fn();
  } catch (err) {
    appendAgent({ reply: `Error: ${err.message}` });
  }
}

function setInspectTime(time) {
  if (!time) return;
  currentInspectTime = time;
  els.timeSelect.value = time;
}

// Initialize 3D Three.js Scene
const floor3d = new FloorScene(document.getElementById("floorCanvas"), {
  onHover: (table) => {
    if (!table) {
      els.hoverId.textContent = "Floor";
      els.hoverDetail.textContent = "Drag to orbit · Click any table";
      return;
    }
    els.hoverId.textContent = `${table.id} (${table.seats}p)`;
    if (table.state === "occupied" && table.holder) {
      const combo = table.holder.tables && table.holder.tables.length > 1 ? ` · combined ${table.holder.tables.join("+")}` : "";
      els.hoverDetail.textContent = `${table.holder.name}, party of ${table.holder.party} · ${table.holder.start}–${table.holder.end}${combo}`;
    } else if (table.state === "blocked") {
      els.hoverDetail.textContent = table.reason;
    } else if (table.blocks && table.blocks.length) {
      els.hoverDetail.textContent = `Free now · blocked later ${table.blocks.map(b => `${b.start}–${b.end}`).join(", ")}`;
    } else {
      els.hoverDetail.textContent = "Free · click to book or block";
    }
  },
  onSelect: (table) => {
    if (!table) {
      closeTablePopover();
      return;
    }
    openTablePopover(table);
  },
});

function closeTablePopover() {
  selectedTableId = null;
  floor3d.setSelected(null);
  els.tablePopover.classList.remove("open");
  els.tablePopover.setAttribute("aria-hidden", "true");
}

function openTablePopover(table, { keepForms = false } = {}) {
  const sameTable = selectedTableId === table.id;
  selectedTableId = table.id;
  floor3d.setSelected(table.id);
  els.popTableId.textContent = table.id;
  els.popTableSeats.textContent = `${table.seats} seats`;
  if (!(keepForms && sameTable)) {
    els.popTime.value = currentInspectTime;
    els.popBlockForm.hidden = true;
    els.popBlockStart.value = currentInspectTime;
    els.popBlockEnd.value = "22:00";
  }

  const isFree = table.state === "free";
  const isOccupied = table.state === "occupied" && table.holder;

  if (isFree) {
    els.popTableStatus.textContent = `Free at ${currentInspectTime}. Reserve (R1–R7, R11 picks the best table):`;
    if (!(keepForms && sameTable)) els.popParty.value = Math.min(table.seats, 20);
    els.popBookForm.hidden = false;
  } else if (isOccupied) {
    const combo = table.holder.tables && table.holder.tables.length > 1
      ? ` · combined tables ${table.holder.tables.join("+")}` : "";
    els.popTableStatus.textContent = `Held by ${table.holder.id} (${table.holder.name}, party of ${table.holder.party}) · ${table.holder.start}–${table.holder.end}${combo}`;
    els.popBookForm.hidden = true;
  } else {
    els.popTableStatus.textContent = `Blocked at ${currentInspectTime} · ${table.reason}`;
    els.popBookForm.hidden = true;
  }

  // Every block on this table tonight, each removable.
  const blocks = table.blocks || [];
  els.popBlocksList.hidden = blocks.length === 0;
  els.popBlocksList.innerHTML = blocks.map(b => `
    <div class="popover-block-item">
      <span>Blocked ${esc(b.start)}–${esc(b.end)} · ${esc(b.reason)}</span>
      <button type="button" class="mini-link btn-unblock" data-tid="${esc(table.id)}" data-kid="${esc(b.id)}">Unblock</button>
    </div>
  `).join("");
  bindUnblockButtons(els.popBlocksList);

  els.btnPopCancel.hidden = !isOccupied;
  els.popActions.classList.toggle("single", !isOccupied);

  els.tablePopover.classList.add("open");
  els.tablePopover.setAttribute("aria-hidden", "false");
}

function bindUnblockButtons(root) {
  root.querySelectorAll(".btn-unblock").forEach(btn => {
    btn.addEventListener("click", () => unblock(btn.dataset.tid, btn.dataset.kid));
  });
}

function unblock(tableId, blockId = null) {
  return act(async () => {
    const data = await post("/api/unblock", { table_id: tableId, block_id: blockId });
    renderState(data.state);
    const removed = data.removed.map(b => `${b.table_id} ${b.start}–${b.end} (${b.reason})`).join("; ");
    const moved = data.decisions.map(d => d.explanation).join("\n\n");
    appendAgent({
      reply: `Unblocked ${removed}.` + (moved ? `\n\nPer R12, flagged bookings were re-seated:\n\n${moved}` : ""),
      decisions: data.decisions,
    });
  });
}

function clearEmptyState() {
  const empty = els.chatMessages.querySelector(".empty-state");
  if (empty) empty.remove();
}

function showEmptyState() {
  const suggestions = [
    "Book a table for 4 for Maya at 7pm",
    "What times are free for 12 people?",
    "Is there a table for 2 at 19:30?",
    "Block T3 from 17:00 to 22:00 because broken leg",
    "What can you do?",
  ];
  els.chatMessages.innerHTML = `
    <div class="empty-state">
      <div class="empty-eyebrow">Zero-Hallucination Concierge</div>
      <h1>Grounded booking intelligence, live in space.</h1>
      <p>Policy answers retrieve directly from <code>RULES.md</code>; table allocations (including combined tables for groups of 9–20) run deterministically through <code>R1–R12</code>.</p>
      <div class="suggestions">
        ${suggestions.map(q => `<button class="suggest-btn" data-q="${esc(q)}">${esc(q)}</button>`).join("")}
      </div>
    </div>
  `;
  els.chatMessages.querySelectorAll(".suggest-btn").forEach(btn => {
    btn.addEventListener("click", () => sendMessage(btn.dataset.q));
  });
}

function appendUser(text) {
  clearEmptyState();
  const div = document.createElement("div");
  div.className = "msg user";
  div.innerHTML = `<div class="msg-text">${esc(text)}</div>`;
  els.chatMessages.appendChild(div);
  els.chatMessages.scrollTop = els.chatMessages.scrollHeight;
}

function appendThinking() {
  clearEmptyState();
  const div = document.createElement("div");
  div.className = "msg agent";
  div.innerHTML = `<div class="thinking-dots"><span></span><span></span><span></span></div>`;
  els.chatMessages.appendChild(div);
  els.chatMessages.scrollTop = els.chatMessages.scrollHeight;
  return div;
}

function pulseFromDecisions(decisions = []) {
  for (const d of decisions) {
    const ids = (d.booking && (d.booking.table_ids || [d.booking.table_id])) || [];
    for (const id of ids) {
      if (id) floor3d.pulseTable(id, "occupied");
    }
  }
}

function appendAgent(payload) {
  clearEmptyState();
  const div = document.createElement("div");
  div.className = "msg agent";

  const qaHtml = payload.quick_actions && payload.quick_actions.length
    ? `<div class="qa-row">${payload.quick_actions.map((qa, i) =>
        `<button class="qa-btn" data-idx="${i}">${esc(qa.label)}</button>`
      ).join("")}</div>`
    : "";

  const hasDecisions = payload.decisions && payload.decisions.length > 0;
  const hasRag = payload.rag_chunks && payload.rag_chunks.length > 0;
  let auditHtml = "";

  if (hasDecisions || hasRag) {
    const decisionParts = hasDecisions
      ? payload.decisions.map(d => `
          <div class="trace-label">${esc(d.subject)} &rarr; ${esc(d.kind)}</div>
          <ul>${d.trace.map(s => `<li>${formatRefs(s)}</li>`).join("")}</ul>
        `).join("")
      : "";

    const ragParts = hasRag
      ? `<div class="trace-label">RAG Citations (RULES.md)</div>
         <ul>${payload.rag_chunks.map(c =>
           `<li>[${esc(c.id)}] (${Number(c.score).toFixed(2)}) ${esc(c.text)}</li>`
         ).join("")}</ul>`
      : "";

    auditHtml = `
      <details class="trace-toggle">
        <summary>Sources &amp; rule trace</summary>
        <div class="trace-panel">${decisionParts}${ragParts}</div>
      </details>
    `;
  }

  div.innerHTML = `
    <div class="msg-text">${formatRefs(payload.reply)}</div>
    ${qaHtml}
    ${auditHtml}
  `;

  if (payload.quick_actions && payload.quick_actions.length) {
    div.querySelectorAll(".qa-btn").forEach(btn => {
      btn.addEventListener("click", async () => {
        const qa = payload.quick_actions[Number(btn.dataset.idx)];
        await runQuickAction(qa);
      });
    });
  }

  els.chatMessages.appendChild(div);
  els.chatMessages.scrollTop = els.chatMessages.scrollHeight;
  pulseFromDecisions(payload.decisions);
}

async function runQuickAction(qa) {
  if (qa.type === "chat") {
    await sendMessage(qa.message);
    return;
  }
  if (qa.type === "unblock") {
    await unblock(qa.table_id, qa.block_id || null);
    return;
  }
  await act(async () => {
    const path = qa.type === "rebook" ? "/api/rebook" : "/api/book";
    const body = qa.type === "rebook"
      ? { booking_id: qa.booking_id, time: qa.time }
      : { name: qa.name, party: qa.party, time: qa.time };
    setInspectTime(qa.time);
    const data = await post(path, body);
    renderState(data.state);
    appendAgent({ reply: data.decision.explanation, decisions: [data.decision] });
  });
}

function renderState(state) {
  latestState = state;
  if (els.timeSelect.options.length === 0) {
    state.slots.forEach(s => {
      els.timeSelect.add(new Option(s, s));
      els.popTime.add(new Option(s, s));
    });
    els.popParty.max = state.max_party || 20;
  }
  // Keep the dropdown and the rendered floor on the same time, always.
  els.timeSelect.value = state.inspect_time;
  currentInspectTime = state.inspect_time;

  els.windowLabel.textContent = `${state.inspect_time} – ${state.inspect_window_end}`;
  els.bookingCount.textContent = state.bookings.length;
  floor3d.updateState(state.tables);

  if (selectedTableId) {
    const updatedTable = state.tables.find(t => t.id === selectedTableId);
    if (updatedTable) openTablePopover(updatedTable, { keepForms: true });
  }

  const items = [];
  if (state.bookings.length === 0 && state.blocks.length === 0) {
    els.bookingsList.innerHTML = `<div class="muted">No active bookings or blocks.</div>`;
    return;
  }

  for (const b of state.bookings) {
    const rebookRow = b.status === "needs_rebooking"
      ? `<div class="drawer-row" style="margin-top:4px;">
           <select class="rebook-select" data-bid="${esc(b.id)}">
             ${state.slots.map(s => `<option value="${s}" ${s === b.start ? "selected" : ""}>${s}</option>`).join("")}
           </select>
           <button class="mini-link btn-rebook" data-bid="${esc(b.id)}">Rebook</button>
         </div>`
      : "";
    const statusLabel = b.status === "needs_rebooking" ? "Needs rebooking" : (b.table_id || "-");
    items.push(`
      <div class="drawer-item">
        <div class="drawer-row">
          <span><strong>${esc(b.id)}</strong> ${esc(b.name)} · ${b.party}p</span>
          <span class="muted">${esc(statusLabel)}</span>
        </div>
        <div class="drawer-row muted">
          <span>${esc(b.start)}–${esc(b.end)}</span>
          <button class="mini-link btn-cancel" data-bid="${esc(b.id)}">Cancel</button>
        </div>
        ${rebookRow}
      </div>
    `);
  }

  for (const blk of state.blocks) {
    items.push(`
      <div class="drawer-item">
        <div class="drawer-row">
          <span><strong>${esc(blk.table_id)}</strong> blocked</span>
          <span class="muted">${esc(blk.start)}–${esc(blk.end)}</span>
        </div>
        <div class="drawer-row muted">
          <span>${esc(blk.reason)}</span>
          <button class="mini-link btn-unblock" data-tid="${esc(blk.table_id)}" data-kid="${esc(blk.id)}">Unblock</button>
        </div>
      </div>
    `);
  }

  els.bookingsList.innerHTML = items.join("");

  els.bookingsList.querySelectorAll(".btn-cancel").forEach(btn => {
    btn.addEventListener("click", () => act(async () => {
      const data = await post("/api/cancel", { booking_id: btn.dataset.bid });
      renderState(data.state);
      appendAgent({ reply: data.decision.explanation, decisions: [data.decision] });
    }));
  });

  els.bookingsList.querySelectorAll(".btn-rebook").forEach(btn => {
    btn.addEventListener("click", () => act(async () => {
      const bid = btn.dataset.bid;
      const sel = els.bookingsList.querySelector(`.rebook-select[data-bid="${bid}"]`);
      const data = await post("/api/rebook", { booking_id: bid, time: sel.value });
      renderState(data.state);
      appendAgent({
        reply: data.decision.explanation,
        decisions: [data.decision],
        quick_actions: (data.decision.alternatives || []).map(alt => ({
          type: "rebook", label: `Rebook ${bid} at ${alt}`, booking_id: bid, time: alt,
        })),
      });
    }));
  });

  bindUnblockButtons(els.bookingsList);
}

async function refreshState() {
  const state = await api(`/api/state?time=${encodeURIComponent(currentInspectTime)}`);
  renderState(state);
}

async function sendMessage(text) {
  const trimmed = text.trim();
  if (!trimmed) return;
  appendUser(trimmed);
  els.chatInput.value = "";
  const thinkingEl = appendThinking();
  try {
    const data = await post("/api/chat", { message: trimmed, session_id: sessionId });
    thinkingEl.remove();
    appendAgent(data.agent);
    renderState(data.state);
  } catch (err) {
    thinkingEl.remove();
    appendAgent({ reply: `Error: ${err.message}` });
  }
}

async function renderRules(query = "") {
  const trimmed = query.trim();
  const list = trimmed
    ? (await api(`/api/rag/search?q=${encodeURIComponent(trimmed)}&top_k=5`)).results
    : (await api("/api/rules")).chunks;

  if (!list.length) {
    els.ragResults.innerHTML = `<div class="muted">No matching rule in RULES.md.</div>`;
    return;
  }

  els.ragResults.innerHTML = list.map(r => `
    <div class="drawer-item">
      <div class="drawer-row">
        <strong style="font-family:var(--mono);color:var(--brass);">${esc(r.id)}</strong>
        ${r.score !== undefined ? `<span class="muted">${Number(r.score).toFixed(2)}</span>` : ""}
      </div>
      <div class="muted">${esc(r.text)}</div>
    </div>
  `).join("");
}

function setDrawer(target) {
  const openBookings = target === "bookings" && !els.bookingsDrawer.classList.contains("open");
  const openRules = target === "rules" && !els.rulesDrawer.classList.contains("open");
  els.bookingsDrawer.classList.toggle("open", openBookings);
  els.rulesDrawer.classList.toggle("open", openRules);
  els.btnToggleBookings.classList.toggle("active", openBookings);
  els.btnToggleRules.classList.toggle("active", openRules);
}

els.btnToggleBookings.addEventListener("click", () => setDrawer("bookings"));
els.btnToggleRules.addEventListener("click", async () => {
  setDrawer("rules");
  if (els.rulesDrawer.classList.contains("open")) {
    await renderRules(els.ragSearchInput.value);
  }
});
document.getElementById("btnCloseBookings").addEventListener("click", () => setDrawer(null));
document.getElementById("btnCloseRules").addEventListener("click", () => setDrawer(null));
document.getElementById("btnClosePopover").addEventListener("click", closeTablePopover);
document.getElementById("btnResetCam").addEventListener("click", () => {
  closeTablePopover();
  floor3d.resetCamera();
});

els.popBookForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const name = els.popGuestName.value.trim();
  const party = Number(els.popParty.value);
  const time = els.popTime.value;
  if (!name) return;
  act(async () => {
    setInspectTime(time);
    const data = await post("/api/book", { name, party, time });
    els.popGuestName.value = "";
    renderState(data.state);
    appendAgent({
      reply: data.decision.explanation,
      decisions: [data.decision],
      quick_actions: (data.decision.alternatives || []).map(alt => ({
        type: "book",
        label: `Book ${name} (party of ${party}) at ${alt}`,
        name,
        party,
        time: alt,
      })),
    });
  });
});

els.btnPopCancel.addEventListener("click", () => {
  if (!selectedTableId || !latestState) return;
  const table = latestState.tables.find(t => t.id === selectedTableId);
  if (!table || !table.holder) return;
  act(async () => {
    const data = await post("/api/cancel", { booking_id: table.holder.id });
    renderState(data.state);
    appendAgent({ reply: data.decision.explanation, decisions: [data.decision] });
  });
});

els.btnPopBlockToggle.addEventListener("click", () => {
  els.popBlockForm.hidden = !els.popBlockForm.hidden;
});

els.popBlockForm.addEventListener("submit", (e) => {
  e.preventDefault();
  if (!selectedTableId) return;
  const tableId = selectedTableId;
  const start = els.popBlockStart.value;
  const end = els.popBlockEnd.value;
  const reason = els.popBlockReason.value.trim() || "blocked";
  act(async () => {
    const data = await post("/api/block", { table_id: tableId, start, end, reason });
    floor3d.pulseTable(tableId, "blocked");
    renderState(data.state);
    els.popBlockForm.hidden = true;
    const shown = data.state.tables.find(t => t.id === tableId);
    const note = shown && shown.state !== "blocked"
      ? `\n\nNote: the floor shows ${data.state.inspect_time}–${data.state.inspect_window_end}, which this block does not overlap, so ${tableId} still looks free here. Pick a time inside ${start}–${end} to see it blocked.`
      : "";
    appendAgent({
      reply: (data.decisions.length
        ? `Blocked ${tableId} (${start}–${end}, ${reason}).\n\n` + data.decisions.map(d => d.explanation).join("\n\n")
        : `Blocked ${tableId} (${start}–${end}, ${reason}). No bookings overlapped (R8).`) + note,
      decisions: data.decisions,
      quick_actions: [{ type: "unblock", label: `Undo: unblock ${tableId}`, table_id: tableId }],
    });
  });
});

els.chatForm.addEventListener("submit", (e) => {
  e.preventDefault();
  sendMessage(els.chatInput.value);
});

els.timeSelect.addEventListener("change", () => act(async () => {
  currentInspectTime = els.timeSelect.value;
  await refreshState();
}));

document.getElementById("btnDemo").addEventListener("click", () => act(async () => {
  const data = await post("/api/scenario/demo", { include_disruptions: false });
  renderState(data.state);
  appendAgent({ reply: "Loaded evening demo (Ana, Ben, Cho, Dev, Eve).", decisions: data.decisions });
}));

document.getElementById("btnDemoDisrupt").addEventListener("click", () => act(async () => {
  const data = await post("/api/scenario/demo", { include_disruptions: true });
  renderState(data.state);
  appendAgent({
    reply: "Simulated disruptions: T3 broken leg, T6 private party (Ben moved to T6 first per R5-relaxed, then flagged R9). Unblock T3 to see R12 re-seat him.",
    decisions: data.decisions,
  });
}));

document.getElementById("btnReset").addEventListener("click", () => act(async () => {
  const data = await post("/api/reset");
  renderState(data.state);
  showEmptyState();
}));

els.ragSearchInput.addEventListener("input", () => renderRules(els.ragSearchInput.value));

(async function init() {
  showEmptyState();
  await act(refreshState);
})();
