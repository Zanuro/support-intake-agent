// Usage stats page (TASK-033): GET /api/stats, one table row per day. No build step.
"use strict";

const OFF = "Stats are switched off for this deployment.";
const EMPTY = "Nothing counted yet in the last 14 days.";
const UNAVAILABLE = "The usage stats are not available right now. Please try again later.";

const statsState = document.getElementById("stats-state");
const statsTable = document.getElementById("stats-table");
const statsRows = document.getElementById("stats-rows");

// {"complete": 3, "abandoned": 1} -> "3 complete, 1 abandoned"; {} -> "0"
function breakdown(counts) {
  const parts = Object.entries(counts || {})
    .sort((a, b) => b[1] - a[1])
    .map(([name, count]) => `${count} ${name}`);
  return parts.length ? parts.join(", ") : "0";
}

const total = (counts) => Object.values(counts || {}).reduce((sum, n) => sum + n, 0);

function addRow(day) {
  const row = document.createElement("tr");
  const cells = [
    day.day,
    String(day.conversations_started),
    total(day.conversations_finished) ? breakdown(day.conversations_finished) : "0",
    String(day.turns),
    String(day.model_fallbacks),
    String(day.rate_limited),
    String(day.recall_hits),
    breakdown(day.errors),
  ];
  cells.forEach((text, i) => {
    const cell = document.createElement(i === 0 ? "th" : "td");
    if (i === 0) cell.scope = "row";
    cell.textContent = text;
    row.appendChild(cell);
  });
  statsRows.appendChild(row);
}

async function loadStats() {
  let response = null;
  let body = null;
  try {
    response = await fetch("/api/stats");
    body = await response.json();
  } catch {
    body = null; // offline, or not JSON (e.g. a proxy's error page)
  }
  if (!response || !response.ok || body === null) {
    statsState.textContent = body && body.line ? body.line : UNAVAILABLE;
    return;
  }
  if (!body.enabled) {
    statsState.textContent = OFF;
    return;
  }
  if (!body.days.length) {
    statsState.textContent = EMPTY;
    return;
  }
  statsState.textContent = "";
  statsState.hidden = true;
  body.days.forEach(addRow);
  statsTable.hidden = false;
}

loadStats();
