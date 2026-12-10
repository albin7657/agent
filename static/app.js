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
  popOccupiedActions: document.getElementById("popOccupiedActions"),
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
  return esc(str).replace(/\b(R(?:10|[1-9])(?:-relaxed)?)\b/g, '<span class="rule-ref">$1</span>');
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "Request failed");
  }
  return res.json();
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
      els.hoverDetail.textContent = `${table.holder.name}, party of ${table.holder.party} · ${table.holder.start}–${table.holder.end}`;
    } else if (table.state === "blocked") {
      els.hoverDetail.textContent = table.reason;
    } else {
      els.hoverDetail.textContent = "Free · click to ask availability";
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

function openTablePopover(table) {
  selectedTableId = table.id;
  floor3d.setSelected(table.id);
  els.popTableId.textContent = table.id;
  els.popTableSeats.textContent = `${table.seats} seats`;
  els.popTime.value = currentInspectTime;
  els.popBlockForm.hidden = true;

  if (table.state === "free") {
    els.popTableStatus.textContent = `Free at ${currentInspectTime}. Reserve via R1–R7:`;
    els.popParty.value = table.seats;
    els.popBookForm.hidden = false;
    els.popOccupiedActions.hidden = true;
    setTimeout(() => els.popGuestName.focus(), 60);
  } else if (table.state === "occupied" && table.holder) {
    els.popTableStatus.textContent = `Held by ${table.holder.id} (${table.holder.name}, party of ${table.holder.party}) · ${table.holder.start}–${table.holder.end}`;
    els.popBookForm.hidden = true;
    els.popOccupiedActions.hidden = false;
  } else {
    els.popTableStatus.textContent = `Blocked · ${table.reason}`;
    els.popBookForm.hidden = true;
    els.popOccupiedActions.hidden = true;
  }

  els.tablePopover.classList.add("open");
  els.tablePopover.setAttribute("aria-hidden", "false");
}

function clearEmptyState() {
  const empty = els.chatMessages.querySelector(".empty-state");
  if (empty) empty.remove();
}

function showEmptyState() {
  els.chatMessages.innerHTML = `
    <div class="empty-state">
      <div class="empty-eyebrow">Zero-Hallucination Concierge</div>
      <h1>Grounded booking intelligence, live in space.</h1>
      <p>Policy answers retrieve directly from <code>RULES.md</code>; table allocations run deterministically through <code>R1–R10</code>.</p>
      <div class="suggestions">
        <button class="suggest-btn" data-q="Book a table for 4 for Maya at 19:00">Book a table for 4 for Maya at 19:00</button>
        <button class="suggest-btn" data-q="Why can't a couple take the 8-top?">Why can't a couple take the 8-top?</button>
        <button class="suggest-btn" data-q="Block T3 from 17:00 to 22:00 because broken leg">Block T3 from 17:00 to 22:00 because broken leg</button>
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
    if (d.booking && d.booking.table_id) {
      floor3d.pulseTable(d.booking.table_id, d.kind === "blocked" ? "blocked" : "occupied");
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
  try {
    const path = qa.type === "rebook" ? "/api/rebook" : "/api/book";
    const body = qa.type === "rebook"
      ? { booking_id: qa.booking_id, time: qa.time }
      : { name: qa.name, party: qa.party, time: qa.time };

    const data = await api(path, { method: "POST", body: JSON.stringify(body) });
    currentInspectTime = qa.time;
    els.timeSelect.value = qa.time;
    renderState(data.state);
    appendAgent({ reply: data.decision.explanation, decisions: [data.decision] });
  } catch (err) {
    appendAgent({ reply: `Error: ${err.message}` });
  }
}

function renderState(state) {
  latestState = state;
  if (els.timeSelect.options.length === 0) {
    state.slots.forEach(s => {
      els.timeSelect.add(new Option(s, s));
      els.popTime.add(new Option(s, s));
    });
    els.timeSelect.value = currentInspectTime;
    els.popTime.value = currentInspectTime;
  }

  els.windowLabel.textContent = `${state.inspect_time} – ${state.inspect_window_end}`;
  els.bookingCount.textContent = state.bookings.length;
  floor3d.updateState(state.tables);

  if (selectedTableId) {
    const updatedTable = state.tables.find(t => t.id === selectedTableId);
    if (updatedTable) openTablePopover(updatedTable);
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
        <div class="muted">${esc(blk.reason)}</div>
      </div>
    `);
  }

  els.bookingsList.innerHTML = items.join("");

  els.bookingsList.querySelectorAll(".btn-cancel").forEach(btn => {
    btn.addEventListener("click", async () => {
      const data = await api("/api/cancel", {
        method: "POST",
        body: JSON.stringify({ booking_id: btn.dataset.bid }),
      });
      renderState(data.state);
      appendAgent({ reply: data.decision.explanation, decisions: [data.decision] });
    });
  });

  els.bookingsList.querySelectorAll(".btn-rebook").forEach(btn => {
    btn.addEventListener("click", async () => {
      const bid = btn.dataset.bid;
      const sel = els.bookingsList.querySelector(`.rebook-select[data-bid="${bid}"]`);
      const data = await api("/api/rebook", {
        method: "POST",
        body: JSON.stringify({ booking_id: bid, time: sel.value }),
      });
      renderState(data.state);
      appendAgent({ reply: data.decision.explanation, decisions: [data.decision] });
    });
  });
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
    const data = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message: trimmed, session_id: sessionId }),
    });
    thinkingEl.remove();
    appendAgent(data.agent);
    await refreshState();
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

els.popBookForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = els.popGuestName.value.trim();
  const party = Number(els.popParty.value);
  const time = els.popTime.value;
  if (!name) return;
  try {
    const data = await api("/api/book", {
      method: "POST",
      body: JSON.stringify({ name, party, time }),
    });
    els.popGuestName.value = "";
    currentInspectTime = time;
    els.timeSelect.value = time;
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
  } catch (err) {
    appendAgent({ reply: `Error: ${err.message}` });
  }
});

els.btnPopCancel.addEventListener("click", async () => {
  if (!selectedTableId || !latestState) return;
  const table = latestState.tables.find(t => t.id === selectedTableId);
  if (!table || !table.holder) return;
  const data = await api("/api/cancel", {
    method: "POST",
    body: JSON.stringify({ booking_id: table.holder.id }),
  });
  renderState(data.state);
  appendAgent({ reply: data.decision.explanation, decisions: [data.decision] });
});

els.btnPopBlockToggle.addEventListener("click", () => {
  els.popBlockForm.hidden = !els.popBlockForm.hidden;
});

els.popBlockForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!selectedTableId) return;
  const start = els.popBlockStart.value;
  const end = els.popBlockEnd.value;
  const reason = els.popBlockReason.value.trim() || "blocked";
  try {
    const data = await api("/api/block", {
      method: "POST",
      body: JSON.stringify({ table_id: selectedTableId, start, end, reason }),
    });
    floor3d.pulseTable(selectedTableId, "blocked");
    renderState(data.state);
    appendAgent({
      reply: data.decisions.length
        ? data.decisions.map(d => d.explanation).join("\n\n")
        : `Blocked ${selectedTableId} (${start}–${end}, ${reason}). No bookings overlapped (R8).`,
      decisions: data.decisions,
    });
  } catch (err) {
    appendAgent({ reply: `Error: ${err.message}` });
  }
});

els.chatForm.addEventListener("submit", (e) => {
  e.preventDefault();
  sendMessage(els.chatInput.value);
});

els.timeSelect.addEventListener("change", async () => {
  currentInspectTime = els.timeSelect.value;
  await refreshState();
});

document.getElementById("btnDemo").addEventListener("click", async () => {
  const data = await api("/api/scenario/demo", {
    method: "POST",
    body: JSON.stringify({ include_disruptions: false }),
  });
  renderState(data.state);
  appendAgent({ reply: "Loaded evening demo (Ana, Ben, Cho, Dev, Eve).", decisions: data.decisions });
});

document.getElementById("btnDemoDisrupt").addEventListener("click", async () => {
  const data = await api("/api/scenario/demo", {
    method: "POST",
    body: JSON.stringify({ include_disruptions: true }),
  });
  renderState(data.state);
  appendAgent({
    reply: "Simulated disruptions: T3 broken leg, T6 private party (Ben moved to T6 first per R5-relaxed, then flagged R9).",
    decisions: data.decisions,
  });
});

document.getElementById("btnReset").addEventListener("click", async () => {
  const data = await api("/api/reset", { method: "POST" });
  renderState(data.state);
  showEmptyState();
});

els.ragSearchInput.addEventListener("input", () => renderRules(els.ragSearchInput.value));

(async function init() {
  showEmptyState();
  await refreshState();
})();
